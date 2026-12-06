#!/usr/bin/env python3
"""Bot interativo do Telegram (v3): cruzamento hidrometeorológico completo + Gemma 4 local rápido."""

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


def _classificar_solo(ch24: float, ch72: float) -> str:
    if ch24 >= 35.0 or ch72 >= 60.0:
        return "solo encharcado (alta saturação)"
    if ch24 >= 8.0 or ch72 >= 20.0:
        return "solo úmido"
    return "solo seco a ligeiramente úmido"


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
                trecho = e.get("trecho_bacia") or nome
                ch1 = float(e.get("chuva_1h_mm") or e.get("chuva_1h") or 0.0)
                ch6 = float(e.get("chuva_6h_mm") or e.get("chuva_6h") or 0.0)
                ch24 = float(e.get("chuva_24h_mm") or e.get("chuva_24h") or 0.0)
                ch72 = float(e.get("chuva_72h_mm") or e.get("chuva_72h") or ch24)
                rio_m = e.get("rio_m") if e.get("rio_m") is not None else e.get("nivel_rio_m")
                ctx["estacoes"].append(
                    {
                        "nome": nome,
                        "trecho": trecho,
                        "ch1": ch1,
                        "ch6": ch6,
                        "ch24": ch24,
                        "ch72": ch72,
                        "rio_m": rio_m,
                        "atualizacao": e.get("atualizacao_estacao", ""),
                    }
                )
                if ch24 > ctx["chuva_max_24h"]:
                    ctx["chuva_max_24h"] = ch24
        except Exception:
            pass

    prev_file = BASE / "data" / "previsao_tempo.json"
    if prev_file.exists():
        try:
            raw_prev = json.loads(prev_file.read_text(encoding="utf-8"))
            cidades_dict = raw_prev.get("dados_cidades") or raw_prev.get("cidades") or raw_prev
            if isinstance(cidades_dict, dict):
                for cid, dados_cid in cidades_dict.items():
                    if isinstance(dados_cid, dict) and any(k in dados_cid for k in ("hoje", "amanha", "depois_amanha")):
                        ctx["previsao_cidades"][cid] = dados_cid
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


def sintetizar_boletim_cruzado(msg: str, ctx: dict) -> dict:
    """Cruza telemetria DCSC + previsão municipal + ERAB + estado do solo antes de chamar a LLM."""
    msg_n = _norm(msg)
    cidade_alvo = None
    prev_cid = None

    for cid, d_cid in ctx.get("previsao_cidades", {}).items():
        if _norm(cid.replace("_", " ")) in msg_n:
            cidade_alvo = cid.replace("_", " ").title()
            prev_cid = d_cid
            break

    est_alvo = None
    for e in ctx.get("estacoes", []):
        if isinstance(e, dict):
            alvo_busca = _norm(f"{e.get('nome', '')} {e.get('trecho', '')}")
            if cidade_alvo and _norm(cidade_alvo) in alvo_busca:
                est_alvo = e
                break
            if any(tok in msg_n for tok in alvo_busca.replace("(", " ").replace(")", " ").split() if len(tok) > 4):
                est_alvo = e
                cidade_alvo = cidade_alvo or e.get("nome")
                break

    if not cidade_alvo:
        cidade_alvo = "Bacia do Rio Tubarão"

    ch1 = est_alvo["ch1"] if isinstance(est_alvo, dict) else 0.0
    ch24 = est_alvo["ch24"] if isinstance(est_alvo, dict) else ctx.get("chuva_max_24h", 0.0)
    ch72 = est_alvo.get("ch72", ch24) if isinstance(est_alvo, dict) else ch24
    solo = _classificar_solo(ch24, ch72)

    cota = ctx.get("cota_cm")
    vz = ctx.get("vz_cm_h", 0.0)
    if cota is not None:
        tend = "subindo" if vz > 1.0 else "baixando" if vz < -1.0 else "estável"
        status_rio = "normal (atenção só a partir de 3,50 m)" if cota < 350 else "atenção/alerta"
        rio_txt = f"{cota:.0f} cm ({cota/100:.2f} m), {tend}, {status_rio}"
    else:
        rio_txt = "sem leitura recente na ERAB"

    if isinstance(est_alvo, dict) and est_alvo.get("rio_m") is not None:
        rio_txt += f" | régua local DCSC: {est_alvo['rio_m']} m"

    hoje = (prev_cid or {}).get("hoje") or {}
    amanha = (prev_cid or {}).get("amanha") or {}
    if hoje:
        prev_hoje_txt = f"{hoje.get('temp_min', '?')}°C a {hoje.get('temp_max', '?')}°C, chuva prevista {hoje.get('chuva', 0)} mm"
    else:
        prev_hoje_txt = "dados horários de temperatura/vento não disponíveis na estação local"

    if amanha:
        ch_am = float(amanha.get("chuva") or 0.0)
        tend_am = "instabilidade/chuva prevista" if ch_am >= 5.0 else "tempo mais firme com chuva fraca/isolada"
        prev_amanha_txt = f"{amanha.get('temp_min', '?')}°C a {amanha.get('temp_max', '?')}°C, chuva {ch_am:.1f} mm ({tend_am})"
    else:
        prev_amanha_txt = "sem mudança brusca sinalizada nos alertas"

    ha_risco = (
        ch1 >= 15.0
        or ch24 >= 40.0
        or (cota is not None and cota >= 350)
        or bool(ctx.get("alertas_locais"))
        or (amanha and float(amanha.get("chuva") or 0.0) >= 20.0)
    )

    return {
        "local": cidade_alvo,
        "hora": ctx.get("hora"),
        "chuva_obs": f"{ch1:.1f} mm (1h) / {ch24:.1f} mm (24h)",
        "solo": solo,
        "rio": rio_txt,
        "prev_hoje": prev_hoje_txt,
        "prev_amanha": prev_amanha_txt,
        "mare": f"{ctx['mare_m']:+.2f} m em Laguna" if ctx.get("mare_m") is not None else "normal",
        "alertas": "; ".join(ctx["alertas_locais"]) if ctx.get("alertas_locais") else "nenhum alerta ativo",
        "ha_risco": ha_risco,
    }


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
        return "Pode perguntar sobre o clima em qualquer cidade da bacia (ex.: São Ludgero, Orleans, Tubarão) ou usar /agora, /estacoes e /status."

    ctx = ctx if ctx is not None else coletar_contexto_atual()
    cmd = msg.lower().split()[0]

    if cmd in ("/start", "/ajuda", "/help"):
        return (
            "👋 Olá! Sou a <b>Gm</b>, assistente do <b>ARCTURUS CLIMATIK</b>.\n"
            "Pergunte naturalmente sobre o tempo, chuva, solo ou nível do rio em qualquer cidade da bacia "
            "(ex.: <i>'Como está o clima em São Ludgero agora?'</i>), ou use:\n"
            "• /agora — panorama imediato\n• /estacoes — estações Defesa Civil SC\n• /status — saúde do sistema"
        )
    if cmd == "/agora":
        return formatar_resumo_rapido(ctx)
    if cmd == "/estacoes":
        if not ctx["estacoes"]:
            return "📡 Sem leitura recente das estações da Defesa Civil SC no momento."
        itens = []
        for e in ctx["estacoes"]:
            if isinstance(e, dict):
                itens.append(f"• {e['trecho']}: <b>{e['ch24']:.1f} mm</b> (24h) · {e['ch1']:.1f} mm (1h)")
            else:
                itens.append(f"• {e[0]}: <b>{e[1]:.1f} mm</b> (24h)")
        return "🌧️ <b>Chuva nas Estações da Bacia (Defesa Civil SC)</b>\n" + "\n".join(itens)
    if cmd == "/status":
        llm_ok = servidor_local_disponivel(timeout=1.5)
        return (
            f"⚙️ <b>Status ARCTURUS</b>\n"
            f"• Última leitura cota: {ctx['ts_leitura'] or 'N/D'}\n"
            f"• Cidades com previsão carregada: {len(ctx.get('previsao_cidades', {}))}\n"
            f"• Motor local Gemma 4 (8080): {'🟢 Online' if llm_ok else '🔴 Offline'}"
        )

    analise = sintetizar_boletim_cruzado(msg, ctx)
    if not servidor_local_disponivel(timeout=1.5):
        return (
            f"📍 <b>{analise['local']}</b> ({analise['hora']})\n"
            f"• <b>Chuva observada (DCSC):</b> {analise['chuva_obs']}\n"
            f"• <b>Condição do solo:</b> {analise['solo']}\n"
            f"• <b>Rio Tubarão:</b> {analise['rio']}\n"
            f"• <b>Hoje:</b> {analise['prev_hoje']}\n"
            f"• <b>Amanhã:</b> {analise['prev_amanha']}\n"
            f"• <b>Alertas:</b> {analise['alertas']}"
        )

    ficha_curta = (
        f"Local: {analise['local']} | Data/hora: {analise['hora']}\n"
        f"Chuva medida Defesa Civil SC: {analise['chuva_obs']} | Solo: {analise['solo']}\n"
        f"Rio Tubarão: {analise['rio']} | Maré: {analise['mare']}\n"
        f"Previsão hoje: {analise['prev_hoje']}\n"
        f"Previsão amanhã: {analise['prev_amanha']}\n"
        f"Alertas oficiais: {analise['alertas']} | Risco elevado: {'SIM' if analise['ha_risco'] else 'NÃO'}"
    )
    sistema = (
        "Você é a Gm, assistente comunitária do ARCTURUS CLIMATIK na Bacia do Rio Tubarão (SC). "
        "Escreva um boletim falado natural, caloroso e direto (2 parágrafos curtos, estilo rádio/WhatsApp comunitário) "
        "cruzando APENAS os dados da ficha abaixo — NUNCA invente temperatura, vento ou umidade que não estejam escritos na ficha. "
        "Fale a hora, como está o tempo/chuva agora, o estado do solo, a cota do rio em metros e o que esperar para amanhã. "
        "Se Risco elevado = SIM, oriente a proteger família, pets e residência e cite 199 (Defesa Civil) e 193 (Bombeiros); "
        "se Risco elevado = NÃO, tranquilize de forma acolhedora."
    )
    prompt = f"Ficha cruzada ARCTURUS:\n{ficha_curta}\n\nPergunta: {msg}"
    resposta_llm = consultar_llm_local(prompt=prompt, system_prompt=sistema, temperature=0.3, max_tokens=240, timeout=75.0)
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

    print(f"[BOT-GM] Iniciado (v3 boletim cruzado) em {datetime.now():%Y-%m-%d %H:%M:%S} | chat_id={chat_autorizado}", flush=True)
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
