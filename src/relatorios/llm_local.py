import json
import os
import sys
import urllib.request


def _base_url() -> str:
    return os.getenv("ARCTURUS_LLM_URL", "http://127.0.0.1:8080").rstrip("/")


def servidor_local_disponivel(timeout: float = 1.5) -> bool:
    try:
        req = urllib.request.Request(f"{_base_url()}/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return str(body.get("status", "")).lower() in ("ok", "healthy")
    except Exception:
        return False


def consultar_llm_local(
    prompt: str,
    system_prompt: str = (
        "Você é um analista hidrológico objetivo da Bacia do Rio Tubarão (SC). "
        "Responda em português de forma curta e factual."
    ),
    temperature: float = 0.15,
    max_tokens: int = 300,
    timeout: float = 60.0,
) -> str | None:
    payload = json.dumps({
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{_base_url()}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            ch = data["choices"][0]
            txt = (ch["message"].get("content") or "").strip()
            if not txt:
                print(f"[llm_local] resposta vazia (finish_reason={ch.get('finish_reason')})", file=sys.stderr)
            return txt or None
    except Exception as e:
        print(f"[llm_local] falha: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def sintetizar_situacao_bacia(dados_resumo: str) -> str | None:
    prompt = (
        "Resuma em no máximo 3 linhas curtas o cenário abaixo da Bacia do Rio Tubarão, "
        "sem inventar números:\n\n" + dados_resumo
    )
    return consultar_llm_local(prompt=prompt, temperature=0.1, max_tokens=220)


if __name__ == "__main__":
    ok = servidor_local_disponivel()
    print(f"servidor_local_disponivel={ok}")
    if ok:
        print(sintetizar_situacao_bacia("Cota ERAB 103 cm estável. Chuva 24h: 0,4 mm na bacia."))
