<!-- README.md | Atualizado em: 17-06-2026 21:35:11(GMT-04:00) -->
# Vitalia Review Template

**Framework de Revisão Sistemática Orquestrado por Agentes LLM (Zero-Touch & HITL)**

Este repositório é o boilerplate oficial da **Vitalia** para conduzir Revisões Sistemáticas da Literatura, Revisões Integrativas e Scoping Reviews utilizando Inteligência Artificial (LLMs).

Ele integra metodologias rigorosas (PRISMA) com um pipeline assíncrono projetado para processar milhares de artigos científicos de forma tolerante a falhas, combinando inferência local via Ollama (Zero Cost) e processamento em nuvem como Fallback (alta disponibilidade).

---

## 🚀 Como a Estrutura Funciona

O framework é desenhado em **Fases Assíncronas e Idempotentes**. Se a máquina desligar, a internet cair ou a VRAM esgotar, você pode reiniciar o script e ele continuará exatamente do artigo que parou.

### 1. Fase 0: Ingestão de API (`run_ingestion_api.py`)
- **O que faz:** Conecta nas APIs do PubMed/NCBI e OpenAlex simultaneamente.
- **Como atua:** Baixa os metadados brutos baseados na sua `query_string`, unifica os resultados, remove as duplicatas (por DOI/Title) e gera o banco de dados mestre (`PRISMA_LOG_MASTER.csv`).

### 2. Fase 1: Triagem Automática (`run_fase1.py`)
- **O que faz:** Lê os artigos do Master Log e decide se eles entram ou saem da revisão com base na **Regra de Decisão** estabelecida no seu YAML.
- **Como atua:** Utiliza um modelo LLM (como `llama3`) para ler título/abstract e gerar uma árvore de pensamento (CoT). Em seguida, ele marca o status (`Incluído`, `Excluído`).

### 3. O Loop de Recalibração (HITL - Human in the Loop)
- Antes de rodar os 10.000 artigos na Fase 1, rodamos um lote pequeno (ex: 50).
- Você acessa o **Dashboard Live** (`serve_dashboard.py`) e audita as decisões da máquina.
- Se o LLM excluiu algo que deveria entrar, você clica em "Reverter Decisão" e preenche uma justificativa.
- Ao clicar em **"Reprocessar Amostra"**, o sistema roda o **HITL Recalibrator**: ele envia seus erros para a IA, pede para ela corrigir a própria regra lógica (YAML) para não cometer mais aquele erro, e re-processa o lote até você ficar satisfeito com o índice de acerto.

### 4. VRAM Shielding e Roteador Multi-Agente (`lib_llm_router.py`)
- **Backoff Exponencial:** Se o Ollama sobrecarregar ou travar, o roteador espera 5s, depois 15s, 30s. Não quebra a fila.
- **Cloud Fallback:** Se a inferência local falhar repetidamente, ele repassa aquele artigo específico para o provedor em Nuvem (Gemini, Claude, OpenAI), garantindo que o batch nunca trave de madrugada.
- **Null Logic Context:** Você pode definir limites de contexto exatos (`num_ctx_local`, `num_ctx_remote`) no arquivo de configuração, protegendo a VRAM da sua GPU.

---

## 🛠 Pré-Requisitos

1. **Python 3.12+**
2. **Ollama** rodando localmente (opcionalmente com o modelo base, ex: `llama3.1:8b`).
3. Chaves de API para os Fallbacks (Gemini, OpenAI, Anthropic), **se for utilizar**.

## ⚙️ Como Começar (Passo a Passo)

1. Clone o repositório do template oficial:
   ```bash
   git clone https://github.com/vitalia-platform/revisao-dt-v2.git
   cd revisao-dt-v2
   ```

2. Crie seu arquivo `.env` copiando o exemplo e coloque suas chaves (se aplicável):
   ```bash
   cp .env.example .env
   ```

2. Crie e ative um ambiente virtual:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Configure a sua Revisão:**
   - Edite o arquivo `criteria_config.yaml`. Nele você definirá:
     - As palavras chaves de busca (`query_string`).
     - Os critérios de inclusão e exclusão textuais (`decision_rule`).
     - O tamanho da sua amostra inicial (`calibration_limit`).

4. Rode a Ingestão para baixar os dados brutos:
   ```bash
   python scripts/review_pipeline/run_ingestion_api.py
   ```

5. Inicie o Dashboard e faça a Triagem e a Recalibração:
   - Abra um terminal e levante a interface web:
     ```bash
     python scripts/serve_dashboard.py
     ```
   - Abra outro terminal e comece o processamento da amostra pelo Agente:
     ```bash
     python scripts/review_pipeline/run_fase1.py
     ```

6. Abra seu navegador em `http://localhost:8000`. Monitore as decisões. Use o Painel HITL para corrigir os vieses da IA, e aproveite o loop autônomo!
