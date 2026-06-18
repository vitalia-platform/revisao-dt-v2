# scripts/review_pipeline/core/docling_parser.py | Atualizado em: 17-06-2026 21:35:11(GMT-04:00)
import os
import json
try:
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.pipeline.standard_pdf_pipeline import StandardPdfPipelineOptions
    from docling.datamodel.base_models import InputFormat
except ImportError:
    pass # Will be installed via requirements

class DoclingParser:
    def __init__(self, force_cpu=True, threads=4):
        self.force_cpu = force_cpu
        self.threads = threads
        self._converter = None

    def _get_converter(self):
        if self._converter is None:
            pipeline_options = StandardPdfPipelineOptions()
            
            # Força o uso da CPU para não estourar a MX450
            if self.force_cpu:
                try:
                    pipeline_options.accelerator_options.device = "cpu"
                except Exception:
                    pass # Depende da versão do docling
            
            self._converter = DocumentConverter(
                allowed_formats=[InputFormat.PDF],
                format_options={
                    InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
                }
            )
        return self._converter

    def process_pdf(self, pdf_path, output_md_path, output_json_path=None):
        """Converte um PDF usando Docling e salva em Markdown. Retorna o conteúdo Markdown."""
        # Cache Check
        if os.path.exists(output_md_path):
            with open(output_md_path, "r", encoding="utf-8") as f:
                return f.read()

        converter = self._get_converter()
        result = converter.convert(pdf_path)
        
        md_text = result.document.export_to_markdown()
        
        # Save Markdown
        os.makedirs(os.path.dirname(output_md_path), exist_ok=True)
        with open(output_md_path, "w", encoding="utf-8") as f:
            f.write(md_text)
            
        # Optional: Save JSON for rich metadata (like exact bounding boxes and page numbers per element)
        if output_json_path:
            os.makedirs(os.path.dirname(output_json_path), exist_ok=True)
            doc_dict = result.document.export_to_dict()
            with open(output_json_path, "w", encoding="utf-8") as f:
                json.dump(doc_dict, f, ensure_ascii=False, indent=2)
                
        return md_text
