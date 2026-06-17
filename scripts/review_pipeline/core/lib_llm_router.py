# scripts/review_pipeline/core/lib_llm_router.py | Atualizado em: 17-06-2026 12:47:09(GMT-04:00)
import os
import json
import time
import requests

class LLMRouter:
    def __init__(self, config_path="criteria_config.yaml"):
        self.config_path = config_path
        self._load_config()

    def _load_config(self):
        # Implementação minimalista de leitura YAML para evitar dependência extra
        import yaml
        import re
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                content = f.read()
                # Resolve ${VAR} using regex
                content = re.sub(r'\$\{([^}]+)\}', lambda m: os.environ.get(m.group(1), ''), content)
                self.config = yaml.safe_load(content)
        except Exception as e:
            print(f"[LLMRouter] Erro ao ler config: {e}")
            self.config = {}

        self.router_cfg = self.config.get("infrastructure", {}).get("llm_router", {})
        self.strategy = self.router_cfg.get("strategy", "local_first")
        self.local_cfg = self.router_cfg
        self.cloud_cfg = self.router_cfg

    def check_ollama_alive(self, base_url):
        ping_timeout = self.router_cfg.get("ping_timeout", 5.0)
        try:
            response = requests.get(base_url, timeout=ping_timeout)
            return response.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def query_ollama(self, prompt, model, base_url, json_format=True, options=None):
        url = f"{base_url.rstrip('/')}/api/generate"
        max_retries = self.router_cfg.get("max_retries", 3)
        timeout_seconds = self.router_cfg.get("timeout_seconds", 300)
        
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False
        }
        if options:
            payload["options"] = options
        if json_format:
            payload["format"] = "json"

        for attempt in range(1, max_retries + 1):
            try:
                resp = requests.post(url, json=payload, timeout=timeout_seconds)
                if resp.status_code == 200:
                    data = resp.json()
                    response_text = data.get("response", "{}")
                    
                    tokens_dict = {
                        "prompt_tokens": data.get("prompt_eval_count", 0),
                        "completion_tokens": data.get("eval_count", 0),
                        "total_tokens": data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
                    }
                    
                    if json_format:
                        try:
                            import re
                            cleaned_text = re.sub(r"^```(?:json)?|```$", "", response_text.strip(), flags=re.MULTILINE).strip()
                            return json.loads(cleaned_text), "local", model, tokens_dict
                        except json.JSONDecodeError:
                            return {"error": "Invalid JSON from Ollama", "raw": response_text}, "local", model, tokens_dict
                    return response_text, "local", model, tokens_dict
                else:
                    print(f"    [LLMRouter] Local HTTP {resp.status_code} (Tentativa {attempt}/{max_retries})")
            except Exception as e:
                print(f"    [LLMRouter] Falha Local: {e} (Tentativa {attempt}/{max_retries})")
                
            wait_times = [5, 15, 30, 60]
            wait_t = wait_times[attempt - 1] if attempt <= len(wait_times) else 60
            time.sleep(wait_t)

        return None, "local", model, {}

    def query_cloud(self, prompt, model, api_key, provider, json_format=True):
        print(f"    [LLMRouter] Cloud route acionado ({provider} / {model}).")
        
        if not api_key:
            return {"error": "API Key ausente. Verifique o arquivo .env"}, "cloud", model, {}

        try:
            if provider == "gemini":
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                payload = {"contents": [{"parts": [{"text": prompt}]}]}
                if json_format:
                    payload["generationConfig"] = {"responseMimeType": "application/json"}
                
                resp = requests.post(url, json=payload, timeout=60)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if not candidates:
                        return {"error": "Resposta vazia do Gemini"}, "cloud", model, {}
                    
                    text = candidates[0].get("content", {}).get("parts", [{}])[0].get("text", "{}")
                    
                    if json_format:
                        try:
                            import re
                            cleaned_text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
                            return json.loads(cleaned_text), "cloud", model, {}
                        except json.JSONDecodeError:
                            return {"error": "Invalid JSON from Gemini", "raw": text}, "cloud", model, {}
                    return text, "cloud", model, {}
                else:
                    return {"error": f"Gemini HTTP {resp.status_code}: {resp.text}"}, "cloud", model, {}

            elif provider == "openai":
                url = "https://api.openai.com/v1/chat/completions"
                headers = {"Authorization": f"Bearer {api_key}"}
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}]
                }
                if json_format:
                    payload["response_format"] = {"type": "json_object"}
                
                resp = requests.post(url, headers=headers, json=payload, timeout=60)
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if not choices:
                        return {"error": "Resposta vazia da OpenAI"}, "cloud", model, {}
                    
                    text = choices[0].get("message", {}).get("content", "{}")
                    
                    usage = data.get("usage", {})
                    tokens_dict = {
                        "prompt_tokens": usage.get("prompt_tokens", 0),
                        "completion_tokens": usage.get("completion_tokens", 0),
                        "total_tokens": usage.get("total_tokens", 0)
                    }
                    
                    if json_format:
                        try:
                            return json.loads(text), "cloud", model, tokens_dict
                        except json.JSONDecodeError:
                            return {"error": "Invalid JSON from OpenAI", "raw": text}, "cloud", model, tokens_dict
                    return text, "cloud", model, tokens_dict
                else:
                    return {"error": f"OpenAI HTTP {resp.status_code}: {resp.text}"}, "cloud", model, {}

            elif provider == "anthropic":
                url = "https://api.anthropic.com/v1/messages"
                headers = {
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json"
                }
                sys_prompt = "You must respond with valid JSON only." if json_format else ""
                payload = {
                    "model": model,
                    "max_tokens": 4000,
                    "messages": [{"role": "user", "content": prompt}]
                }
                if sys_prompt:
                    payload["system"] = sys_prompt
                    
                resp = requests.post(url, headers=headers, json=payload, timeout=60)
                if resp.status_code == 200:
                    data = resp.json()
                    content = data.get("content", [])
                    if not content:
                        return {"error": "Resposta vazia da Anthropic"}, "cloud", model, {}
                        
                    text = content[0].get("text", "{}")
                    if json_format:
                        try:
                            import re
                            cleaned_text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
                            return json.loads(cleaned_text), "cloud", model, {}
                        except json.JSONDecodeError:
                            return {"error": "Invalid JSON from Anthropic", "raw": text}, "cloud", model, {}
                    return text, "cloud", model, {}
                else:
                    return {"error": f"Anthropic HTTP {resp.status_code}: {resp.text}"}, "cloud", model, {}
                    
        except Exception as e:
            return {"error": f"Cloud request failed: {e}"}, "cloud", model, {}

        return {"error": f"Provider {provider} not fully implemented."}, "cloud", model, {}

    def generate(self, phase, prompt, json_format=True, options_override=None):
        """
        Roteia o prompt com base na configuração da fase e disponibilidade.
        Retorna: (resultado, backend_usado, modelo_usado)
        """
        backend = self.router_cfg.get("backend", "remote")
        strategy = self.router_cfg.get("strategy", "fallback")
        allow_cloud = self.router_cfg.get("allow_cloud_fallback", False)
        
        url_remote = os.path.expandvars(self.router_cfg.get("url_remote", ""))
        model_remote = self.router_cfg.get("model_remote", "")
        num_ctx_remote = self.router_cfg.get("num_ctx_remote")
        
        url_local = os.path.expandvars(self.router_cfg.get("url_local", "http://localhost:11434"))
        model_local = self.router_cfg.get("model_local", "")
        num_ctx_local = self.router_cfg.get("num_ctx_local")
        
        provider_cloud = self.router_cfg.get("provider_cloud", "gemini")
        model_cloud = self.router_cfg.get("model_cloud", "gemini-2.0")
        api_key_cloud = self.router_cfg.get("api_key_cloud", "")

        # Função helper para tentar um nó Ollama
        def try_ollama(url, model, name):
            if not url or not model:
                return None
            if self.check_ollama_alive(url):
                # VRAM Shielding: Monta options dinamicamente
                final_options = options_override
                if final_options is None:
                    ctx_val = num_ctx_local if name == "local" else num_ctx_remote
                    if ctx_val:
                        try:
                            final_options = {"num_ctx": int(ctx_val)}
                        except ValueError:
                            pass

                res, b_used, m_used, t_dict = self.query_ollama(prompt, model, url, json_format, options=final_options)
                if res is not None and isinstance(res, dict) and "error" not in res:
                    return res, b_used, m_used, t_dict
                if res is not None and not isinstance(res, dict):
                    return res, b_used, m_used, t_dict
            return None

        # Função helper para tentar Cloud
        def try_cloud():
            if not api_key_cloud:
                print("    [LLMRouter] ⚠️ Cloud solicitado mas chave ausente.")
                return None
            return self.query_cloud(prompt, model_cloud, api_key_cloud, provider_cloud, json_format)

        # 1. Tentar o Backend Principal
        if backend == "remote":
            res = try_ollama(url_remote, model_remote, "remote")
            if res: return res
        elif backend == "local":
            res = try_ollama(url_local, model_local, "local")
            if res: return res
        elif backend == "cloud":
            res = try_cloud()
            if res: return res

        # 2. Fallback (se a estratégia permitir)
        if strategy == "fallback":
            print(f"    [LLMRouter] ⚠️ Backend principal '{backend}' falhou. Iniciando Fallback...")
            
            # Ordem de fallback: remote -> local -> cloud
            if backend != "remote":
                res = try_ollama(url_remote, model_remote, "remote")
                if res: return res
                
            if backend != "local":
                res = try_ollama(url_local, model_local, "local")
                if res: return res
                
            if backend != "cloud":
                if not allow_cloud:
                    print("    [LLMRouter] ⛔ Fallback Cloud bloqueado por segurança financeira (allow_cloud_fallback=false).")
                    return None, "none", "none", {}
                res = try_cloud()
                if res: return res

        return None, "none", "none", {}
