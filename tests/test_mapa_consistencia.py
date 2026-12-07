import json
import unicodedata
from pathlib import Path

from src.coleta.coletar_avisos_inmet import REGIOES
from src.relatorios.consulta_mesorregiao import localizar_municipio

MAPA = Path(__file__).resolve().parents[1] / "data" / "municipios_mesorregioes_sul.json"


def _n(s):
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def test_toda_mesorregiao_do_mapa_existe_no_coletor():
    mapa = json.loads(MAPA.read_text(encoding="utf-8"))
    validas = {_n(m) for ms in REGIOES.values() for m in ms}
    orfas = sorted({v["mesorregiao"] for v in mapa.values() if _n(v["mesorregiao"]) not in validas})
    assert orfas == [], f"mesorregiões do mapa sem cobertura no coletor INMET: {orfas}"


def test_chaves_do_mapa_sem_hifen():
    mapa = json.loads(MAPA.read_text(encoding="utf-8"))
    assert [k for k in mapa if "-" in k] == []


def test_grao_para_casa_com_e_sem_hifen_e_esta_na_bacia():
    for t in ("Grão Pará", "Grão-Pará", "clima em grao para hoje"):
        r = localizar_municipio(t)
        assert r and r["municipio"] == "Grão-Pará" and r["na_bacia_tubarao"] is True
