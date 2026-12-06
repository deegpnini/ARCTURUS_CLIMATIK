#!/usr/bin/env python3
"""Bot interativo do Telegram conectado ao Gemma 4 local e a todas as fontes reais do ARCTURUS."""

import json
import os
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from src.relatorios.llm_local import consultar_llm_local, servidor_local_disponivel

BASE = Path(__file__).resolve().parents[2]


def _norm(txt: str) -> str:
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode("ascii")
    return s.lower().strip()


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
        "previsao_cidades": {},
        "mare_m": None,
        "vento_sul_kmh": None,
        "evento_memoria": None,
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
                ch1 = float(e.get("chuva_1h_mm") or e.get("chuva_1h") or 0.0)
                ch24 = float(e.get("chuva_24h_mm") or e.get("chuva_24h") or 0.0)
                rio_m = e.get("nivel_rio_m") or e.get("cota_m")
                ctx["estacoes"].append({"nome": nome, "ch1": ch1, "ch24": ch24, "rio_m": rio_m})
                if ch24 > ctx["chuva_max_24h"]:
                    ctx["chuva_max_24h"] = ch24
        except Exception:
            pass

    prev_file = BASE / "data" / "previsao_tempo.json"
    if prev_file.exists():
        try:
            raw_prev = json.loads(prev_file.read_text(encoding="utf-8"))
            cidades_dict = raw_prev.get("cidades", raw_prev) if isinstance(raw_prev, dict) else {}
            if isinstance(cidades_dict, dict):
                for cid, dados_cid in cidades_dict.items():
                    if isinstance(dados_cid, dict) and any(k in dados_cid for k in ("hoje", "amanha", "depois_amanha")):
                        ctx.get("previsao_cidades", {})[cid] = dados_cid
        except Exception:
            pass

    mare_file = BASE / "data" / "contorno_jusante_laguna.json"
    if mare_file.exists():
        try:
            m = json.loads(mare_file.read_text(encoding="utf-8"))
            if m.get("nivel_mare_m") is not None:
                ctx["mare_m"] = float(m["nivel_mare_m"])
            if m.get("vento_sul_kmh") is not None:
                ctx["vento_sul_kmh"] = float(m["vento_sul_kmh"])
        except Exception:
            pass

    lag_file = BASE / "data" / "lag_eventos.jsonl"
    if lag_file.exists():
        try:
            linhas = [l for l in lag_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            if linhas:
                ev = json.loads(linhas[-1])
                ctx["evento_memoria"] = {
                    "status": ev.get("status"),
                    "cota_pre_evento": ev.get("cota_pre_evento"),
                    "delta_total": ev.get("delta_total"),
                    "dominante_24h": ev.get("dominante_24h"),
                }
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


def _extrair_destaque_cidade(msg: str, ctx: dict) -> str:
    msg_n = _norm(msg)
    partes = []
    for est in ctx["estacoes"]:
        nome_est = est["nome"] if isinstance(est, dict) else est[0]
        if any(tok in msg_n for tok in _norm(nome_est).replace("(", " ").replace(")", " ").split() if len(tok) > 3):
            if isinstance(est, dict):
                rio_str = f", nível local {est['rio_m']} m" if est.get("rio_m") is not None else ""
                partes.append(f"Estação DCSC {nome_est}: chuva 1h={est['ch1']:.1f} mm, 24h={est['ch24']:.1f} mm{rio_str}.")
    for cid, d_cid in ctx.get("previsao_cidades", {}).items():
        if _norm(cid.replace("_", " ")) in msg_n:
            h = d_cid.get("hoje") or {}
            a = d_cid.get("amanha") or {}
            if h:
                partes.append(
                    f"Previsão {cid.replace('_', ' ').title()}: hoje {h.get('temp_min', '?')}°C a {h.get('temp_max', '?')}°C "
                    f"(chuva {h.get('chuva', 0)} mm); amanhã {a.get('temp_min', '?')}°C a {a.get('temp_max', '?')}°C "
                    f"(chuva {a.get('chuva', 0)} mm)."
                )
    return " ".join(partes)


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
        return "Pode perguntar sobre o nível do Rio Tubarão, clima/chuva nas cidades da bacia ou usar /agora, /estacoes e /status."

    ctx = ctx if ctx is not None else coletar_contexto_atual()
    cmd = msg.lower().split()[0]

    if cmd in ("/start", "/ajuda", "/help"):
        return (
            "👋 Olá! Sou a <b>Gm</b>, assistente do <b>ARCTURUS CLIMATIK</b>.\n"
            "Pode conversar comigo normalmente (ex.: <i>'Como está o clima em São Ludgero agora?'</i> ou <i>'Tem risco de cheia hoje?'</i>) "
            "ou usar:\n• /agora — panorama imediato\n• /estacoes — chuva nas estações DCSC\n• /status — saúde do sistema"
        )
    if cmd == "/agora":
        return formatar_resumo_rapido(ctx)
    if cmd == "/estacoes":
        if not ctx["estacoes"]:
            return "📡 Sem leitura recente das estações da Defesa Civil SC no momento."
        itens = []
        for e in ctx["estacoes"]:
            if isinstance(e, dict):
                itens.append(f"• {e['nome']}: <b>{e['ch24']:.1f} mm</b> (24h) · {e['ch1']:.1f} mm (1h)")
            else:
                itens.append(f"• {e[0]}: <b>{e[1]:.1f} mm</b> (24h)")
        return "🌧️ <b>Chuva nas Estações da Bacia (Defesa Civil SC)</b>\n" + "\n".join(itens)
    if cmd == "/status":
        llm_ok = servidor_local_disponivel(timeout=1.5)
        return (
            f"⚙️ <b>Status ARCTURUS</b>\n"
            f"• Última leitura cota: {ctx['ts_leitura'] or 'N/D'}\n"
            f"• Cidades com previsão carregada: {len(ctx['previsao_cidades'])}\n"
            f"• Motor local Gemma 4 (8080): {'🟢 Online' if llm_ok else '🔴 Offline'}"
        )

    if not servidor_local_disponivel(timeout=2.0):
        return formatar_resumo_rapido(ctx)

    destaque = _extrair_destaque_cidade(msg, ctx)
    est_resumo = ", ".join(
        f"{e['nome']}: {e['ch24']:.1f}mm/24h" if isinstance(e, dict) else f"{e[0]}: {e[1]:.1f}mm/24h"
        for e in ctx["estacoes"]
    )
    fatos = (
        f"Agora: {ctx['hora']}. "
        f"{('Destaque da cidade perguntada: ' + destaque + ' ') if destaque else ''}"
        f"Rio Tubarão na ERAB: {ctx['cota_cm']} cm ({(ctx['cota_cm'] or 0)/100:.2f} m), "
        f"variação {ctx['vz_cm_h']:+.1f} cm/h (atenção oficial começa em 350 cm / 3,50 m). "
        f"Estações DCSC (24h): {est_resumo or 'sem leitura'}. "
        f"Projeções experimentais: {ctx['previsoes_cm']}. "
        f"Maré Laguna: {ctx['mare_m']} m. "
        f"Alertas oficiais locais: {ctx['alertas_locais'] or 'nenhum'}."
    )
    sistema = (
        "Você é a Gm, assistente humana e inteligente do ARCTURUS CLIMATIK na Bacia do Rio Tubarão (SC). "
        "Converse naturalmente em português claro e acolhedor, como alguém explicando para um morador no WhatsApp/Telegram. "
        "NÃO copie listas engessadas; responda diretamente à pergunta do usuário em 1 a 3 parágrafos curtos usando APENAS os fatos reais fornecidos. "
        "Converta centímetros em metros quando citar o rio e, se perguntarem sobre risco/emergência, lembre dos telefones 199 (Defesa Civil) e 193 (Bombeiros)."
    )
    prompt = f"Dados auditados do ARCTURUS neste instante:\n{fatos}\n\nMensagem do usuário: {msg}"
    resposta_llm = consultar_llm_local(prompt=prompt, system_prompt=sistema, temperature=0.35, max_tokens=320, timeout=90.0)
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

    print(f"[BOT-GM] Iniciado (v2 conversacional) em {datetime.now():%Y-%m-%d %H:%M:%S} | chat_id={chat_autorizado}", flush=True)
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
                try:
                    tg_request(token, "sendChatAction", {"chat_id": chat_autorizado, "action": "typing"}, timeout=5)
                except Exception:
                    pass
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
