# scripts/review_pipeline/setup_pgvector.py | Atualizado em: 15-06-2026 14:35:00(GMT-04:00)
"""
Inicializa o schema RAG no pgvector para a Base de Conhecimento do Curso.
Tema: Design Thinking aplicado à Saúde Positiva.

Uso:
    python scripts/review_pipeline/setup_pgvector.py [--drop-existing]

Flags:
    --drop-existing  Remove tabelas existentes antes de recriar (CUIDADO: destrói dados)
"""

import os
import sys
import argparse
from pathlib import Path
from dotenv import load_dotenv

# Carrega .env da raiz do projeto
root_dir = Path(__file__).resolve().parent.parent.parent
load_dotenv(root_dir / ".env")

try:
    import psycopg2
    from psycopg2.extras import execute_values
except ImportError:
    print("[ERRO] psycopg2 não encontrado. Instale: pip install psycopg2-binary")
    sys.exit(1)


def get_connection():
    """Retorna conexão ao pgvector usando credenciais do .env."""
    host = os.environ.get("NO2_SERVER_IP", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = os.environ.get("POSTGRES_DB", "vitalia_db")
    user = os.environ.get("POSTGRES_USER", "vitalia_admin")
    password = os.environ.get("POSTGRES_PASSWORD", "")

    if not password:
        print("[ERRO] POSTGRES_PASSWORD não definida no .env")
        sys.exit(1)

    conn = psycopg2.connect(
        host=host, port=port, dbname=db, user=user, password=password
    )
    return conn


DDL_DROP = """
DROP TABLE IF EXISTS article_chunks CASCADE;
DROP TABLE IF EXISTS articles CASCADE;
"""

DDL_CREATE = """
-- Ativa extensão vetorial
CREATE EXTENSION IF NOT EXISTS vector;

-- ============================================================
-- Tabela principal: metadados de cada artigo
-- ============================================================
CREATE TABLE IF NOT EXISTS articles (
    id               SERIAL PRIMARY KEY,
    doi              TEXT UNIQUE,
    title            TEXT NOT NULL,
    authors          TEXT,
    year             INTEGER,
    journal          TEXT,
    abstract         TEXT,
    source           TEXT,                  -- PubMed | OpenAlex | etc.
    status_fase1     TEXT,                  -- Incluído / Excluído
    exclusion_reason TEXT,
    cot_tags         TEXT,
    similarity_score REAL,                  -- Score do embedding pre-filter
    ingested_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at       TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- Tabela de chunks e embeddings
-- Cada artigo pode ter múltiplos chunks temáticos
-- ============================================================
CREATE TABLE IF NOT EXISTS article_chunks (
    id           SERIAL PRIMARY KEY,
    article_id   INTEGER REFERENCES articles(id) ON DELETE CASCADE,
    chunk_type   TEXT NOT NULL,    -- abstract | methodology | findings | pedagogy | full_extraction
    chunk_text   TEXT NOT NULL,
    embedding    VECTOR(768),      -- nomic-embed-text: 768 dimensões
    tema         TEXT,             -- cluster temático (Design Thinking, Salutogênese, etc.)
    -- Campos estruturados da extração (Fase 2)
    study_design            TEXT,
    methodology             TEXT,
    dt_framework            TEXT,
    positive_health_dim     TEXT,
    population              TEXT,
    setting                 TEXT,
    interprofessionality    TEXT,
    behavioral_change_theory TEXT,
    key_findings            TEXT,
    evidence_level          TEXT,
    limitations             TEXT,
    pedagogical_implications TEXT,
    course_application      TEXT,
    open_access_url         TEXT,
    -- Metadados de processamento
    model_used   TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- Índices
-- ============================================================

-- Índice ANN (IVFFlat) para busca semântica por cosseno
-- lists = ceil(sqrt(N)) onde N é o número esperado de registros
-- Para ~5000 chunks: sqrt(5000) ≈ 70 → usamos 100 para margem
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_cosine
    ON article_chunks USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

-- Índices auxiliares para filtros por tema e tipo
CREATE INDEX IF NOT EXISTS idx_chunks_tema       ON article_chunks (tema);
CREATE INDEX IF NOT EXISTS idx_chunks_type       ON article_chunks (chunk_type);
CREATE INDEX IF NOT EXISTS idx_articles_status   ON articles (status_fase1);
CREATE INDEX IF NOT EXISTS idx_articles_year     ON articles (year);
CREATE INDEX IF NOT EXISTS idx_articles_doi      ON articles (doi);

-- ============================================================
-- View auxiliar: artigos incluídos com contagem de chunks
-- ============================================================
CREATE OR REPLACE VIEW v_included_articles AS
SELECT
    a.id,
    a.doi,
    a.title,
    a.authors,
    a.year,
    a.journal,
    a.source,
    a.similarity_score,
    a.status_fase1,
    COUNT(c.id) AS chunk_count
FROM articles a
LEFT JOIN article_chunks c ON c.article_id = a.id
WHERE a.status_fase1 = 'Incluído (Fase 1)'
GROUP BY a.id
ORDER BY a.similarity_score DESC NULLS LAST, a.year DESC;
"""

DDL_VERIFY = """
SELECT
    c.relname AS table_name,
    pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind = 'r'
ORDER BY pg_total_relation_size(c.oid) DESC;
"""


def parse_args():
    parser = argparse.ArgumentParser(description="Setup do schema pgvector RAG")
    parser.add_argument(
        "--drop-existing",
        action="store_true",
        help="PERIGO: Remove tabelas existentes antes de criar. Use apenas em reset total.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    print("=" * 60)
    print(" SETUP PGVECTOR — Base RAG: DT aplicado à Saúde Positiva")
    print("=" * 60)

    conn = get_connection()
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            if args.drop_existing:
                print("\n[AVISO] Removendo tabelas existentes...")
                cur.execute(DDL_DROP)
                print("    Tabelas removidas.")

            print("\n[1/3] Criando extensão vector e tabelas...")
            cur.execute(DDL_CREATE)
            print("    ✓ Tabelas 'articles' e 'article_chunks' criadas.")
            print("    ✓ Índice IVFFlat (cosine, lists=100) criado.")
            print("    ✓ View 'v_included_articles' criada.")

            print("\n[2/3] Verificando schema...")
            cur.execute(DDL_VERIFY)
            rows = cur.fetchall()
            for name, size in rows:
                print(f"    Tabela: {name:30s} | Tamanho: {size}")

            print("\n[3/3] Verificando extensão vector...")
            cur.execute("SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';")
            row = cur.fetchone()
            if row:
                print(f"    ✓ Extensão: {row[0]} v{row[1]}")
            else:
                print("    [ERRO] Extensão vector NÃO encontrada!")

            conn.commit()

    except Exception as e:
        conn.rollback()
        print(f"\n[ERRO] Falha no setup: {e}")
        raise
    finally:
        conn.close()

    print("\n✅ Schema pgvector inicializado com sucesso!")
    print("   Próximo passo: rodar embed_and_index.py após a Fase 1.")


if __name__ == "__main__":
    main()
