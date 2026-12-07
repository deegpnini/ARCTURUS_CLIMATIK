#!/usr/bin/env python3
"""Coleta avisos oficiais do INMET (RSS) e filtra mesorregioes de SC/PR/RS."""
import html, json, re, sys, unicodedata, urllib.request
from datetime import datetime
from pathlib import Path

URL = "https://apiprevmet3.inmet.gov.br/avisos/rss"
OUT = Path(__file__).resolve().parents[2] / "data" / "avisos_ativos.json"
REGIOES = {
    "SC": ["Oeste Catarinense", "Norte Catarinense", "Serrana", "Vale do Itajaí", "Grande Florianópolis", "Sul Catarinense"],
    "PR": ["Noroeste Paranaense", "Centro Ocidental Paranaense", "Norte Central Paranaense", "Norte Pioneiro Paranaense",
           "Centro Oriental Paranaense", "Oeste Paranaense", "Sudoeste Paranaense", "Centro-Sul Paranaense",
           "Sudeste Paranaense", "Metropolitana de Curitiba"],
    "RS": ["Noroeste Rio-grandense", "Nordeste Rio-grandense", "Centro Ocidental Rio-grandense", "Centro Oriental Rio-grandense",
           "Metropolitana de Porto Alegre", "Sudoeste Rio-grandense", "Sudeste Rio-grandense"],
}

def _n(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower().strip()

IDX = {_n(m): (uf, m) for uf, ms in REGIOES.items() for m in ms}

def _campo(desc, nome):
    m = re.search(r"<th[^>]*>\s*" + nome + r"\s*</th>\s*<td[^>]*>(.*?)</td>", desc, re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip() if m else ""

def _dt(s):
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def main():
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
        xml = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
        if "<rss" not in xml:
            raise ValueError("resposta sem <rss>")
    except Exception as e:
        print(f"[avisos_inmet] FALHA: {type(e).__name__}: {e} (arquivo anterior mantido)", file=sys.stderr)
        sys.exit(1)

    agora = datetime.now()
    itens = re.findall(r"<item>(.*?)</item>", xml, re.S)
    avisos = []
    for it in itens:
        d = re.search(r"<description>\s*<!\[CDATA\[(.*?)\]\]>\s*</description>", it, re.S)
        if not d:
            continue
        desc = d.group(1)
        fim = _dt(_campo(desc, "Fim"))
        if fim and fim < agora:
            continue
        area = re.sub(r"^Aviso para as [ÁA]reas?:?\s*", "", _campo(desc, "Área"))
        regs = [IDX[_n(a)] for a in re.split(r",\s*", area) if _n(a) in IDX]
        if not regs:
            continue
        tit = re.search(r"<title>(.*?)</title>", it, re.S)
        lk = re.search(r"<link>(.*?)</link>", it, re.S)
        avisos.append({
            "titulo": html.unescape(tit.group(1)).strip() if tit else "",
            "link": lk.group(1).strip() if lk else "",
            "evento": _campo(desc, "Evento"),
            "severidade": _campo(desc, "Severidade"),
            "inicio": _campo(desc, "Início"),
            "fim": _campo(desc, "Fim"),
            "descricao": _campo(desc, "Descrição"),
            "regioes": [{"uf": uf, "mesorregiao": m} for uf, m in regs],
        })
    out_ts = agora.strftime("%Y-%m-%d %H:%M:%S")
    out = {"timestamp_coleta": agora.strftime("%Y-%m-%d %H:%M:%S"), "fonte": URL,
           "total_avisos_brasil": len(itens), "avisos": avisos}
    hist = OUT.with_name("historico_avisos_inmet.jsonl")
    vistos = set()
    if hist.exists():
        for ln in hist.read_text(encoding="utf-8").splitlines():
            try:
                j = json.loads(ln)
                vistos.add((j["link"], j["fim"]))
            except Exception:
                pass
    novos = [a for a in avisos if (a["link"], a["fim"]) not in vistos]
    if novos:
        with hist.open("a", encoding="utf-8") as fh:
            for a in novos:
                fh.write(json.dumps({"visto_em": out_ts, **a}, ensure_ascii=False) + "\n")
    print(f"[avisos_inmet] historico: +{len(novos)} novos")
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT)
    print(f"[avisos_inmet] ok: {len(itens)} no Brasil, {len(avisos)} vigentes no Sul")

if __name__ == "__main__":
    main()
