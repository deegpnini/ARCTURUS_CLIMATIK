#!/usr/bin/env python3
"""Gera data/municipios_mesorregioes_sul.json com os 295 municípios de SC (via IBGE) e polos de PR/RS."""

import json
import unicodedata
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "data" / "municipios_mesorregioes_sul.json"

MUNICIPIOS_BACIA_TUBARAO = {
    "armazem", "braco do norte", "capivari de baixo", "grao para",
    "gravatal", "imaruí", "imarui", "jaguaruna", "lauro muller",
    "orleans", "pedras grandes", "rio fortuna", "sangao",
    "sao ludgero", "sao martinho", "treze de maio", "tubarao",
}

POLOS_PR_RS = [
    ("Curitiba", "PR", "Metropolitana de Curitiba"),
    ("Londrina", "PR", "Norte Central Paranaense"),
    ("Maringá", "PR", "Norte Central Paranaense"),
    ("Cascavel", "PR", "Oeste Paranaense"),
    ("Foz do Iguaçu", "PR", "Oeste Paranaense"),
    ("Ponta Grossa", "PR", "Centro Oriental Paranaense"),
    ("Guarapuava", "PR", "Centro-Sul Paranaense"),
    ("Paranaguá", "PR", "Metropolitana de Curitiba"),
    ("Porto Alegre", "RS", "Metropolitana de Porto Alegre"),
    ("Caxias do Sul", "RS", "Nordeste Rio-Grandense"),
    ("Pelotas", "RS", "Sudeste Rio-Grandense"),
    ("Rio Grande", "RS", "Sudeste Rio-Grandense"),
    ("Santa Maria", "RS", "Centro Ocidental Rio-Grandense"),
    ("Passo Fundo", "RS", "Noroeste Rio-Grandense"),
    ("Santa Cruz do Sul", "RS", "Centro Oriental Rio-Grandense"),
    ("Montenegro", "RS", "Metropolitana de Porto Alegre"),
]


def norm(txt: str) -> str:
    s = unicodedata.normalize("NFKD", str(txt or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(s.lower().replace("-", " ").strip().split())


def buscar_municipios_sc_ibge() -> list[tuple[str, str]]:
    url = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/42/municipios"
    req = urllib.request.Request(url, headers={"User-Agent": "ARCTURUS-CLIMATIK/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        dados = json.loads(resp.read().decode("utf-8"))
    saida = []
    for item in dados:
        nome = item.get("nome")
        meso = (
            (((item.get("microrregiao") or {}).get("mesorregiao") or {}).get("nome"))
            or (((((item.get("regiao-imediata") or {}).get("regiao-intermediaria") or {}).get("UF") or {}).get("nome")))
        )
        if nome and meso:
            saida.append((nome, meso))
    return saida


def main() -> None:
    mapa: dict[str, dict] = {}
    for nome, meso in buscar_municipios_sc_ibge():
        chave = norm(nome)
        mapa[chave] = {
            "municipio": nome,
            "uf": "SC",
            "mesorregiao": meso,
            "na_bacia_tubarao": chave in MUNICIPIOS_BACIA_TUBARAO,
        }
    for nome, uf, meso in POLOS_PR_RS:
        chave = norm(nome)
        mapa.setdefault(
            chave,
            {
                "municipio": nome,
                "uf": uf,
                "mesorregiao": meso,
                "na_bacia_tubarao": False,
            },
        )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(mapa, ensure_ascii=False, indent=2), encoding="utf-8")
    sc_count = sum(1 for v in mapa.values() if v["uf"] == "SC")
    print(f"[OK] {OUT} gerado com {len(mapa)} municípios (SC={sc_count}).")


if __name__ == "__main__":
    main()
