# scripts/review_pipeline/core/hitl_recalibrator.py | Atualizado em: 17-06-2026 13:05:06(GMT-04:00)
import os
import csv
import yaml
from .lib_llm_router import LLMRouter

class HITLRecalibrator:
    def __init__(self, config_path="criteria_config.yaml"):
        self.config_path = config_path
        self.router = LLMRouter(config_path)

    def _get_human_overrides(self, csv_path):
        """Lê o log mestre e filtra os artigos que possuem justificativa humana (Human_Override e Human_Justification)"""
        overrides = []
        if not os.path.exists(csv_path):
            return overrides
            
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                h_override = row.get("Human_Override", "").strip()
                h_justif = row.get("Human_Justification", "").strip()
                if h_override and h_justif:
                    overrides.append(row)
        return overrides

    def _save_new_yaml(self, new_data):
        """Salva a nova regra de decisão gerada pelo LLM no YAML preservando o resto da configuração."""
        with open(self.config_path, "r", encoding="utf-8") as f:
            full_config = yaml.safe_load(f) or {}
            
        if "screening_phase" not in full_config:
            full_config["screening_phase"] = {}
            
        full_config["screening_phase"]["decision_rule"] = new_data.get("decision_rule", "")
        if "criteria" in new_data:
            full_config["screening_phase"]["criteria"] = new_data["criteria"]
            
        with open(self.config_path, "w", encoding="utf-8") as f:
            yaml.dump(full_config, f, allow_unicode=True, sort_keys=False)

    def run_recalibration(self, csv_path):
        """Lê as divergências, cria um meta-prompt e usa o LLM para reescrever o YAML"""
        overrides = self._get_human_overrides(csv_path)
        if not overrides:
            print("[HITL] Nenhuma divergência humana (Human_Override) encontrada no log.")
            return False
            
        print(f"[HITL] {len(overrides)} artigos com justificativas humanas encontrados. Iniciando recalibração...")
        
        # Constrói o Meta-Prompt
        context_str = "DIVERGÊNCIAS ENTRE A IA E O PESQUISADOR:\n"
        for o in overrides:
            context_str += f"- Artigo: {o.get('Title')}\n"
            context_str += f"  Decisão da IA: {o.get('Status')}\n"
            context_str += f"  Decisão Correta (Humano): {o.get('Human_Override')}\n"
            context_str += f"  Justificativa Humana: {o.get('Human_Justification')}\n\n"
            
        prompt = f"""Você é um Metodologista Chefe auxiliando a calibrar as regras de triagem de uma Revisão.
Abaixo estão os artigos onde a heurística anterior da IA falhou, e o pesquisador humano corrigiu e justificou o motivo.

{context_str}
Tarefa: Analise essas falhas e reescreva a "decision_rule" e os critérios de "inclusion" / "exclusion" para que a IA não cometa esses erros novamente nos próximos lotes.

Retorne APENAS um JSON válido com o seguinte formato:
{{
  "decision_rule": "A nova regra lógica e detalhada considerando os ajustes humanos",
  "criteria": {{
    "inclusion": ["criterio 1", "criterio 2"],
    "exclusion": ["exclusao 1", "exclusao 2"]
  }}
}}"""
        
        # Usa o roteador resiliente que acabamos de refatorar na Fase 3
        res_json, backend, model, _ = self.router.generate("recalibration", prompt, json_format=True)
        
        if res_json and "error" not in res_json:
            self._save_new_yaml(res_json)
            print(f"[HITL] Recalibração concluída pelo nó {backend} ({model}). criteria_config.yaml atualizado com sucesso!")
            return True
        else:
            print("[HITL] Falha ao recalibrar via LLM.")
            return False
