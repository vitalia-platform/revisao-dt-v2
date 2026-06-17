# scripts/review_pipeline/embed_and_index.py | Atualizado em: 15-06-2026 18:39:00(GMT-04:00)
import os
import sys
import csv
import json
import uuid
import argparse
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(__file__))
root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from core.pgvector_client import PgvectorClient
from core.embedding_engine import EmbeddingEngine
from core.config_manager import load_config, get_data_storage_path
from core import terminal
from run_fase2_extraction import extract_pdf_text, extract_xml_text

def get_extracted_json_from_shard(audit_dir: str, filename: str) -> dict:
    """Procura no diretório de shards da fase 2 pelo filename do PDF/XML."""
    if not os.path.exists(audit_dir):
        return {}
        
    safe_name = "".join([c if c.isalnum() else "_" for c in filename])[:80]
    shard_path = os.path.join(audit_dir, f"{safe_name}.json")
    
    if os.path.exists(shard_path):
        try:
            with open(shard_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("parsed_data", {})
        except Exception:
            pass
    return {}

def main():
    parser = argparse.ArgumentParser(description="Fase 3 — Embedding & Dual Write Indexing")
    parser.add_argument("--max", type=int, default=0, help="Limita o número de artigos para testar")
    args = parser.parse_args()

    terminal.print_section_header("FASE 3 — EMBEDDING & INDEXING (DUAL WRITE)")
    
    config = load_config("criteria_config.yaml")
    pg_client = PgvectorClient(config)
    try:
        pg_client.get_pgvector_stats()
    except Exception:
        terminal.print_error("Falha ao conectar no PostgreSQL. Abortando.")
        sys.exit(1)
        
    embed_engine = EmbeddingEngine(config)
        
    data_storage = get_data_storage_path("criteria_config.yaml")
    extraction_csv_path = os.path.join(data_storage, "saida", "EXTRACTION_LOG.csv")
    pdf_dir = os.path.join(data_storage, "fichamentos", "pdfs")
    xml_dir = os.path.join(data_storage, "fichamentos", "xmls")
    audit_fase2_dir = os.path.join(data_storage, "saida", "auditoria", "fase2")
    
    if not os.path.exists(extraction_csv_path):
        terminal.print_error(f"Arquivo {extraction_csv_path} não encontrado.")
        sys.exit(1)

    articles = []
    with open(extraction_csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            articles.append(row)
            
    if args.max > 0:
        articles = articles[:args.max]
        
    processed = 0
    total = len(articles)
    
    for idx, art in enumerate(articles, 1):
        filename = art.get("Filename", "")
        title = art.get("Original_Title", "")
        doi = art.get("DOI", "")
        article_id = doi if doi else f"local_{uuid.uuid4().hex[:8]}"
        
        terminal.show_progress_bar(idx, total, success=processed, skipped=0, erros=0)
        terminal.print_step(f"Indexando: {title[:60]}...")
        
        # Obter texto completo
        full_text = ""
        filepath_pdf = os.path.join(pdf_dir, filename)
        filepath_xml = os.path.join(xml_dir, filename)
        
        if os.path.exists(filepath_xml):
            full_text = extract_xml_text(filepath_xml)
        elif os.path.exists(filepath_pdf):
            full_text = extract_pdf_text(filepath_pdf)
            
        if not full_text:
            full_text = "Sem texto extraído."
            
        # Obter extracted_json do shard da fase 2
        extracted_json = get_extracted_json_from_shard(audit_fase2_dir, filename)
        if not extracted_json:
            # Fallback para as colunas do CSV
            extracted_json = {
                "study_design": art.get("Study_Design", ""),
                "key_findings": art.get("Key_Numerical_Results", ""),
                "dt_framework": art.get("Technology_Type", "")
            }
            
        collection = art.get("Technology_Type", "Indefinido")
        
        try:
            from langchain_text_splitters import MarkdownTextSplitter
            
            chunk_size = config.get("embedding_prefilter", {}).get("chunking_strategy", {}).get("chunk_size", 1000)
            chunk_overlap = config.get("embedding_prefilter", {}).get("chunking_strategy", {}).get("overlap", 200)
            
            splitter = MarkdownTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
            
            # Se full_text estiver limpo (Markdown), faz o split semântico
            chunks = splitter.split_text(full_text)
            
            if not chunks:
                chunks = ["Sem conteúdo extraído."]
                
            terminal.print_step(f"Artigo fatiado em {len(chunks)} chunks semânticos.")
            
            for i, chunk_text in enumerate(chunks):
                # Anexar metadados básicos no início do chunk para preservar o contexto no DB
                chunk_text_to_embed = f"Title: {title}\n(Part {i+1}/{len(chunks)})\n\n{chunk_text}"
                
                embedding = embed_engine.embed_text(chunk_text_to_embed)
                
                # Dual Write
                pg_client.dual_write(
                    article={"doi": article_id, "title": title},
                    extraction=extracted_json,
                    embedding=embedding,
                    collections=[f"dt-saude-positiva/{collection}"]
                )
            
            processed += 1
            terminal.print_success("Dual write executado com sucesso para todos os chunks.")
        except Exception as e:
            terminal.print_error(f"Falha no dual write ou chunking: {e}")
            
    terminal.print_section_header("Executando Vacuum e Analyze")
    try:
        pg_client.run_vacuum_analyze()
        terminal.print_success("Manutenção do banco concluída.")
    except Exception as e:
        terminal.print_error(f"Erro na manutenção do banco: {e}")
        
    terminal.print_success(f"Fase 3 finalizada: {processed}/{total} artigos indexados.")

if __name__ == "__main__":
    main()
