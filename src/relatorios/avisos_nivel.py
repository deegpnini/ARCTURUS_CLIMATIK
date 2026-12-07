"""Classifica avisos INMET por vigência e severidade (função pura, testável)."""
from datetime import datetime, timedelta
import unicodedata

COR = {1: "amarelo", 2: "laranja", 3: "vermelho"}


def _norm(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower().strip()


def nivel_severidade(sev):
    s = _norm(sev)
    if "grande perigo" in s:
        return 3
    if "perigo potencial" in s:
        return 1
    if "perigo" in s:
        return 2
    return 0


def _dt(s):
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def classificar_avisos(avisos, regioes, agora, horizonte_h=72):
    """Retorna (vigentes, proximos, nivel_max_vigente, qtd_ilegiveis)."""
    alvo = {_norm(r) for r in regioes}
    vigentes, proximos, ilegiveis = {}, {}, 0
    for a in avisos or []:
        casadas = sorted({r.get("mesorregiao", "") for r in a.get("regioes", [])
                          if _norm(r.get("mesorregiao")) in alvo})
        if not casadas:
            continue
        ini, fim = _dt(a.get("inicio")), _dt(a.get("fim"))
        nv = nivel_severidade(a.get("severidade"))
        if ini is None or fim is None or nv == 0:
            ilegiveis += 1
            continue
        item = {"evento": a.get("evento"), "severidade": a.get("severidade"),
                "nivel": nv, "ini": ini, "fim": fim, "regioes": casadas}
        chave = (item["evento"], nv, ini, fim)
        if ini <= agora <= fim:
            vigentes[chave] = item
        elif agora < ini <= agora + timedelta(hours=horizonte_h):
            proximos[chave] = item
    vig = sorted(vigentes.values(), key=lambda x: -x["nivel"])
    prox = sorted(proximos.values(), key=lambda x: (x["ini"], -x["nivel"]))
    return vig, prox, max((x["nivel"] for x in vig), default=0), ilegiveis


def formatar_aviso(x):
    return (f"{x['evento']} {COR[x['nivel']]} ({x['severidade']}) "
            f"{x['ini']:%d/%m %H:%M}–{x['fim']:%d/%m %H:%M} [{', '.join(x['regioes'])}]")
