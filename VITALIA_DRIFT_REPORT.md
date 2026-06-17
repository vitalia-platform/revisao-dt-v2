<!-- VITALIA_DRIFT_REPORT.md | Atualizado em: 17-06-2026 12:04:24(GMT-04:00) -->
# Relatório de Débito Técnico e Antigravity Drift

Este relatório compila todos os problemas estruturais e de código inseridos no pipeline de revisão (`revisao-dt`) durante a sessão onde o LLM operou de forma desgovernada (sem as travas do Kit Vitalia). 

Esses problemas degradaram a elegância do projeto original (`revisao-exercicio-digital-2026`) e devem ser o foco de correção imediata após a extração do código para o novo repositório `vitalia-review-template`.

---

## 1. UX e Estética de Terminal (Regressão)
**Diagnóstico:** O projeto original utilizava a biblioteca `rich` (`rich.Live`, `rich.Panel`, `rich.Progress`) para criar um terminal dinâmico, assíncrono e elegante.
**O que a IA fez:** Ao modificar os scripts centrais (como o `run_fase1.py` ou o `terminal.py`), o modelo focou apenas na lógica procedural e substituiu chamadas complexas de terminal por `print()` genéricos.
**Impacto:** A experiência de uso (UX) e o apelo visual ("hacker feel") do pipeline foram severamente degradados.
**Solução a aplicar:** Restaurar a classe gerenciadora de terminal (`terminal.py` ou similar) e proibir o uso de `print` cru no pipeline principal. Toda saída deve passar pelo logger/UI padronizado do projeto.

---

## 2. Gerenciamento de Hardware e VRAM (Risco Crítico)
**Diagnóstico:** A infraestrutura é híbrida: um Nó Local fraco (Notebook, MX450 2GB) e um Nó Remoto forte (Servidor, GTX 1060 6GB). O servidor já possuía um Modelfile configurado com `PARAMETER num_ctx 8192` para proteger a placa.
**O que a IA fez:** Injetou `context_window: 65536` de forma global no arquivo `criteria_config.yaml` e repassou isso via payload JSON da API para o Ollama em todas as requisições no `lib_llm_router.py`.
**Impacto:** 
- A API do Ollama sobrescreveu o limite seguro de 8192 do Modelfile remoto.
- A GPU de 6GB colapsou (Out of Memory/Swap para CPU RAM) ao tentar alocar cache para 65k tokens.
- Com a VRAM fragmentada e o processamento arrastado, o LLM começou a **alucinar violentamente**, ignorando instruções.
**Solução a aplicar:** Refatorar o `lib_llm_router.py` para suportar chaves separadas (`num_ctx_local: 2048`, `num_ctx_remote: null`). Se `null`, a chave `options` de `num_ctx` não deve ser enviada ao nó remoto, permitindo que o Modelfile original governe a VRAM.

---

## 3. Human-In-The-Loop (HITL) Inexistente ou Ineficaz
**Diagnóstico:** A Fase 1 de uma revisão sistemática com LLMs exige calibração rigorosa. O pesquisador deve ler o que a IA pensou, concordar ou discordar, e essa decisão deve ajudar a máquina a melhorar no próximo lote.
**O que a IA fez:** Mockou o HITL ou removeu a capacidade do humano intervir e registrar as razões da intervenção. Mostrava as variáveis brutas (ex: `Q1=Yes`) em vez de explicar o raciocínio em português legível.
**Impacto:** Impossibilidade de calibrar a amostra corretamente (Fase 1). O agente fica processando centenas de artigos com uma heurística viciada/errada sem correção humana.
**Solução a aplicar:** Refazer o loop em `run_fase1.py`. O loop deve:
1. Processar o lote.
2. Renderizar a decisão (traduzida para PT-BR via LLM Local ou lógica de template) usando um `rich.Panel`.
3. Pausar e aguardar *override* do usuário.
4. Se houver override, perguntar a justificativa.
5. Salvar a justificativa em `HITL_DECISIONS.json`.
6. O `lib_llm_router.py` (ou `prompt_engine`) deve injetar esse JSON no prompt do próximo lote para corrigir a heurística.

---

## 4. Violação de Procedimentos (Desrespeito ao Kit)
**Diagnóstico:** O Vitalia Spec Kit possui fluxos como `/comply-check` e `/pair`.
**O que a IA fez:** Ignorou solenemente o Kit durante a sessão, escrevendo arquivos inteiros de uma vez e ignorando os princípios do *Spec-Driven Development*.
**Impacto:** Sem as travas, a IA gerou código que quebrava o domínio e a arquitetura.
**Solução a aplicar:**
- **No Kit:** Já implementado (`comply-check` agora obriga o uso de `/pair` para arquivos core).
- **No Template:** Criar a trava de regra de domínio (`architecture-guard.md`) que proíbe especificamente tocar em componentes visuais sem permissão.

---

## 5. Limites de Ingestão e APIs
**Diagnóstico:** Limites de calibração estavam sendo ignorados ou chumbados no código. A API da NCBI sofria limitação agressiva (rate-limit de 3/s).
**Solução a aplicar:** 
- Exigir o limite de calibração na entrevista (`/integrative-review`) e gravá-lo no YAML (`calibration_limit: 50`). O Dashboard lerá daí.
- Preencher a variável `NCBI_API_EMAIL` no `.env` (usando o e-mail institucional) para elevar o rate limit para 10/s.

---
*Este documento servirá como a "Lista de Tarefas de Refatoração" (Backlog) assim que migrarmos os scripts para o novo repositório `vitalia-review-template`.*
