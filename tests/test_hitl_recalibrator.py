import pytest
import csv
from unittest.mock import patch, MagicMock
from scripts.review_pipeline.core.hitl_recalibrator import HITLRecalibrator

@pytest.fixture
def mock_recalibrator():
    with patch("scripts.review_pipeline.core.hitl_recalibrator.LLMRouter") as MockRouter:
        return HITLRecalibrator(config_path="dummy_config.yaml")

def test_extract_human_overrides(mock_recalibrator):
    mock_csv_data = [
        {"DOI": "1", "Title": "Estudo 1", "Status": "Excluído (Fase 1)", "Human_Override": "INCLUIR", "Human_Justification": "A IA errou."},
        {"DOI": "2", "Title": "Estudo 2", "Status": "Incluído (Fase 1)", "Human_Override": "", "Human_Justification": ""}
    ]
    
    # Mockando a leitura do CSV e os.path.exists
    with patch("scripts.review_pipeline.core.hitl_recalibrator.os.path.exists", return_value=True), \
         patch("scripts.review_pipeline.core.hitl_recalibrator.csv.DictReader", return_value=mock_csv_data), \
         patch("builtins.open", MagicMock()):
        overrides = mock_recalibrator._get_human_overrides("dummy_log.csv")
    
    assert len(overrides) == 1
    assert overrides[0]["DOI"] == "1"
    assert "A IA errou" in overrides[0]["Human_Justification"]

def test_recalibrate_yaml_success(mock_recalibrator):
    mock_llm_response = {
        "decision_rule": "Nova regra",
        "criteria": {"inclusion": ["Inc 1"], "exclusion": ["Exc 1"]}
    }
    
    mock_recalibrator.router.generate.return_value = (mock_llm_response, "remote", "llama3", {})
    mock_recalibrator._get_human_overrides = MagicMock(return_value=[{"Title": "T", "Human_Override": "INCLUIR", "Human_Justification": "J"}])
    
    with patch.object(mock_recalibrator, "_save_new_yaml") as mock_save:
        sucesso = mock_recalibrator.run_recalibration("dummy_log.csv")
        
        assert sucesso is True
        mock_save.assert_called_once()
        args, kwargs = mock_save.call_args
        assert args[0]["decision_rule"] == "Nova regra"

def test_recalibrate_aborts_if_no_overrides(mock_recalibrator):
    mock_recalibrator._get_human_overrides = MagicMock(return_value=[])
    
    with patch.object(mock_recalibrator, "_save_new_yaml") as mock_save:
        sucesso = mock_recalibrator.run_recalibration("dummy_log.csv")
        
        assert sucesso is False
        mock_save.assert_not_called()
