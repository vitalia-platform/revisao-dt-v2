# tests/test_docling_parser.py | Atualizado em: 17-06-2026 21:35:11(GMT-04:00)
import os
import sys
import pytest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mock the docling imports before importing the module
import sys
from unittest.mock import MagicMock
sys.modules['docling'] = MagicMock()
sys.modules['docling.document_converter'] = MagicMock()
sys.modules['docling.pipeline'] = MagicMock()
sys.modules['docling.pipeline.standard_pdf_pipeline'] = MagicMock()
sys.modules['docling.datamodel'] = MagicMock()
sys.modules['docling.datamodel.base_models'] = MagicMock()

from scripts.review_pipeline.core.docling_parser import DoclingParser

@pytest.fixture
def parser():
    return DoclingParser(force_cpu=True, threads=2)

def test_cache_hit(parser, tmp_path):
    """Testa se o parser respeita o cache local de arquivos .md (para não re-processar o PDF)."""
    # Criar um arquivo markdown de mentira
    md_file = tmp_path / "artigo.md"
    md_file.write_text("Markdown Cacheado", encoding="utf-8")
    
    # Chama o parser passando o caminho do pdf fake e o destino do md
    resultado = parser.process_pdf("fake_path.pdf", str(md_file))
    
    # Deve retornar o conteúdo do arquivo cacheado
    assert resultado == "Markdown Cacheado"
    # O conversor interno não deve nem ter sido instanciado
    assert parser._converter is None

@patch('scripts.review_pipeline.core.docling_parser.DocumentConverter')
@patch('scripts.review_pipeline.core.docling_parser.StandardPdfPipelineOptions')
def test_process_pdf_no_cache(mock_pipeline_opts, mock_converter, parser, tmp_path):
    """Testa a extração do PDF quando o cache não existe."""
    md_file = tmp_path / "artigo_novo.md"
    json_file = tmp_path / "artigo_novo.json"
    
    # Mock do objeto Document do docling
    mock_doc = MagicMock()
    mock_doc.export_to_markdown.return_value = "# Titulo Extraido\nConteudo"
    mock_doc.export_to_dict.return_value = {"texts": [{"text": "Conteudo", "prov": {"page_no": 1}}]}
    
    # Mock do objeto de resultado (conversion result)
    mock_result = MagicMock()
    mock_result.document = mock_doc
    
    # O conversor deve retornar nosso mock result quando convert(path) for chamado
    mock_instance = mock_converter.return_value
    mock_instance.convert.return_value = mock_result
    
    # Define o mock do converter interno do parser
    parser._converter = mock_instance
    
    # Executa o processamento
    resultado = parser.process_pdf("artigo_pesado.pdf", str(md_file), str(json_file))
    
    # Verifica chamadas e resultados
    assert resultado == "# Titulo Extraido\nConteudo"
    mock_instance.convert.assert_called_once_with("artigo_pesado.pdf")
    
    # Verifica se os arquivos foram salvos corretamente
    assert md_file.exists()
    assert md_file.read_text(encoding="utf-8") == "# Titulo Extraido\nConteudo"
    
    assert json_file.exists()
    assert '"page_no": 1' in json_file.read_text(encoding="utf-8")
