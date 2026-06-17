# scripts/review_pipeline/core/embedding_engine.py
import requests
import math

class EmbeddingEngine:
    def __init__(self, config: dict):
        self.config = config
        self.model = self.config.get("embedding_prefilter", {}).get("model", "nomic-embed-text")
        
        # Obter URL do Ollama. Usa a infraestrutura existente
        infra = self.config.get("infrastructure", {}).get("llm_router", {})
        # Expande fallback se vier sem env (ex: modo teste)
        ollama_url = infra.get("ollama_url", "http://192.168.0.254:11434")
        if ollama_url == "${OLLAMA_BASE_URL}":
            ollama_url = "http://192.168.0.254:11434"
        self.base_url = ollama_url.rstrip("/")
        
        # Cache para o embedding do PCC
        self._pcc_embedding_cache = None

    def embed_text(self, text: str) -> list[float]:
        """Gera embedding 768d via Ollama."""
        url = f"{self.base_url}/api/embeddings"
        payload = {
            "model": self.model,
            "prompt": text
        }
        try:
            res = requests.post(url, json=payload, timeout=30)
            res.raise_for_status()
            return res.json().get("embedding", [])
        except requests.exceptions.RequestException as e:
            print(f"[EmbeddingEngine] Erro ao gerar embedding: {e}")
            return []

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Gera embeddings em lote — mantém conexão HTTP aberta para performance."""
        # Ollama API de embeddings atualmente não suporta lista de prompts nativamente em todas as versões.
        # Faremos requests em série, mas usando a mesma sessão HTTP para reaproveitar conexões.
        embeddings = []
        url = f"{self.base_url}/api/embeddings"
        
        with requests.Session() as session:
            for text in texts:
                if not text.strip():
                    embeddings.append([])
                    continue
                    
                payload = {"model": self.model, "prompt": text}
                try:
                    res = session.post(url, json=payload, timeout=30)
                    res.raise_for_status()
                    embeddings.append(res.json().get("embedding", []))
                except requests.exceptions.RequestException as e:
                    print(f"[EmbeddingEngine] Erro no batch (prompt truncado): {e}")
                    embeddings.append([])
        
        return embeddings

    @staticmethod
    def cosine_similarity(a: list[float], b: list[float]) -> float:
        """Calcula similaridade de cosseno puro em Python sem numpy."""
        if not a or not b or len(a) != len(b):
            return 0.0
            
        dot_product = sum(x * y for x, y in zip(a, b))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(x * x for x in b))
        
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
            
        return dot_product / (norm_a * norm_b)

    @property
    def pcc_embedding(self) -> list[float]:
        """Retorna o embedding do PCC configurado no projeto (com cache na memória)."""
        if self._pcc_embedding_cache is not None:
            return self._pcc_embedding_cache
            
        pcc_text = self.config.get("project", {}).get("pcc_question", "")
        if not pcc_text:
            print("[EmbeddingEngine] Aviso: pcc_question não definido no yaml!")
            return []
            
        print(f"[EmbeddingEngine] Gerando embedding base do PCC ({len(pcc_text)} chars)...")
        self._pcc_embedding_cache = self.embed_text(pcc_text)
        return self._pcc_embedding_cache

if __name__ == "__main__":
    # Teste de Unidade / Critério de Aceite
    print("Iniciando teste unitário de EmbeddingEngine...")
    test_config = {
        "embedding_prefilter": {"model": "nomic-embed-text"},
        "infrastructure": {"llm_router": {"ollama_url": "http://192.168.0.254:11434"}}
    }
    engine = EmbeddingEngine(test_config)
    
    texto_1 = "Design Thinking applied to community sports interventions for active aging."
    texto_2 = "Human-centered design in physical activity programs."
    texto_3 = "Molecular mechanisms of drug interaction in phase III clinical trials."
    
    print(f"Gerando embedding 1: {texto_1}")
    e1 = engine.embed_text(texto_1)
    print(f"Gerando embedding 2: {texto_2}")
    e2 = engine.embed_text(texto_2)
    print(f"Gerando embedding 3: {texto_3}")
    e3 = engine.embed_text(texto_3)
    
    if e1 and e2 and e3:
        sim_1_2 = engine.cosine_similarity(e1, e2)
        sim_1_3 = engine.cosine_similarity(e1, e3)
        
        print(f"Score (1 vs 2 - próximos): {sim_1_2:.4f}")
        print(f"Score (1 vs 3 - distantes): {sim_1_3:.4f}")
        
        if sim_1_2 > sim_1_3:
            print("✅ Critério de aceite concluído: Cálculo de similaridade coeso.")
        else:
            print("❌ Falha na coesão do cosseno.")
    else:
        print("❌ Falha de conexão com Ollama para gerar vetores.")
