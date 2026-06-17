# scripts/review_pipeline/run_fase05_embedding.py | Atualizado em: 15-06-2026 18:34:00(GMT-04:00)
import os
import sys
import csv
import json
import yaml
import time
from dotenv import load_dotenv

load_dotenv()

# Setup paths
sys.path.insert(0, os.path.dirname(__file__))
root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from core.embedding_engine import EmbeddingEngine
from core.pgvector_client import PgvectorClient
from core.state_manager import StateManager
from core.auditor import ReviewAuditor
from core.config_manager import get_data_storage_path
from core.terminal import (
    print_section_header, show_progress_bar, print_step,
    print_success, print_error, setup_interrupt_handler
)

def ensure_csv_columns(csv_path: str, new_cols: list) -> None:
    if not os.path.exists(csv_path):
        return
        
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            return
            
    needs_update = False
    for col in new_cols:
        if col not in header:
            header.append(col)
            needs_update = True
            
    if needs_update:
        # Lê tudo
        rows = []
        with open(csv_path, "r", encoding="utf-8") as f:
            dict_reader = csv.DictReader(f)
            for row in dict_reader:
                for col in new_cols:
                    if col not in row:
                        row[col] = ""
                rows.append(row)
        # Escreve de volta
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)


def main():
    setup_interrupt_handler(router=None)
    
    print_section_header("Fase 0.5: Embedding Pre-filter Semântico")
    
    config_path = os.path.join(root_dir, "criteria_config.yaml")
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
        
    embed_cfg = config.get("embedding_prefilter", {})
    if not embed_cfg.get("enabled", True):
        print_step("Pré-filtro desabilitado no yaml. Pulando fase 0.5.")
        return

    threshold = float(embed_cfg.get("embed_threshold", 0.45))
    batch_size = int(embed_cfg.get("batch_size", 10))
    
    print_step(f"Carregando dependências (Threshold = {threshold})...")
    engine = EmbeddingEngine(config)
    pg_client = PgvectorClient(config)
    auditor = ReviewAuditor()
    state = StateManager()
    
    csv_path = os.path.join(root_dir, get_data_storage_path(config_path), "saida", "PRISMA_LOG_MASTER.csv")
    if not os.path.exists(csv_path):
        print_error("PRISMA_LOG_MASTER.csv não encontrado.")
        sys.exit(1)
        
    # Garante colunas
    ensure_csv_columns(csv_path, ["similarity_score", "relevance_score", "community_context", "collection", "embed_indexed_at"])

    # Ler todos os artigos
    articles = []
    with open(csv_path, "r", encoding="utf-8") as f:
        articles = list(csv.DictReader(f))
        
    pendentes = [i for i, a in enumerate(articles) if a.get("Status") == "Aguardando Pré-filtro"]
    
    if not pendentes:
        print_success("Nenhum artigo pendente para pré-filtro.")
        return
        
    print_step(f"Iniciando pré-filtro de {len(pendentes)} artigos...")
    
    state.set_active_state(
        phase_dir="fase05_embedding",
        phase_name="Embedding Pre-filter",
        total_target=len(pendentes),
        current_task="Gerando embedding do PCC..."
    )
    
    pcc_emb = engine.pcc_embedding
    if not pcc_emb:
        print_error("Falha ao gerar embedding do PCC.")
        sys.exit(1)
        
    total_processed = 0
    total_excluded = 0
    total_fails = 0
    
    # Processa em lotes
    for i in range(0, len(pendentes), batch_size):
        batch_indices = pendentes[i:i+batch_size]
        batch_texts = []
        for idx in batch_indices:
            title = articles[idx].get("Title", "")
            abstract = articles[idx].get("Abstract", "")
            batch_texts.append(f"{title}\n{abstract}")
            
        current_task = f"Lote {i//batch_size + 1}: Embedding de {len(batch_texts)} abstracts..."
        state.update_state(current_task=current_task)
        
        embeddings = engine.embed_batch(batch_texts)
        
        for local_idx, idx in enumerate(batch_indices):
            emb = embeddings[local_idx]
            art = articles[idx]
            doi = art.get("DOI", "")
            
            if not emb:
                total_fails += 1
                continue
                
            score = engine.cosine_similarity(pcc_emb, emb)
            art["similarity_score"] = f"{score:.4f}"
            
            # Decisão
            if score < threshold:
                art["Status"] = "Excluído (Pré-filtro Semântico)"
                total_excluded += 1
            else:
                art["Status"] = "Aguardando Triagem F1"
                
            # Dual write abstract
            art_dict = {
                "doi": doi,
                "title": art.get("Title", ""),
                "abstract": art.get("Abstract", ""),
                "similarity_score": score
            }
            pg_client.insert_abstract_chunk(art_dict, emb)
            
            # Auditoria
            shard = {
                "doi": doi,
                "pcc_score": score,
                "threshold_used": threshold,
                "decision": art["Status"]
            }
            auditor.save_inference_shard(0.5, doi or str(idx), shard)
            total_processed += 1
            
        show_progress_bar(total_processed, len(pendentes))
        state.update_state(
            processed=len(batch_indices), 
            success=len(batch_indices)-total_fails,
            fails=total_fails,
            excluded=total_excluded
        )
        
        # Salva o CSV a cada batch para não perder progresso
        fieldnames = articles[0].keys()
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(articles)

    state.update_state(finish=True, current_task="Concluído")
    print("\n")
    print_success(f"Fase 0.5 concluída: {total_processed} processados, {total_excluded} excluídos.")

if __name__ == "__main__":
    main()
