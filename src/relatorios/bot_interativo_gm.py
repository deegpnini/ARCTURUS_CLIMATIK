#!/usr/bin/env python3
"""Bot interativo do Telegram conectado ao Gemma 4 local (127.0.0.1:8080) e aos dados reais do ARCTURUS."""

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from src.relatorios.llm_local import consultar_llm_local, servidor_local_disponivel

BASE = Path(__file__).resolve().parents[2]


def carregar_env() -> None:
    env_file = BASE / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def coletar_contexto_atual() -> dict:
    ctx = {
        "hora": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "cota_cm": None,
        "vz_cm_h": 0.0,
        "ts_leitura": None,
        "previsoes_cm": {},
        "chuva_max_24h": 0.0,
        "estacoes": [],
        "mare_m": None,
        "alertas_locais": [],
    }
    try:
        import psycopg2

        db_url = os.environ.get("DATABASE_URL", "postgresql:///arcturus")
        with psycopg2.connect(db_url) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT timestamp, cota_cm, COALESCE(vz_cm_h, 0) FROM leituras "
                "WHERE cota_cm IS NOT NULL ORDER BY timestamp DESC LIMIT 1"
            )
            row = cur.fetchone()
            if row:
                ctx["ts_leitura"] = row[0].strftime("%d/%m %H:%M") if hasattr(row[0], "strftime") else str(row[0])
                ctx["cota_cm"] = float(row[1])
                ctx["vz_cm_h"] = float(row[2])

            cur.execute(
                "SELECT DISTINCT ON (horizonte) horizonte, y_score FROM predicoes_shadow "
                "WHERE stale = false ORDER BY horizonte, timestamp DESC"
            )
            for h, y in cur.fetchall():
                if y is not None:
                    ctx["previsoes_cm"][str(h)] = round(float(y), 1)
    except Exception:
        pass

    dc_file = BASE / "data" / "chuva_defesacivil_realtime.json"
    if dc_file.exists():
        try:
            dc = json.loads(dc_file.read_text(encoding="utf-8"))
            est_list = dc.get("estacoes", [])
            if isinstance(est_list, dict):
                est_list = [{"nome": k, **v} for k, v in est_list.items()]
            for e in est_list:
                nome = e.get("nome") or e.get("municipio") or "Estação"
                ch24 = float(e.get("chuva_24h_mm") or e.get("chuva_24h") or 0.0)
                ctx["estacoes"].append((nome, ch24))
                if ch24 > ctx["chuva_max_24h"]:
                    ctx["chuva_max_24h"] = ch24
        except Exception:
            pass

    mare_file = BASE / "data" / "contorno_jusante_laguna.json"
    if mare_file.exists():
        try:
            m = json.loads(mare_file.read_text(encoding="utf-8"))
            if m.get("nivel_mare_m") is not None:
                ctx["mare_m"] = float(m["nivel_mare_m"])
        except Exception:
            pass

    ctx_file = BASE / "data" / "validacao_contextual_noticias.json"
    if ctx_file.exists():
        try:
            n_data = json.loads(ctx_file.read_text(encoding="utf-8"))
            ctx["alertas_locais"] = [
                n.get("titulo", "")
                for n in n_data.get("noticias", [])
                if n.get("relevancia") == "alta_local"
            ][:3]
        except Exception:
            pass

    return ctx


def formatar_resumo_rapido(ctx: dict) -> str:
    cota = ctx["cota_cm"]
    if cota is not None:
        cota_txt = f"{cota:.0f} cm ({cota / 100:.2f} m)"
        vz = ctx["vz_cm_h"]
        tend = "subindo" if vz > 1.0 else "baixando" if vz < -1.0 else "estável"
    else:
        cota_txt = "indisponível"
        tend = "sem leitura"

    linhas = [
        f"🌊 <b>ARCTURUS · Panorama Agora</b> ({ctx['hora']})",
        f"• <b>Rio Tubarão (ERAB):</b> {cota_txt} ({tend})",
        f"• <b>Maior chuva 24h na bacia:</b> {ctx['chuva_max_24h']:.1f} mm",
    ]
    if ctx["previsoes_cm"]:
        prev_txt = " | ".join(f"{h}: {v:+.0f} cm" for h, v in sorted(ctx["previsoes_cm"].items()))
        linhas.append(f"• <b>Tendência experimental:</b> {prev_txt}")
    if ctx["alertas_locais"]:
        linhas.append("⚠️ <b>Aviso regional:</b> " + "; ".join(ctx["alertas_locais"]))
    else:
        linhas.append("✅ Sem alertas oficiais ativos para a Bacia do Tubarão.")
    linhas.append("\n<i>Informativo. Emergência: Defesa Civil 199 · Bombeiros 193.</i>")
    return "\n".join(linhas)


def responder_mensagem(texto_usuario: str, ctx: dict | None = None) -> str:
    msg = (texto_usuario or "").strip()
    if not msg:
        return "Pode perguntar sobre o nível do Rio Tubarão, chuvas na bacia ou usar /agora, /estacoes e /status."

    ctx = ctx if ctx is not None else coletar_contexto_atual()
    cmd = msg.lower().split()[0]

    if cmd in ("/start", "/ajuda", "/help"):
        return (
            "👋 Olá! Sou o assistente do <b>ARCTURUS CLIMATIK</b>.\n"
            "Você pode me perguntar em linguagem normal como está o rio ou a chuva na bacia, "
            "ou usar:\n• /agora — nível atual e chuva\n• /estacoes — chuva por cidade\n• /status — saúde do sistema"
        )
    if cmd == "/agora":
        return formatar_resumo_rapido(ctx)
    if cmd == "/estacoes":
        if not ctx["estacoes"]:
            return "📡 Sem leitura recente das estações da Defesa Civil SC no momento."
        itens = "\n".join(f"• {nome}: <b>{ch:.1f} mm</b> (24h)" for nome, ch in ctx["estacoes"])
        return f"🌧️ <b>Chuva nas Estações da Bacia (24h)</b>\n{itens}"
    if cmd == "/status":
        llm_ok = servidor_local_disponivel(timeout=1.5)
        return (
            f"⚙️ <b>Status ARCTURUS</b>\n"
            f"• Última leitura cota: {ctx['ts_leitura'] or 'N/D'}\n"
            f"• Motor local Gemma 4 (8080): {'🟢 Online' if llm_ok else '🔴 Offline'}"
        )

    if not servidor_local_disponivel(timeout=1.5):
        return formatar_resumo_rapido(ctx)

    fatos = (
        f"Data/hora: {ctx['hora']}. "
        f"Nível do Rio Tubarão na ERAB: {ctx['cota_cm']} cm ({(ctx['cota_cm'] or 0)/100:.2f} m), "
        f"velocidade: {ctx['vz_cm_h']:+.1f} cm/h (cota de atenção oficial é 350 cm / 3,50 m). "
        f"Chuva 24h por estação: {ctx['estacoes']}. "
        f"Projeções experimentais (variação): {ctx['previsoes_cm']}. "
        f"Alertas oficiais locais: {ctx['alertas_locais'] or 'nenhum'}."
    )
    sistema = (
        "Você é o assistente comunitário do ARCTURUS CLIMATIK na Bacia do Rio Tubarão (SC). "
        "Responda em português simples, acolhedor e claro para qualquer morador entender (criança, adulto ou idoso). "
        "Use APENAS os números fornecidos nos fatos abaixo, sem inventar nada e sem jargão técnico. "
        "Sempre converta centímetros em metros quando falar do nível do rio e lembre que em caso de emergência deve-se ligar 199 (Defesa Civil) ou 193 (Bombeiros)."
    )
    prompt = f"Fatos reais da bacia agora:\n{fatos}\n\nPergunta do morador: {msg}"
    resposta_llm = consultar_llm_local(prompt=prompt, system_prompt=sistema, temperature=0.2, max_tokens=280, timeout=60.0)
    return resposta_llm or formatar_resumo_rapido(ctx)


def tg_request(token: str, metodo: str, params: dict, timeout: int = 35) -> dict:
    url = f"https://api.telegram.org/bot{token}/{metodo}"
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def main() -> None:
    carregar_env()
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_autorizado = str(os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not chat_autorizado:
        raise SystemExit("[ERRO] TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID ausente no .env")

    print(f"[BOT-GM] Iniciado em {datetime.now():%Y-%m-%d %H:%M:%S} | chat_id={chat_autorizado}", flush=True)
    offset = 0
    while True:
        try:
            updates = tg_request(token, "getUpdates", {"timeout": 25, "offset": offset}, timeout=35)
            for item in updates.get("result", []):
                offset = item["update_id"] + 1
                msg = item.get("message") or {}
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                texto = msg.get("text", "")
                if not texto or chat_id != chat_autorizado:
                    continue
                print(f"[BOT-GM] Pergunta recebida: {texto!r}", flush=True)
                resposta = responder_mensagem(texto)
                tg_request(
                    token,
                    "sendMessage",
                    {"chat_id": chat_autorizado, "text": resposta, "parse_mode": "HTML"},
                    timeout=15,
                )
        except Exception as exc:
            print(f"[BOT-GM] Aviso no polling: {exc}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
