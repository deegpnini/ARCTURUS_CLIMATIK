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

from src.relatorios.consulta_mesorregiao import consultar_avisos_por_texto, localizar_municipio
from src.relatorios.llm_local import consultar_llm_local, servidor_local_disponivel
from src.relatorios.avisos_nivel import classificar_avisos, formatar_aviso
from src.relatorios.consulta_mesorregiao import avisos_estruturados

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
                if hasattr(row[0], "tzinfo"):
                    ctx["idade_cota_min"] = (datetime.now(row[0].tzinfo) - row[0]).total_seconds() / 60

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

    _age = lambda f: (datetime.now().timestamp() - f.stat().st_mtime) / 60 if f.exists() else None
    ctx["idade_dc_min"] = _age(dc_file)
    ctx["idade_prev_min"] = _age(prev_file)
    ctx["avisos_inmet"] = []
    ctx["idade_avisos_min"] = None
    av_file = BASE / "data" / "avisos_ativos.json"
    if av_file.exists():
        try:
            ctx["avisos_inmet"] = json.loads(av_file.read_text(encoding="utf-8")).get("avisos", [])
            ctx["idade_avisos_min"] = _age(av_file)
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
        prev_amanha_txt = "previsão numérica de amanhã indisponível (isso não significa ausência de risco)"

    falhas = []
    ic = ctx.get("idade_cota_min")
    if cota is None:
        falhas.append("cota do rio sem leitura")
    elif ic is not None and ic > 90:
        falhas.append(f"cota do rio desatualizada ({ic/60:.1f} h)")
    idc = ctx.get("idade_dc_min")
    if not ctx.get("estacoes"):
        falhas.append("chuva das estações sem dado")
    elif idc is not None and idc > 90:
        falhas.append(f"chuva das estações desatualizada ({idc/60:.1f} h)")
    ip = ctx.get("idade_prev_min")
    if ip is None or ip > 1080:
        falhas.append("previsão ausente ou com mais de 18 h")

    if not amanha:
        falhas.append("previsão de amanhã ausente")

    av_vig, av_prox, nivel_av, av_ilegiveis = classificar_avisos(
        ctx.get("avisos_inmet", []), ["Sul Catarinense", "Grande Florianópolis"], datetime.now())
    if av_ilegiveis:
        falhas.append(f"{av_ilegiveis} aviso(s) INMET da região com data ou severidade ilegível")
    iav = ctx.get("idade_avisos_min")
    if iav is None or iav > 180:
        falhas.append("avisos oficiais INMET ausentes ou desatualizados")

    motivos = []
    if ch1 >= 15.0:
        motivos.append(f"chuva de {ch1:.1f} mm na última hora")
    if ch24 >= 40.0:
        motivos.append(f"chuva de {ch24:.1f} mm em 24h")
    if cota is not None and cota >= 350:
        motivos.append(f"cota do rio em {cota:.0f} cm")
    if ctx.get("alertas_locais"):
        motivos.append("alerta local ativo")
    if amanha and float(amanha.get("chuva") or 0.0) >= 20.0:
        motivos.append("chuva forte prevista para amanhã")
    if nivel_av >= 2:
        motivos.append("aviso INMET laranja/vermelho vigente")
    ha_risco = bool(motivos)
    atencao = (not ha_risco) and (nivel_av == 1 or bool(av_prox))

    partes = []
    if av_vig:
        partes.append("VIGENTES: " + "; ".join(formatar_aviso(x) for x in av_vig))
    if av_prox:
        partes.append("PRÓXIMOS 72h: " + "; ".join(formatar_aviso(x) for x in av_prox))
    partes += list(ctx.get("alertas_locais") or [])

    return {
        "falhas": falhas,
        "dados_ok": not falhas,
        "local": cidade_alvo,
        "hora": ctx.get("hora"),
        "chuva_obs": f"{ch1:.1f} mm (1h) / {ch24:.1f} mm (24h)" if ctx.get("estacoes") else "SEM DADO",
        "solo": solo,
        "rio": rio_txt,
        "prev_hoje": prev_hoje_txt,
        "prev_amanha": prev_amanha_txt,
        "mare": f"{ctx['mare_m']:+.2f} m em Laguna" if ctx.get("mare_m") is not None else "normal",
        "alertas": " | ".join(partes) or "nenhum aviso INMET vigente ou previsto (72h) para a região",
        "ha_risco": ha_risco,
        "atencao": atencao,
        "motivos": motivos,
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
        f"• <b>Maior chuva 24h na bacia:</b> " + (f"{ctx['chuva_max_24h']:.1f} mm" if ctx.get("estacoes") else "SEM DADO"),
    ]
    if ctx["previsoes_cm"]:
        prev_txt = " | ".join(f"{h}: {v:+.0f} cm" for h, v in sorted(ctx["previsoes_cm"].items()))
        linhas.append(f"• <b>Tendência experimental:</b> {prev_txt}")
    av_vig_r, av_prox_r, _nv_r, _ileg_r = classificar_avisos(
        ctx.get("avisos_inmet", []), ["Sul Catarinense", "Grande Florianópolis"], datetime.now())
    av = av_vig_r + av_prox_r
    iav = ctx.get("idade_avisos_min")
    for x in av_vig_r:
        linhas.append(f"⚠️ <b>INMET vigente:</b> {formatar_aviso(x)}")
    for x in av_prox_r:
        linhas.append(f"🔔 <b>INMET previsto:</b> {formatar_aviso(x)}")
    for t in ctx.get("alertas_locais") or []:
        linhas.append(f"⚠️ <b>Aviso regional:</b> {t}")
    if iav is None or iav > 180:
        linhas.append("❓ Avisos oficiais do INMET indisponíveis ou desatualizados. Consulte a Defesa Civil (199).")
    elif not av and not ctx.get("alertas_locais"):
        linhas.append("✅ Nenhum aviso INMET vigente para a região da bacia (consultado há %d min)." % iav)
    linhas.append("\n<i>Informativo. Emergência: Defesa Civil 199 · Bombeiros 193.</i>")
    return "\n".join(linhas)


def _localizar_municipios_no_texto(texto: str) -> list[dict]:
    from src.relatorios.consulta_mesorregiao import carregar_mapa
    mapa = carregar_mapa()
    if not mapa:
        return []
    texto_norm = f" {_norm(texto).replace('-', ' ')} "
    encontrados = []
    vistos = set()
    for chave in sorted(mapa.keys(), key=len, reverse=True):
        if f" {chave} " in texto_norm or _norm(texto) == chave:
            info = mapa[chave]
            ident = (info.get("municipio"), info.get("uf"), info.get("mesorregiao"))
            if ident not in vistos:
                vistos.add(ident)
                encontrados.append(info)
    return encontrados


def _icone_evento_inmet(texto_aviso: str) -> str:
    t = _norm(texto_aviso)
    if "tempestade" in t:
        return "⛈️"
    if "chuvas intensas" in t or "chuva" in t or "acumulado" in t:
        return "🌧️"
    if "vendaval" in t or "vento" in t:
        return "💨"
    if "granizo" in t:
        return "🧊"
    if "nenhum aviso" in t:
        return "✅"
    return "⚠️"


def _formatar_data_br(data_iso: str) -> str:
    s = str(data_iso or "").strip()[:16]
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M")
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return s


def _formatar_item_aviso(texto_aviso: str) -> str:
    icone = _icone_evento_inmet(texto_aviso)
    # Formato esperado: "Tempestade (Perigo Potencial) até 2026-12-07 23:59"
    if " até " in texto_aviso and "(" in texto_aviso and ")" in texto_aviso:
        cab, validade = texto_aviso.rsplit(" até ", 1)
        evento, resto = cab.split("(", 1)
        severidade = resto.rstrip(")").strip()
        val_br = _formatar_data_br(validade)
        return f"• {icone} <b>{evento.strip()}</b> ({severidade}) · até {val_br}"
    return f"• {icone} <b>{texto_aviso}</b>"


def _formatar_resposta_municipios(municipios: list[dict], ctx: dict) -> str:
    hora = ctx.get("hora") or datetime.now().strftime("%d/%m/%Y · %H:%M")
    linhas = [
        "⛈️ <b>ALERTA INMET · CONSULTA REGIONAL</b>",
        f"🕒 {hora}",
        "",
    ]
    nivel_geral, tem_proximo, falha_regional = 0, False, False
    for info in municipios:
        mun = info["municipio"]
        uf = info["uf"]
        meso = info["mesorregiao"]
        r = avisos_estruturados(mun)
        linhas.append(f"📍 <b>{mun}/{uf}</b> ({meso})")
        if r["status"] != "ok":
            falha_regional = True
            txt = "indisponíveis" if r["status"] == "indisponivel" else "desatualizados"
            linhas.append(f"• ⚠️ Avisos INMET {txt}: não é possível dizer que não há aviso.")
        else:
            nivel_geral = max(nivel_geral, r["nivel"])
            if r["proximos"]:
                tem_proximo = True
            for x in r["vigentes"]:
                linhas.append(f"• {_icone_evento_inmet(x['evento'])} <b>VIGENTE:</b> {formatar_aviso(x)}")
            for x in r["proximos"]:
                linhas.append(f"• {_icone_evento_inmet(x['evento'])} <b>PRÓXIMO:</b> {formatar_aviso(x)}")
            if not r["vigentes"] and not r["proximos"]:
                linhas.append("• ✅ Nenhum aviso INMET vigente ou previsto (72h)")
            if r["ilegiveis"]:
                linhas.append(f"• ⚠️ {r['ilegiveis']} aviso(s) com data ou severidade ilegível")
        linhas.append("")

    if nivel_geral >= 2:
        linhas.append("🛡️ <b>O que fazer:</b> Aviso laranja/vermelho vigente. Proteja família, pets e residência; evite áreas de risco; acompanhe a Defesa Civil.")
    elif nivel_geral == 1 or tem_proximo:
        linhas.append("🛡️ <b>O que fazer:</b> Fique atento e acompanhe os canais oficiais. Há aviso amarelo vigente ou aviso previsto para os próximos dias.")
    elif falha_regional:
        linhas.append("🛡️ <b>O que fazer:</b> Sem dado de aviso confiável agora; consulte a Defesa Civil (199) ou o site do INMET.")
    else:
        linhas.append("🛡️ <b>O que fazer:</b> Sem alerta ativo ou previsto; acompanhe os canais oficiais em caso de mudança no tempo.")
    linhas.append("📞 <b>Emergência:</b> Defesa Civil <b>199</b> · Bombeiros <b>193</b>")
    linhas.append("")
    linhas.append("ℹ️ <i>Aviso oficial repassado do INMET por mesorregião. O nível do Rio Tubarão (ERAB) refere-se à Bacia do Rio Tubarão (SC).</i>")
    return "\n".join(linhas)


def responder_mensagem(texto_usuario: str, ctx: dict | None = None) -> str:
    msg = (texto_usuario or "").strip()
    if not msg:
        return "Pode perguntar sobre o clima em qualquer cidade da bacia (ex.: São Ludgero, Orleans, Tubarão) ou usar /agora, /estacoes e /status."

    ctx = ctx if ctx is not None else coletar_contexto_atual()
    cmd = msg.lower().split()[0]

    if cmd in ("/start", "/ajuda", "/help"):
        return (
            "👋 Olá! Sou a <b>A.C.</b>, assistente do <b>ARCTURUS CLIMATIK</b>.\n"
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

    municipios = _localizar_municipios_no_texto(msg)
    fora_bacia = [m for m in municipios if not m.get("na_bacia_tubarao")]
    analise = sintetizar_boletim_cruzado(msg, ctx)

    if fora_bacia:
        resumo_muns = " | ".join(
            f"{m['municipio']}/{m['uf']} ({m['mesorregiao']}): {consultar_avisos_por_texto(m['municipio'])}"
            for m in fora_bacia
        )
        analise["local"] = ", ".join(f"{m['municipio']}/{m['uf']}" for m in fora_bacia)
        analise["alertas"] = resumo_muns

    fallback_direto = (
        (_formatar_resposta_municipios(municipios, ctx) + (f"\n\n🌊 <b>Rio Tubarão (ERAB):</b> {analise['rio']}" if any(m.get("na_bacia_tubarao") for m in municipios) else ""))
        if fora_bacia
        else (
            f"📍 <b>{analise['local']}</b> ({analise['hora']})\n"
            f"• <b>Chuva observada (DCSC):</b> {analise['chuva_obs']}\n"
            f"• <b>Condição do solo:</b> {analise['solo']}\n"
            f"• <b>Rio Tubarão:</b> {analise['rio']}\n"
            f"• <b>Hoje:</b> {analise['prev_hoje']}\n"
            f"• <b>Amanhã:</b> {analise['prev_amanha']}\n"
            f"• <b>Alertas:</b> {analise['alertas']}\n"
            f"• <b>Dados:</b> {'completos' if analise['dados_ok'] else 'INCOMPLETOS — ' + '; '.join(analise['falhas'])}"
        )
    )

    if fora_bacia:
        return fallback_direto

    if not servidor_local_disponivel(timeout=1.5):
        return fallback_direto

    if fora_bacia:
        ficha_curta = (
            f"Municípios consultados (fora da Bacia do Tubarão): {analise['local']} | Data/hora: {analise['hora']}\n"
            f"Avisos INMET por mesorregião: {analise['alertas']}\n"
            f"Observação: não atribua a cota do Rio Tubarão (ERAB) a municípios fora da bacia."
        )
        sistema = (
            "Você é a A.C. (Arcturus Climatik), assistente comunitária do ARCTURUS CLIMATIK. "
            "Responda de forma clara, direta e objetiva sobre os avisos vigentes do INMET e a mesorregião "
            "dos municípios consultados, usando APENAS os dados da ficha. "
            "Não atribua a leitura do Rio Tubarão a cidades fora da bacia. "
            "Se houver aviso vigente, informe evento, severidade e validade, oriente proteger família, pets e residência "
            "e cite Defesa Civil 199 e Bombeiros 193."
        )
    else:
        ficha_curta = (
            f"Local: {analise['local']} | Data/hora: {analise['hora']}\n"
            f"Chuva medida Defesa Civil SC: {analise['chuva_obs']} | Solo: {analise['solo']}\n"
            f"Rio Tubarão: {analise['rio']} | Maré: {analise['mare']}\n"
            f"Previsão hoje: {analise['prev_hoje']}\n"
            f"Previsão amanhã: {analise['prev_amanha']}\n"
            f"Alertas oficiais: {analise['alertas']}\n"
            f"Risco elevado: {'SIM' if analise['ha_risco'] else 'NÃO'} | Atenção: {'SIM' if analise.get('atencao') else 'NÃO'} | Motivos: {'; '.join(analise.get('motivos') or []) or 'nenhum'}\n"
            f"Dados: {'COMPLETOS' if analise['dados_ok'] else 'INCOMPLETOS — ' + '; '.join(analise['falhas'])}"
        )
        sistema = (
            "Você é a A.C. (Arcturus Climatik), assistente comunitária do ARCTURUS CLIMATIK na Bacia do Rio Tubarão (SC). "
            "Escreva um boletim falado natural, caloroso e direto (2 parágrafos curtos, estilo rádio/WhatsApp comunitário) "
            "cruzando APENAS os dados da ficha abaixo — NUNCA invente temperatura, vento ou umidade que não estejam escritos na ficha. "
            "Fale a hora, como está o tempo/chuva agora, o estado do solo, a cota do rio em metros e o que esperar para amanhã. "
            "Se Risco elevado = SIM, cite os Motivos da ficha e oriente a proteger família, pets e residência, citando 199 (Defesa Civil) e 193 (Bombeiros); "
            "se Risco elevado = NÃO e Dados = COMPLETOS, tranquilize de forma acolhedora; "
            "se Dados = INCOMPLETOS, diga com clareza o que está sem dado ou desatualizado, NÃO tranquilize e recomende consultar a Defesa Civil (199). "
            "Não cite causas ou fenômenos que não estejam escritos na ficha. "
            "Se Atenção = SIM e Risco elevado = NÃO, diga que há aviso oficial vigente ou previsto, cite evento, nível e validade, peça atenção sem alarmismo e NÃO diga risco elevado nem mande proteger a residência. "
            "Se houver aviso do INMET em Alertas oficiais, informe evento, nível e validade, NÃO tranquilize e oriente consultar a Defesa Civil (199)."
        )

    prompt = f"Ficha cruzada ARCTURUS:\n{ficha_curta}\n\nPergunta: {msg}"
    resposta_llm = consultar_llm_local(prompt=prompt, system_prompt=sistema, temperature=0.25, max_tokens=512, timeout=75.0)
    if resposta_llm:
        resposta_llm = resposta_llm.replace("**", "")
    return resposta_llm or fallback_direto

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
