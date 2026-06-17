import os
import sys
import pytest
from unittest.mock import patch, MagicMock

# Ajusta o sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'scripts', 'review_pipeline')))

from run_ingestion_api import main as ingestion_main
from run_fase1 import main as fase1_main
from core.hitl_recalibrator import HITLRecalibrator

@pytest.fixture
def mock_env():
    with patch("sys.argv", ["script.py", "--config", "criteria_config.yaml"]):
        yield

def mock_requests_get(*args, **kwargs):
    url = args[0]
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    
    if "esearch.fcgi" in url:
        mock_resp.json.return_value = {"esearchresult": {"idlist": ["123", "456"]}}
    elif "efetch.fcgi" in url:
        # Retorna um XML mockado para os 2 artigos
        xml_content = """<?xml version="1.0"?>
        <PubmedArticleSet>
            <PubmedArticle>
                <MedlineCitation><PMID>123</PMID><Article><ArticleTitle>Mock 1</ArticleTitle><Abstract><AbstractText>Abstract 1</AbstractText></Abstract></Article></MedlineCitation>
            </PubmedArticle>
            <PubmedArticle>
                <MedlineCitation><PMID>456</PMID><Article><ArticleTitle>Mock 2</ArticleTitle><Abstract><AbstractText>Abstract 2</AbstractText></Abstract></Article></MedlineCitation>
            </PubmedArticle>
        </PubmedArticleSet>
        """
        mock_resp.content = xml_content.encode('utf-8')
    elif "api.openalex.org" in url:
        mock_resp.json.return_value = {
            "results": [
                {"id": "W1", "title": "OpenAlex 1", "abstract_inverted_index": {"Abstract": [0], "OA1": [1]}}
            ]
        }
    elif "/api/tags" in url:
        # Mock Ollama check_alive
        mock_resp.json.return_value = {"models": [{"name": "llama3"}]}
    else:
        mock_resp.json.return_value = {}
        
    return mock_resp

def mock_requests_post(*args, **kwargs):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    # Mock do Ollama para a triagem LLM
    mock_resp.json.return_value = {
        "response": '{"final_decision": "INCLUIR", "reasoning": "Teste E2E aprovou."}',
        "prompt_eval_count": 10,
        "eval_count": 5
    }
    return mock_resp

@patch("requests.get", side_effect=mock_requests_get)
@patch("requests.post", side_effect=mock_requests_post)
@patch("time.sleep", return_value=None) # Acelera o teste removendo rate limits
def test_e2e_full_pipeline(mock_sleep, mock_post, mock_get, mock_env):
    # 1. Executa Ingestão
    try:
        ingestion_main()
    except SystemExit as e:
        assert e.code == 0, "Ingestion failed"
        
    # Verifica se CSV foi criado
    csv_path = ".specify/memory/data_storage/saida/PRISMA_LOG_MASTER.csv"
    assert os.path.exists(csv_path), "CSV de Ingestão não foi criado."
    
    # 2. Executa Fase 1 (Triagem)
    try:
        fase1_main()
    except SystemExit as e:
        assert e.code == 0, "Fase 1 failed"
        
    # Verifica se os artigos ganharam status
    import csv
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        
    assert len(rows) > 0
    assert rows[0]["Status"] == "Incluído (Fase 1)", "O LLM mockado mandou INCLUIR, mas não salvou."

    # 3. Simula ação do HITL no arquivo (Humano reverteu para EXCLUIR)
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=reader.fieldnames + ["Human_Override", "Human_Justification"])
        writer.writeheader()
        rows[0]["Human_Override"] = "EXCLUIR"
        rows[0]["Human_Justification"] = "O robô errou no E2E"
        writer.writerows(rows)
        
    # 4. Aciona Recalibrador HITL
    # Muda o mock do post para devolver a nova regra
    mock_post.side_effect = lambda *args, **kwargs: MagicMock(
        status_code=200, 
        json=lambda: {"response": '{"decision_rule": "Nova Regra E2E", "criteria": {}}'}
    )
    
    recalibrator = HITLRecalibrator()
    success = recalibrator.run_recalibration(csv_path)
    assert success is True, "A recalibração falhou"
    
    # Valida YAML
    import yaml
    with open("criteria_config.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)
        assert config["screening_phase"]["decision_rule"] == "Nova Regra E2E"
