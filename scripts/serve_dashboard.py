# scripts/serve_dashboard.py | Atualizado em: 15-06-2026 18:48:00(GMT-04:00)
import os
import sys
import json
import yaml
import asyncio
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from sse_starlette.sse import EventSourceResponse
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(__file__))
root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

review_pipeline_dir = os.path.join(os.path.dirname(__file__), "review_pipeline")
if review_pipeline_dir not in sys.path:
    sys.path.insert(0, review_pipeline_dir)

from core.pgvector_client import PgvectorClient
from core.config_manager import load_config, get_data_storage_path

app = FastAPI(title="Pipeline Dashboard SSE")

config_path = os.path.join(root_dir, "criteria_config.yaml")
config = load_config(config_path)

DATA_STORAGE = get_data_storage_path(config_path)
STATE_FILE = os.path.join(DATA_STORAGE, "ACTIVE_STATE.json")
LOG_FILE = os.path.join(DATA_STORAGE, "pipeline.log")

try:
    pg_client = PgvectorClient(config)
except Exception as e:
    pg_client = None
    print(f"Erro ao conectar no Postgres: {e}")

@app.get("/", response_class=HTMLResponse)
async def index():
    template_path = os.path.join(os.path.dirname(__file__), "templates", "pipeline_dashboard.html")
    if os.path.exists(template_path):
        with open(template_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse(content="<h1>Template não encontrado</h1>", status_code=404)

async def event_generator():
    """Gerador assíncrono para os eventos SSE do Dashboard."""
    last_mtime = 0
    last_csv_mtime = 0
    last_log_size = 0
    
    if os.path.exists(LOG_FILE):
        last_log_size = os.path.getsize(LOG_FILE)
        
    while True:
        payload = {}
        
        # 1. Checa estado (ACTIVE_STATE.json)
        if os.path.exists(STATE_FILE):
            mtime = os.path.getmtime(STATE_FILE)
            if mtime > last_mtime:
                last_mtime = mtime
                try:
                    with open(STATE_FILE, "r", encoding="utf-8") as f:
                        state_data = json.load(f)
                        payload["state"] = state_data
                except Exception:
                    pass
                    
        # 2. Checa PRISMA_LOG_MASTER para o feed ao vivo (substituindo log de terminal)
        csv_file = os.path.join(DATA_STORAGE, "PRISMA_LOG_MASTER.csv")
        if os.path.exists(csv_file):
            try:
                csv_mtime = os.path.getmtime(csv_file)
                if csv_mtime > last_csv_mtime:
                    last_csv_mtime = csv_mtime
                    # Lê a última linha do CSV usando tail primitivo no python para evitar leitura inteira
                    with open(csv_file, "r", encoding="utf-8") as f:
                        lines = f.readlines()
                        if len(lines) > 1:
                            last_row = lines[-1].strip().split(',')
                            if len(last_row) >= 4:
                                title = last_row[1]
                                status = last_row[3]
                                payload["log_msg"] = f"[{payload.get('state', {}).get('phase_dir', 'pipeline')}] Decisão: {status} -> {title}"
            except Exception:
                pass
        
        # 3. Pgvector Stats e Coleções (faz a cada ciclo se houve alteração de estado)
        if pg_client:
            try:
                payload["pg_stats"] = pg_client.get_pgvector_stats()
                payload["collections"] = pg_client.get_collection_counts()
            except Exception:
                pass
                
        # 4. Dados do HITL (Mockado ou do CSV PRISMA_LOG_MASTER)
        if payload.get("state", {}).get("phase_dir") == "fase1_5_auditoria":
            # Ler PRISMA_LOG_MASTER onde Status == "Aguardando Revisão Manual"
            # mock para UI demonstration
            hitl_items = [
                {"doi": "10.mock/test", "title": "Mock Article for HITL", "relevance_score": "0.55", "llm_decision": "EXCLUIR", "cot_tags": "[C2: NO] [C3: YES]"}
            ]
            payload["hitl_pending"] = hitl_items

        if payload:
            yield {"data": json.dumps(payload)}
            
        await asyncio.sleep(2)

@app.get("/events")
async def events(request: Request):
    """Endpoint SSE."""
    return EventSourceResponse(event_generator())

@app.post("/api/hitl/submit")
async def submit_hitl(request: Request):
    """Recebe decisões do HITL e grava no CSV."""
    data = await request.json()
    doi = data.get("doi")
    decision = data.get("decision")
    justification = data.get("justification")
    
    csv_file = os.path.join(DATA_STORAGE, "PRISMA_LOG_MASTER.csv")
    if not os.path.exists(csv_file) or not doi:
        return {"status": "error", "message": "Arquivo ou DOI inválido."}
        
    import csv
    rows = []
    updated = False
    with open(csv_file, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames)
        if "Human_Override" not in fieldnames:
            fieldnames.append("Human_Override")
        if "Human_Justification" not in fieldnames:
            fieldnames.append("Human_Justification")
            
        for row in reader:
            if row.get("DOI") == doi:
                row["Human_Override"] = decision
                row["Human_Justification"] = justification
                updated = True
            rows.append(row)
            
    if updated:
        with open(csv_file, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            
    return {"status": "ok" if updated else "error"}

@app.post("/api/hitl/recalibrate")
async def recalibrate_hitl():
    """Chama o Recalibrador e dispara a amostra."""
    try:
        from core.hitl_recalibrator import HITLRecalibrator
        recalibrator = HITLRecalibrator(config_path=config_path)
        csv_file = os.path.join(DATA_STORAGE, "PRISMA_LOG_MASTER.csv")
        
        success = recalibrator.run_recalibration(csv_file)
        if success:
            # Disparar reprocessamento (Fase 1) assincronamente
            import subprocess
            subprocess.Popen([sys.executable, "scripts/review_pipeline/run_fase1.py"], cwd=root_dir)
            return {"status": "ok", "message": "Regras recalibradas e reprocessamento iniciado!"}
        else:
            return {"status": "error", "message": "Nenhuma divergência encontrada ou erro no LLM."}
    except Exception as e:
        return {"status": "error", "message": str(e)}

@app.get("/api/config")
async def get_config():
    """Retorna o YAML de configuração."""
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            return JSONResponse({"yaml_content": f.read()})
    return JSONResponse({"yaml_content": ""})

@app.get("/api/phases/info")
async def get_phases_info():
    """Lê a fonte da verdade (revisao_pipeline.spec.md) e retorna as descrições das fases."""
    import re
    spec_path = os.path.join(root_dir, "revisao_pipeline.spec.md")
    phases = {}
    if os.path.exists(spec_path):
        with open(spec_path, "r", encoding="utf-8") as f:
            content = f.read()
            tags = ["FASE0", "FASE05", "FASE1", "FASE_AUDITORIA", "FASE2", "FASE3"]
            for tag in tags:
                match = re.search(f"<!-- BEGIN {tag} -->(.*?)<!-- END {tag} -->", content, re.DOTALL)
                if match:
                    text = match.group(1).strip()
                    # A primeira linha costuma ser negrito `**O Ponto...**` e depois os parágrafos.
                    # Retornamos o markdown bruto para o dashboard formatar ou exibir em texto puro.
                    phases[tag] = text
    return JSONResponse({"phases": phases})

@app.post("/api/config/save")
async def save_config(request: Request):
    """Valida e salva o criteria_config.yaml."""
    try:
        data = await request.json()
        yaml_content = data.get("yaml_content", "")
        
        # Verificação on the fly
        parsed_yaml = yaml.safe_load(yaml_content)
        if not isinstance(parsed_yaml, dict):
            raise ValueError("O YAML deve representar um objeto dicionário na raiz.")
        if "infrastructure" not in parsed_yaml:
            raise ValueError("O campo 'infrastructure' é obrigatório.")
            
        # Salva apenas se validou
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(yaml_content)
            
        return {"status": "ok", "message": "Configuração salva com sucesso."}
    except yaml.YAMLError as e:
        return JSONResponse(status_code=400, content={"status": "error", "message": f"Erro de sintaxe YAML: {e}"})
    except Exception as e:
        return JSONResponse(status_code=400, content={"status": "error", "message": f"Erro de validação: {e}"})

@app.post("/api/models/scan")
async def scan_models(request: Request):
    """Realiza um Service Discovery completo do ambiente."""
    import time
    import requests
    
    logs = []
    def log(msg):
        from datetime import datetime
        ts = datetime.now().strftime('%H:%M:%S')
        stamp_msg = f"[{ts}] {msg}" if not msg.startswith("\n") else f"\n[{ts}] {msg[1:]}"
        logs.append(stamp_msg)
        print(stamp_msg, flush=True)
        
    valid_local_models = []
    valid_cloud_providers = []
    
    log("[SCAN] Iniciando descoberta de infraestrutura no .env...")
    
    # 1. Ollama Scan
    no1_url = os.environ.get("NO1_LOCAL_OLLAMA_URL", "http://localhost:11434")
    no2_ip = os.environ.get("NO2_SERVER_IP", "192.168.0.254")
    no2_port = os.environ.get("NO2_OLLAMA_PORT", "11434")
    no2_url = f"http://{no2_ip}:{no2_port}"
    
    ollama_servers = [no1_url, no2_url]
    
    for base_url in ollama_servers:
        log(f"\n[SCAN] Ping Ollama em {base_url}...")
        try:
            res_tags = requests.get(f"{base_url}/api/tags", timeout=5)
            if res_tags.status_code == 200:
                models = res_tags.json().get("models", [])
                log(f"   ✓ Servidor Online. Encontrados {len(models)} modelos.")
                
                for m in models:
                    model_name = m.get('name')
                    log(f"\n   ➜ Testando modelo: {model_name}")
                    
                    try:
                        # T1: Carregamento
                        payload = {"model": model_name, "prompt": "Respond with only 'ok'.", "stream": False}
                        t0 = time.time()
                        res_t1 = requests.post(f"{base_url}/api/generate", json=payload, timeout=300)
                        t1 = time.time()
                        
                        if res_t1.status_code == 200:
                            # T2: Inferência
                            t2_0 = time.time()
                            requests.post(f"{base_url}/api/generate", json=payload, timeout=60)
                            t2_1 = time.time()
                            
                            # T3: Inferência
                            t3_0 = time.time()
                            requests.post(f"{base_url}/api/generate", json=payload, timeout=60)
                            t3_1 = time.time()
                            
                            latency_avg = ((t2_1 - t2_0) + (t3_1 - t3_0)) / 2.0
                            load_time = max(0.0, (t1 - t0) - latency_avg)
                            
                            log(f"      ✓ Sucesso! Tempo de carga: {load_time:.2f}s | Latência Média: {latency_avg:.2f}s")
                            valid_local_models.append({"name": model_name, "server": base_url, "load_time": f"{load_time:.2f}", "latency": f"{latency_avg:.2f}"})
                        else:
                            log(f"      ✗ Falha HTTP {res_t1.status_code}")
                            
                        # Unload model
                        log(f"      Descarregando modelo da VRAM (keep_alive: 0)...")
                        requests.post(f"{base_url}/api/generate", json={"model": model_name, "keep_alive": 0}, timeout=10)
                        
                    except Exception as em:
                        log(f"      ✗ Erro ao testar modelo {model_name}: {em}")
            else:
                log(f"   ✗ Servidor retornou HTTP {res_tags.status_code}")
        except Exception as e:
            log(f"   ✗ Servidor Indisponível.")
            
    # 2. Cloud Scan
    log("\n[SCAN] Testando chaves de Nuvem...")
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if gemini_key:
        log("   ➜ GEMINI_API_KEY detectada. Validando conexão...")
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={gemini_key}"
            payload = {"contents": [{"parts": [{"text": "Respond OK"}]}]}
            t0 = time.time()
            res = requests.post(url, json=payload, timeout=10)
            t1 = time.time()
            if res.status_code == 200:
                log(f"      ✓ Chave Gemini válida. Latência: {t1-t0:.2f}s")
                valid_cloud_providers.append("gemini")
            else:
                log(f"      ✗ Falha na API Gemini: {res.status_code}")
        except Exception as e:
            log(f"      ✗ Erro ao testar Gemini: {e}")
    else:
        log("   ✗ GEMINI_API_KEY ausente.")

    openai_key = os.environ.get("OPENAI_API_KEY", "")
    if openai_key:
        log("   ➜ OPENAI_API_KEY detectada.")
        valid_cloud_providers.append("openai")
        
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if anthropic_key:
        log("   ➜ ANTHROPIC_API_KEY detectada.")
        valid_cloud_providers.append("anthropic")
        
    log("\n[SCAN] Escaneamento finalizado.")
    
    return JSONResponse({
        "status": "ok",
        "logs": "\n".join(logs),
        "valid_local_models": valid_local_models,
        "valid_cloud_providers": valid_cloud_providers
    })

if __name__ == "__main__":
    import uvicorn
    import webbrowser
    import threading
    import time
    from uvicorn.config import LOGGING_CONFIG
    import copy
    
    def open_browser():
        time.sleep(2)
        try:
            webbrowser.open("http://localhost:8000/")
        except Exception:
            pass
            
    # Configurar logs do Uvicorn para mostrar timestamps
    log_config = copy.deepcopy(LOGGING_CONFIG)
    log_config["formatters"]["default"]["fmt"] = "[%(asctime)s] %(levelprefix)s %(message)s"
    log_config["formatters"]["default"]["datefmt"] = "%H:%M:%S"
    log_config["formatters"]["access"]["fmt"] = "[%(asctime)s] %(levelprefix)s %(client_addr)s - \"%(request_line)s\" %(status_code)s"
    log_config["formatters"]["access"]["datefmt"] = "%H:%M:%S"

    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run("serve_dashboard:app", host="0.0.0.0", port=8000, reload=True, log_config=log_config)
