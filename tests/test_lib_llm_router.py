import pytest
from unittest.mock import patch, MagicMock
from scripts.review_pipeline.core.lib_llm_router import LLMRouter

@pytest.fixture
def mock_router():
    with patch("scripts.review_pipeline.core.lib_llm_router.LLMRouter._load_config"):
        router = LLMRouter(config_path="dummy.yaml")
        # Mock default config
        router.router_cfg = {
            "backend": "remote",
            "strategy": "fallback",
            "allow_cloud_fallback": False,
            "url_remote": "http://remote:11434",
            "model_remote": "llama3",
            "num_ctx_remote": 4096,
            "url_local": "http://localhost:11434",
            "model_local": "llama3",
            "num_ctx_local": None, # Null logic test
            "api_key_cloud": "fake_key"
        }
        return router

def test_vram_shielding_options(mock_router):
    # Mock para não fazer requests reais
    mock_router.check_ollama_alive = MagicMock(return_value=True)
    mock_router.query_ollama = MagicMock(return_value=({"response": "ok"}, "remote", "llama3", {}))
    
    # Executa generate
    mock_router.generate("screening", "prompt teste")
    
    # Verifica como o query_ollama foi chamado (esperamos options={"num_ctx": 4096} para remote)
    mock_router.query_ollama.assert_called_once()
    args, kwargs = mock_router.query_ollama.call_args
    assert kwargs.get("options") == {"num_ctx": 4096}

def test_vram_shielding_null_logic(mock_router):
    # Altera backend para local (onde num_ctx_local é nulo)
    mock_router.router_cfg["backend"] = "local"
    
    mock_router.check_ollama_alive = MagicMock(return_value=True)
    mock_router.query_ollama = MagicMock(return_value=({"response": "ok"}, "local", "llama3", {}))
    
    mock_router.generate("screening", "prompt teste")
    
    # Esperamos que options seja None
    args, kwargs = mock_router.query_ollama.call_args
    assert kwargs.get("options") is None

def test_fallback_cloud_blocked_by_flag(mock_router):
    # Força os nós locais e remotos a falharem
    mock_router.check_ollama_alive = MagicMock(return_value=False)
    
    # Tenta rodar (a flag allow_cloud_fallback é False)
    res, b, m, _ = mock_router.generate("screening", "prompt teste")
    
    assert res is None
    assert b == "none"

def test_fallback_cloud_allowed_by_flag(mock_router):
    # Permite cloud
    mock_router.router_cfg["allow_cloud_fallback"] = True
    mock_router.check_ollama_alive = MagicMock(return_value=False) # Nós locais/remotos falham
    
    # Mock do query_cloud
    with patch.object(mock_router, "query_cloud", return_value=({"response": "cloud_ok"}, "cloud", "gemini", {})):
        res, b, m, _ = mock_router.generate("screening", "prompt teste")
        
        assert res == {"response": "cloud_ok"}
        assert b == "cloud"
