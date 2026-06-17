import os
import sys
import yaml
import json
import requests
import csv
import shutil
import argparse
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

# <!-- scripts/review_pipeline/run_ingestion_api.py | Atualizado em: 17-06-2026 12:55:11(GMT-04:00) -->

# Adiciona diretório scripts ao path para imports
sys.path.insert(0, os.path.dirname(__file__))
from core.deduplicator import Deduplicator, normalize_doi
from core.auditor import ReviewAuditor
from core.state_manager import StateManager
from core.config_manager import get_data_storage_path

# Adiciona o diretório raiz para importar o dashboard
root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)
from core import terminal

def load_config(config_path="criteria_config.yaml"):
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

import xml.etree.ElementTree as ET

import time

def fetch_pubmed(query: str, limit: int = 50, rate_limit: float = 3.0):
    print(f"\n[PubMed] Buscando {limit} artigos para query: {query[:50]}...")
    base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    
    sleep_delay = 1.0 / rate_limit if rate_limit > 0 else 0
    
    # 1. eSearch para pegar os IDs
    search_url = f"{base_url}/esearch.fcgi?db=pubmed&term={urllib.parse.quote(query)}&retmax={limit}&sort=relevance&retmode=json"
    
    try:
        time.sleep(sleep_delay) # Proteção NCBI Rate Limit
        res = requests.get(search_url, timeout=30)
        res.raise_for_status()
        id_list = res.json().get("esearchresult", {}).get("idlist", [])
        
        if not id_list:
            print("    Nenhum artigo encontrado no PubMed.")
            return []
            
        print(f"    Encontrados {len(id_list)} IDs. Baixando metadados via eFetch...")
        
        # 2. eFetch para pegar o XML completo em lote (resolve o problema dos Abstracts vazios)
        fetch_url = f"{base_url}/efetch.fcgi?db=pubmed&id={','.join(id_list)}&retmode=xml"
        time.sleep(sleep_delay) # Proteção NCBI Rate Limit
        res_fetch = requests.get(fetch_url, timeout=60)
        res_fetch.raise_for_status()
        
        # Parse XML
        root = ET.fromstring(res_fetch.content)
        articles = []
        
        for article_elem in root.findall(".//PubmedArticle"):
            medline = article_elem.find(".//MedlineCitation")
            if medline is None: continue
            
            article_data = medline.find("Article")
            if article_data is None: continue
            
            # Título
            title = article_data.findtext("ArticleTitle", default="")
            
            # Abstract
            abstract_text = ""
            abstract_elem = article_data.find("Abstract")
            if abstract_elem is not None:
                texts = []
                for abs_txt in abstract_elem.findall("AbstractText"):
                    lbl = abs_txt.get("Label", "")
                    txt = abs_txt.text or ""
                    if lbl and txt:
                        texts.append(f"{lbl}: {txt}")
                    elif txt:
                        texts.append(txt)
                abstract_text = " ".join(texts)
                
            if not abstract_text:
                abstract_text = "Abstract não disponível no registro PubMed."
                
            # Ano
            year = "N/A"
            pubdate = article_data.find(".//PubDate")
            if pubdate is not None:
                year_elem = pubdate.find("Year")
                if year_elem is not None and year_elem.text:
                    year = year_elem.text
                else:
                    medlinedate = pubdate.find("MedlineDate")
                    if medlinedate is not None and medlinedate.text:
                        year = medlinedate.text[:4]
                        
            # Journal
            journal = article_data.findtext(".//Title", default="")
            
            # Autores
            authors = []
            author_list = article_data.find("AuthorList")
            if author_list is not None:
                for author in author_list.findall("Author"):
                    last = author.findtext("LastName", default="")
                    initials = author.findtext("Initials", default="")
                    if last or initials:
                        authors.append(f"{last} {initials}".strip())
                        
            # DOI
            doi = ""
            article_id_list = article_elem.find(".//PubmedData/ArticleIdList")
            if article_id_list is not None:
                for a_id in article_id_list.findall("ArticleId"):
                    if a_id.get("IdType") == "doi" and a_id.text:
                        doi = a_id.text
                        break
                        
            articles.append({
                "Title": title,
                "Authors": ", ".join(authors),
                "Year": year,
                "Journal": journal,
                "DOI": doi,
                "Abstract": abstract_text,
                "Source": "PubMed"
            })
            
        print(f"    Extraídos com sucesso {len(articles)} artigos do XML.")
        return articles
    except Exception as e:
        print(f"    [ERRO] PubMed falhou: {e}")
        return []

def fetch_openalex(query: str, limit: int = 50):
    print(f"\n[OpenAlex] Buscando {limit} artigos por relevância...")
    # OpenAlex funciona melhor convertendo a boolean string para um default.search
    search_term = query
    
    # Monta a query URL
    url = f"https://api.openalex.org/works?search={urllib.parse.quote(search_term)}&per-page={limit}&sort=relevance_score:desc"
    
    try:
        res = requests.get(url, timeout=30)
        res.raise_for_status()
        results = res.json().get("results", [])
        
        if not results:
            print("    Nenhum artigo encontrado no OpenAlex.")
            return []
            
        print(f"    Encontrados {len(results)} artigos.")
        articles = []
        for item in results:
            authors = []
            for auth in (item.get("authorships") or []):
                author_dict = auth.get("author") or {}
                if isinstance(author_dict, dict):
                    name = author_dict.get("display_name")
                    if name: authors.append(name)
            doi = item.get("doi", "")
            if doi:
                doi = normalize_doi(doi)
                
            # Recupera abstract invertido (OpenAlex manda em index invertido)
            abstract_inv = item.get("abstract_inverted_index", {})
            abstract_text = ""
            if abstract_inv:
                words = {}
                for word, pos_list in abstract_inv.items():
                    for pos in pos_list:
                        words[pos] = word
                abstract_text = " ".join([words[i] for i in sorted(words.keys())])
                
            location = item.get("primary_location") or {}
            source = location.get("source") or {}
            journal = source.get("display_name", "")
            
            articles.append({
                "Title": item.get("title", ""),
                "Authors": ", ".join(authors),
                "Year": str(item.get("publication_year", "")),
                "Journal": journal,
                "DOI": doi,
                "Abstract": abstract_text,
                "Source": "OpenAlex"
            })
            
        return articles
    except Exception as e:
        print(f"    [ERRO] OpenAlex falhou: {e}")
        return []

def parse_args():
    parser = argparse.ArgumentParser(description="Fase 0 - Ingestão de API")
    parser.add_argument("--config", default="./criteria_config.yaml")
    return parser.parse_args()

def main():
    args = parse_args()
    config = load_config(args.config)
    print("==================================================")
    print(" INGESTÃO API-FIRST — REVISÃO DT")
    print("==================================================")
    
    query_string = config.get("project", {}).get("query_string", "")
    
    if not query_string:
        print("[ERRO] query_string não definida no criteria_config.yaml")
        sys.exit(1)
        
    data_storage = get_data_storage_path(args.config)
    output_dir = os.path.join(data_storage, "saida")
    master_log_path = os.path.join(output_dir, "PRISMA_LOG_MASTER.csv")
    csv_path = master_log_path
    os.makedirs(output_dir, exist_ok=True)
    
    # Auditoria config
    auditor = ReviewAuditor(base_output_dir=os.path.join(data_storage, "saida", "auditoria"))
    def update_dashboards():
        pass # Migrado para SSE via serve_dashboard.py

    state_mgr = StateManager(on_event_callback=update_dashboards)
    
    # Lógica de Ingestão e Calibração Dinâmica (0% Hardcode)
    ingestion_cfg = config.get("ingestion", {})
    mode = ingestion_cfg.get("mode", "calibration")
    limit_calib = ingestion_cfg.get("calibration_limit", 50)
    limit_main = ingestion_cfg.get("main_limit", 1000)
    ncbi_rate_limit = float(ingestion_cfg.get("ncbi_rate_limit", 3.0))
    
    LIMIT = limit_main if mode == "main" else limit_calib
    print(f"\n[Modo de Ingestão: {mode.upper()}] Limite por base definido para: {LIMIT}")
    
    # Limpa o arquivo mestre para não poluir a rodada atual com artigos anteriores
    if os.path.exists(master_log_path):
        os.remove(master_log_path)
        print("    [!] PRISMA_LOG_MASTER.csv anterior limpo para nova rodada.")
        
    # Limpa os dados de Auditoria de Triagem (JSONs)
    audit_dir = os.path.join(data_storage, "saida", "auditoria")
    if os.path.exists(audit_dir):
        import glob
        for f in glob.glob(os.path.join(audit_dir, "**/*.json"), recursive=True):
            try:
                os.remove(f)
            except:
                pass
        print("    [!] Dados de Auditoria de Triagem limpos para nova rodada.")
        
    # Salvar Snapshot da Configuração para Rastreabilidade (Data Provenance)
    os.makedirs(audit_dir, exist_ok=True)
    config_snapshot_path = os.path.join(audit_dir, f"CONFIG_SNAPSHOT_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.json")
    with open(config_snapshot_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    print(f"    [!] Fotografia da configuração salva em: {config_snapshot_path}")
    
    state_mgr.set_active_state("fase0_ingestion", "Fase 0: Ingestão de API", LIMIT, current_task="Buscando artigos via PubMed e OpenAlex...")
    
    # 1. Fetch das bases
    pubmed_articles = fetch_pubmed(query_string, LIMIT, rate_limit=ncbi_rate_limit)
    openalex_articles = fetch_openalex(query_string, LIMIT)
    
    all_articles = pubmed_articles + openalex_articles
    
    
    # Inicializa deduplicador (agora limpo)
    deduplicator = Deduplicator(master_log_path)
    
    state_mgr.update_state(current_task="Deduplicando artigos e preparando Master Log...")
    
    # 2. Processamento e Deduplicação
    final_list = []
    duplicatas_count = 0
    
    for art in all_articles:
        # Padroniza chaves do dict do deduplicator
        dedup_record = {"doi": art.get("DOI"), "title": art.get("Title")}
        
        if deduplicator.is_duplicate(dedup_record):
            duplicatas_count += 1
        else:
            final_list.append(art)
            deduplicator.add_to_seen(dedup_record)
            
    print(f"\n[Resumo da Ingestão]")
    print(f"Total coletado: {len(all_articles)}")
    print(f"Duplicatas removidas: {duplicatas_count}")
    print(f"Artigos válidos para o Master Log: {len(final_list)}")

    # Informa ao StateManager o total real de artigos (pós-deduplicação).
    # Isso elimina o hardcode na View que antes mascarava a barra de progresso da Fase 0.
    state_mgr.update_target(len(final_list))
    
    # 3. Gravar no Master Log
    file_exists = os.path.exists(master_log_path)
    
    fieldnames = [
        "Title", "Authors", "Year", "Journal", "DOI", 
        "Abstract", "Status", "Exclusion_Reason", "PDF_status",
        "Full_text_source", "Source", "Machine_ID", "Ingestion_Date"
    ]
    
    with open(master_log_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
            
        machine_id = os.environ.get("MACHINE_ID", "local")
        today = datetime.now().strftime("%Y-%m-%d")
        
        for idx, art in enumerate(final_list, 1):
            art["Status"] = "Aguardando Triagem Fase 1"
            art["Exclusion_Reason"] = ""
            art["PDF_status"] = "pending"
            art["Full_text_source"] = ""
            art["Machine_ID"] = machine_id
            art["Ingestion_Date"] = today
            writer.writerow(art)
            
            # Emitir evento para o Dashboard Web
            auditor.save_inference_shard(phase=0, item_id=f"ingest_{idx}_{art.get('Source', 'API')}", payload={
                "article_metadata": {
                    "title": art.get("Title", ""),
                    "doi": art.get("DOI", ""),
                    "source": art.get("Source", ""),
                    "year": art.get("Year", "")
                },
                "status": "INGESTED",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            })
            
    print(f"    [!] O arquivo PRISMA_LOG_MASTER.csv foi atualizado com sucesso em {master_log_path}")
    
    state_mgr.update_state(processed=len(final_list), success=len(final_list), current_task="Ingestão Finalizada.", finish=True)
    
if __name__ == "__main__":
    main()
