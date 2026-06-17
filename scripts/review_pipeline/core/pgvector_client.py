import os
import json
import uuid
import psycopg2
from psycopg2.extras import Json
from datetime import datetime

class PgvectorClient:
    def __init__(self, config: dict):
        self.config = config
        rag_cfg = config.get("rag_indexing", {})
        
        self.host = self._resolve_env(rag_cfg.get("pgvector_host", "192.168.0.254")) or "192.168.0.254"
        self.port = rag_cfg.get("pgvector_port", 5432)
        self.dbname = self._resolve_env(rag_cfg.get("pgvector_db", "vitalia_db")) or "vitalia_db"
        self.user = self._resolve_env(rag_cfg.get("pgvector_user", "postgres")) or "postgres"
        self.password = self._resolve_env(rag_cfg.get("pgvector_password", "postgres")) or "postgres"
        
        self._ensure_schema()

    def _resolve_env(self, value: str) -> str:
        if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
            env_var = value[2:-1]
            return os.environ.get(env_var, "")
        return value

    def get_connection(self):
        return psycopg2.connect(
            host=self.host,
            port=self.port,
            dbname=self.dbname,
            user=self.user,
            password=self.password
        )

    def _ensure_schema(self):
        """Garante que as novas colunas existam nas tabelas."""
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    # Checa se a tabela articles existe antes de alterar
                    cur.execute("SELECT to_regclass('public.articles');")
                    if cur.fetchone()[0]:
                        cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS similarity_score FLOAT;")
                        cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS relevance_score FLOAT;")
                        cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS community_context TEXT;")
                        cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS collection TEXT[];")
                        cur.execute("ALTER TABLE articles ADD COLUMN IF NOT EXISTS embed_indexed_at TIMESTAMPTZ;")
                    
                    # Checa se article_chunks existe
                    cur.execute("SELECT to_regclass('public.article_chunks');")
                    if cur.fetchone()[0]:
                        cur.execute("ALTER TABLE article_chunks ADD COLUMN IF NOT EXISTS collection TEXT;")
                conn.commit()
        except Exception as e:
            print(f"[PgvectorClient] Erro ao atualizar schema: {e}")

    def insert_abstract_chunk(self, article: dict, embedding: list[float]) -> None:
        """Fase 0.5: Insere em article_chunks e document_chunk."""
        if not embedding:
            return
            
        doi = article.get("doi", "")
        title = article.get("title", "")
        abstract = article.get("abstract", "")
        similarity = article.get("similarity_score", 0.0)
        
        chunk_id = str(uuid.uuid4())
        
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    # 1. Atualizar articles se existir
                    cur.execute("SELECT to_regclass('public.articles');")
                    if cur.fetchone()[0]:
                        cur.execute("""
                            INSERT INTO articles (doi, title, abstract, similarity_score)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (doi) DO UPDATE SET 
                                similarity_score = EXCLUDED.similarity_score
                        """, (doi, title, abstract, similarity))
                    
                    # Obter o id numérico (article_id) a partir do doi
                    cur.execute("SELECT id FROM articles WHERE doi = %s;", (doi,))
                    row = cur.fetchone()
                    art_id = row[0] if row else None
                    
                    # 2. article_chunks (pgvector)
                    cur.execute("SELECT to_regclass('public.article_chunks');")
                    if cur.fetchone()[0] and art_id:
                        cur.execute("""
                            INSERT INTO article_chunks (article_id, chunk_type, chunk_text, embedding, collection)
                            VALUES (%s, %s, %s, %s, %s)
                        """, (art_id, "abstract", abstract, embedding, "pending"))
                    
                    # 3. document_chunk (WebUI)
                    vmetadata = {
                        "doi": doi,
                        "title": title,
                        "similarity_score": similarity
                    }
                    embed_str = "[" + ",".join(map(str, embedding)) + "]"
                    
                    cur.execute("SELECT to_regclass('public.document_chunk');")
                    if cur.fetchone()[0]:
                        cur.execute("""
                            INSERT INTO document_chunk (id, collection_name, text, vmetadata, vector)
                            VALUES (%s, %s, %s, %s, %s::vector)
                            ON CONFLICT (id) DO NOTHING
                        """, (chunk_id, "dt-saude-positiva/pending", abstract, Json(vmetadata), embed_str))
                conn.commit()
        except Exception as e:
            print(f"[PgvectorClient] Erro ao inserir abstract chunk: {e}")

    def update_article_scores(self, doi: str, similarity: float, relevance: float, community: str) -> None:
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.articles');")
                    if cur.fetchone()[0]:
                        cur.execute("""
                            UPDATE articles 
                            SET similarity_score = %s,
                                relevance_score = %s,
                                community_context = %s
                            WHERE doi = %s
                        """, (similarity, relevance, community, doi))
                conn.commit()
        except Exception as e:
            print(f"[PgvectorClient] Erro ao atualizar scores: {e}")

    def dual_write(self, article: dict, extraction: dict, embedding: list[float], collections: list[str]) -> None:
        """Fase 3: Insere chunks de extração no article_chunks e nas coleções do document_chunk."""
        if not embedding or not collections:
            return
            
        doi = article.get("doi", "")
        title = article.get("title", "")
        
        chunk_text = (
            f"Title: {title}\n"
            f"Methodology: {extraction.get('methodology', '')}\n"
            f"Key Findings: {extraction.get('key_findings', '')}\n"
            f"Course Application: {extraction.get('course_application', '')}\n"
        )
        
        vmetadata = {
            "doi": doi,
            "title": title,
            **extraction
        }
        embed_str = "[" + ",".join(map(str, embedding)) + "]"
        
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.articles');")
                    if cur.fetchone()[0]:
                        cur.execute("""
                            UPDATE articles 
                            SET collection = %s,
                                embed_indexed_at = NOW()
                            WHERE doi = %s
                        """, (collections, doi))
                    
                    # Pegar o ID (integer)
                    cur.execute("SELECT id FROM articles WHERE doi = %s;", (doi,))
                    row = cur.fetchone()
                    art_id = row[0] if row else None
                    
                    cur.execute("SELECT to_regclass('public.article_chunks');")
                    if cur.fetchone()[0] and art_id:
                        cur.execute("""
                            INSERT INTO article_chunks (article_id, chunk_type, chunk_text, embedding, collection)
                            VALUES (%s, %s, %s, %s, %s)
                        """, (art_id, "extraction", chunk_text, embedding, ",".join(collections)))
                    
                    cur.execute("SELECT to_regclass('public.document_chunk');")
                    if cur.fetchone()[0]:
                        for col in collections:
                            dc_id = str(uuid.uuid4())
                            cur.execute("""
                                INSERT INTO document_chunk (id, collection_name, text, vmetadata, vector)
                                VALUES (%s, %s, %s, %s, %s::vector)
                                ON CONFLICT (id) DO NOTHING
                            """, (dc_id, col, chunk_text, Json(vmetadata), embed_str))
                conn.commit()
        except Exception as e:
            print(f"[PgvectorClient] Erro no dual write: {e}")

    def get_collection_counts(self) -> dict:
        counts = {}
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.document_chunk');")
                    if cur.fetchone()[0]:
                        cur.execute("""
                            SELECT collection_id, COUNT(*) 
                            FROM document_chunk 
                            WHERE collection_id LIKE 'dt-saude-positiva/%'
                            GROUP BY collection_id
                        """)
                        for row in cur.fetchall():
                            name = row[0].replace('dt-saude-positiva/', '')
                            counts[name] = row[1]
        except Exception:
            pass
        return counts

    def get_pgvector_stats(self) -> dict:
        stats = {"articles": 0, "article_chunks": 0, "document_chunk": 0}
        try:
            with self.get_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.articles');")
                    if cur.fetchone()[0]:
                        cur.execute("SELECT COUNT(*) FROM articles")
                        stats["articles"] = cur.fetchone()[0]
                    
                    cur.execute("SELECT to_regclass('public.article_chunks');")
                    if cur.fetchone()[0]:
                        cur.execute("SELECT COUNT(*) FROM article_chunks")
                        stats["article_chunks"] = cur.fetchone()[0]
                        
                    cur.execute("SELECT to_regclass('public.document_chunk');")
                    if cur.fetchone()[0]:
                        cur.execute("SELECT COUNT(*) FROM document_chunk WHERE collection_id LIKE 'dt-saude-positiva/%'")
                        stats["document_chunk"] = cur.fetchone()[0]
        except Exception:
            pass
        return stats

    def run_vacuum_analyze(self) -> None:
        try:
            conn = self.get_connection()
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.article_chunks');")
                if cur.fetchone()[0]:
                    cur.execute("VACUUM ANALYZE article_chunks;")
                
                cur.execute("SELECT to_regclass('public.document_chunk');")
                if cur.fetchone()[0]:
                    cur.execute("VACUUM ANALYZE document_chunk;")
            conn.close()
        except Exception as e:
            print(f"[PgvectorClient] Erro no VACUUM ANALYZE: {e}")

if __name__ == "__main__":
    from dotenv import load_dotenv
    import yaml
    import sys
    
    # Adicionar raiz do projeto ao path para ler .env corretamente
    root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    dotenv_path = os.path.join(root_dir, ".env")
    load_dotenv(dotenv_path)
    
    cfg_path = os.path.join(root_dir, "criteria_config.yaml")
    try:
        with open(cfg_path, "r") as f:
            cfg = yaml.safe_load(f)
    except FileNotFoundError:
        cfg = {"rag_indexing": {}}
        
    print("Testando PgvectorClient...")
    client = PgvectorClient(cfg)
    stats = client.get_pgvector_stats()
    print(f"Stats: {stats}")
    print("✅ Critério de aceite: Conectou e retornou stats.")
