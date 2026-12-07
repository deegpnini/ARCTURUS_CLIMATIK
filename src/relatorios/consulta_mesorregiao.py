"""Consulta avisos vigentes do INMET por município (SC, PR e RS) a partir de data/avisos_ativos.json."""

import json
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
MAPA_PATH = BASE / "data" / "municipios_mesorregioes_sul.json"
AVISOS_PATH = BASE / "data" / "avisos_ativos.json"


def _norm(txt: str) -> str:
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(s.lower().strip().split())


def carregar_mapa() -> dict[str, dict]:
    if not MAPA_PATH.exists():
        return {}
    return json.loads(MAPA_PATH.read_text(encoding="utf-8"))


def localizar_municipio(texto: str, mapa: dict[str, dict] | None = None) -> dict | None:
    mapa = mapa if mapa is not None else carregar_mapa()
    if not mapa:
        return None
    texto_norm = f" {_norm(texto).replace('-', ' ')} "
    # Prioriza nomes mais longos para evitar match parcial (ex.: "sao ludgero" antes de "ludgero")
    for chave in sorted(mapa.keys(), key=len, reverse=True):
        if f" {chave} " in texto_norm or _norm(texto) == chave:
            return mapa[chave]
    return None


from datetime import datetime
from src.relatorios.avisos_nivel import classificar_avisos

IDADE_MAX_AVISOS_MIN = 180


def avisos_estruturados(texto_pergunta: str, agora=None) -> dict:
    agora = agora or datetime.now()
    info = localizar_municipio(texto_pergunta, mapa=carregar_mapa())
    if not info:
        return {"status": "sem_municipio"}
    base = {"info": info, "vigentes": [], "proximos": [], "nivel": 0, "ilegiveis": 0}
    if not AVISOS_PATH.exists():
        return {**base, "status": "indisponivel"}
    try:
        dados = json.loads(AVISOS_PATH.read_text(encoding="utf-8"))
        coleta = datetime.strptime(str(dados.get("timestamp_coleta"))[:19], "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, OSError, AttributeError):
        return {**base, "status": "indisponivel"}
    idade_min = (agora - coleta).total_seconds() / 60
    if idade_min > IDADE_MAX_AVISOS_MIN or idade_min < -5:
        return {**base, "status": "desatualizado", "idade_min": idade_min}
    vig, prox, nivel, ileg = classificar_avisos(dados.get("avisos", []), [info["mesorregiao"]], agora)
    return {**base, "status": "ok", "vigentes": vig, "proximos": prox,
            "nivel": nivel, "ilegiveis": ileg, "idade_min": idade_min}


def consultar_avisos_por_texto(texto_pergunta: str) -> str:
    """Compatibilidade: devolve texto, mas agora só com avisos de fato vigentes."""
    r = avisos_estruturados(texto_pergunta)
    if r["status"] == "sem_municipio":
        return "Município não identificado no mapa regional (SC/PR/RS)."
    mun, meso = r["info"]["municipio"], r["info"]["mesorregiao"]
    if r["status"] == "indisponivel":
        return f"Avisos INMET indisponíveis para {mun} ({meso})."
    if r["status"] == "desatualizado":
        return f"Avisos INMET desatualizados para {mun} ({meso}); não é possível confirmar a situação."
    if r["vigentes"]:
        itens = [f"{x['evento']} ({x['severidade']}) até {x['fim']:%Y-%m-%d %H:%M}" for x in r["vigentes"]]
        return f"Avisos INMET vigentes para {mun} ({meso}): " + "; ".join(itens)
    return f"Nenhum aviso INMET vigente para {mun} ({meso})"

if __name__ == "__main__":
    for cidade in [
        "São Ludgero", "Criciúma", "Florianópolis", "Lages",
        "Blumenau", "Chapecó", "Joinville", "Porto Alegre", "Curitiba",
    ]:
        print(f"{cidade:15s} -> {consultar_avisos_por_texto(cidade)}")
