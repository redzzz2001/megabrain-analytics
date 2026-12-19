#!/usr/bin/env python3
"""Utilitários compartilhados do pipeline multi-agente (env, Gemini API, logs, histórico)."""

from __future__ import annotations

import datetime
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
LOGS_DIR = ROOT_DIR / "logs"
PROJECTS_DIR = ROOT_DIR / "projects"
OUTPUT_DIR = ROOT_DIR / "output"


def load_env() -> None:
    """Carrega .env e fallback gemini_key.txt sem sobrescrever variáveis já definidas."""
    env_path = ROOT_DIR / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v

    if not os.environ.get("GEMINI_API_KEY"):
        key_txt = ROOT_DIR / "gemini_key.txt"
        if key_txt.exists():
            val = key_txt.read_text(encoding="utf-8").strip()
            if val:
                os.environ["GEMINI_API_KEY"] = val


def redact_secrets(text: str) -> str:
    """Remove qualquer chave de API ou token OAuth antes de imprimir logs."""
    if not text:
        return text
    cleaned = str(text)
    for env_key in ("GEMINI_API_KEY", "ELEVENLABS_API_KEY", "IG_ACCESS_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val and len(val) > 6:
            cleaned = cleaned.replace(val, f"***{env_key}***")
    # Mascara padrões comuns de chaves na URL (?key=...) ou tokens Bearer/sk_
    cleaned = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***REDACTED***", cleaned)
    cleaned = re.sub(r"(sk_[a-zA-Z0-9]{10,}|AIza[0-9A-Za-z_-]{20,}|AQ\.[0-9A-Za-z._-]{20,})", "***REDACTED***", cleaned)
    return cleaned


def log_line(agent: str, message: str, level: str = "INFO") -> None:
    """Escreve log estruturado (com segredos mascarados) no console e em logs/daily_YYYY-MM-DD.log."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now()
    ts = now.strftime("%H:%M:%S")
    safe_msg = redact_secrets(message)
    line = f"[{ts}] [{level}] [{agent}] {safe_msg}"
    print(line, flush=True)
    log_file = LOGS_DIR / f"daily_{now.strftime('%Y-%m-%d')}.log"
    with log_file.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def slugify(text: str, max_len: int = 40) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", norm.lower()).strip("_")
    return (slug[:max_len].strip("_")) or f"ep_{int(time.time())}"


def load_schema() -> dict[str, Any]:
    return json.loads((DATA_DIR / "engine_schema.json").read_text(encoding="utf-8"))


def load_history() -> dict[str, Any]:
    hist_path = DATA_DIR / "episodes_history.json"
    if not hist_path.exists():
        return {"episodes": []}
    try:
        return json.loads(hist_path.read_text(encoding="utf-8"))
    except Exception:
        return {"episodes": []}


def save_history(history: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    hist_path = DATA_DIR / "episodes_history.json"
    hist_path.write_text(json.dumps(history, indent=2, ensure_ascii=False), encoding="utf-8")


DEFAULT_GEMINI_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-flash-latest",
]


def call_gemini_json(
    prompt: str,
    system_instruction: str | None = None,
    model: str | None = None,
    temperature: float = 0.8,
    retries: int = 2,
) -> Any:
    """Chama a API Gemini (AI Studio v1beta) com fallback automático de modelos e saída JSON."""
    load_env()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY não encontrada no .env nem em gemini_key.txt")

    models_to_try = [model] if model else DEFAULT_GEMINI_MODELS
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
        },
    }
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    last_err: Exception | None = None
    for mdl in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent?key={api_key}"
        for attempt in range(1, retries + 1):
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = json.loads(resp.read().decode("utf-8"))

                candidates = body.get("candidates") or []
                if not candidates:
                    raise RuntimeError(f"Gemini não retornou candidatos: {body}")
                parts = candidates[0].get("content", {}).get("parts", [])
                raw_text = "".join(p.get("text", "") for p in parts).strip()
                if raw_text.startswith("```"):
                    raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
                    raw_text = re.sub(r"\s*```$", "", raw_text)
                return json.loads(raw_text)
            except urllib.error.HTTPError as e:
                err_body = redact_secrets(e.read().decode("utf-8", errors="replace"))
                last_err = RuntimeError(f"Gemini ({mdl}) HTTP {e.code}: {err_body[:300]}")
                log_line("GEMINI", f"{mdl} tentativa {attempt}/{retries} falhou: HTTP {e.code}", "WARN")
                if e.code in (404, 400):
                    break  # Pula direto para o próximo modelo
                time.sleep(min(20, (2 ** attempt) + 1))
            except Exception as e:
                last_err = RuntimeError(redact_secrets(str(e)))
                log_line("GEMINI", f"{mdl} tentativa {attempt}/{retries} falhou: {redact_secrets(str(e))}", "WARN")
                time.sleep(min(20, (2 ** attempt) + 1))

    raise RuntimeError(f"Falha ao chamar Gemini em todos os modelos: {last_err}")
