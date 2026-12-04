#!/usr/bin/env python3
"""
validar_contexto_noticias_v2.py — Coleta notícias e comunicados oficiais de SC
e cruza com o ARCTURUS como trilha contextual auxiliar (não primária).
"""
import argparse
import html
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

FONTES = {
    "SCTODODIA": {"url": "https://sctd.com.br/feed/", "tipo": "portal"},
    "Portal Click Sul": {"url": "https://portalclicksul.com.br/feed/", "tipo": "portal"},
    "ND Mais": {"url": "https://ndmais.com.br/feed/", "tipo": "portal"},
    "Defesa Civil SC": {"url": "https://www.defesacivil.sc.gov.br/feed/", "tipo": "oficial"},
}

# Fontes adicionais configuráveis (feeds/páginas/fóruns públicos para cruzamento)
FONTES_ADICIONAIS: list[dict] = [
    # {"nome": "Exemplo", "url": "https://exemplo.com/feed/", "tipo": "forum"},
]

MUNICIPIOS_BACIA = [
    "tubarão", "tubarao", "orleans", "lauro müller", "lauro muller",
    "braço do norte", "braco do norte", "são ludgero", "sao ludgero",
    "grão-pará", "grao-para", "anitápolis", "anitapolis", "são bonifácio",
    "sao bonifacio", "rio fortuna", "santa rosa de lima", "pedras grandes",
    "armazém", "armazem", "gravatal", "são martinho", "sao martinho",
    "capivari de baixo", "jaguaruna", "sangão", "sangao", "laguna",
]

TERMOS_SEVERIDADE = [
    "enchente", "alagamento", "temporal", "cheia", "inundação", "inundacao",
    "defesa civil", "deslizamento", "transbordamento", "emergência", "emergencia",
]

TERMOS_CONTEXTO = ["chuva", "previsão", "previsao", "nota meteorológica", "el niño"]


def limpar_texto(texto: str) -> str:
    sem_cdata = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", texto, flags=re.DOTALL)
    sem_tags = re.sub(r"<[^>]+>", " ", sem_cdata)
    return html.unescape(re.sub(r"\s+", " ", sem_tags)).strip()


def publicacao_recente(data: str, agora=None, max_horas: int = 12) -> bool:
    if not data:
        return False
    try:
        publicada = parsedate_to_datetime(data)
        if publicada.tzinfo is None:
            publicada = publicada.replace(tzinfo=timezone.utc)
        ref = agora or datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        idade = ref.astimezone(timezone.utc) - publicada.astimezone(timezone.utc)
        return timedelta(0) <= idade <= timedelta(hours=max_horas)
    except (TypeError, ValueError, OverflowError):
        return False


def buscar_feed(url: str, tipo_fonte: str, nome_fonte: str, max_horas: int = 12) -> list[dict]:
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "ARCTURUS_CLIMATIK/1.0"})
        if r.status_code != 200:
            return []

        itens = re.findall(r"<item>(.*?)</item>", r.text, flags=re.DOTALL)
        noticias = []
        for item in itens[:20]:
            titulo = re.search(r"<title>(.*?)</title>", item, flags=re.DOTALL)
            link = re.search(r"<link>(.*?)</link>", item, flags=re.DOTALL)
            data = re.search(r"<pubDate>(.*?)</pubDate>", item, flags=re.DOTALL)
            descricao = re.search(r"<description>(.*?)</description>", item, flags=re.DOTALL)

            if not titulo:
                continue

            data_pub = limpar_texto(data.group(1)) if data else ""
            if not publicacao_recente(data_pub, max_horas=max_horas):
                continue

            titulo_limpo = limpar_texto(titulo.group(1))
            descricao_limpa = limpar_texto(descricao.group(1)) if descricao else ""
            texto_completo = f"{titulo_limpo} {descricao_limpa}".lower()

            municipios_encontrados = [m for m in MUNICIPIOS_BACIA if m in texto_completo]
            severidade_encontrada = [t for t in TERMOS_SEVERIDADE if t in texto_completo]
            contexto_encontrado = [t for t in TERMOS_CONTEXTO if t in texto_completo]

            if tipo_fonte != "oficial" and not (municipios_encontrados or severidade_encontrada or contexto_encontrado):
                continue

            escopo = "BACIA_TUBARAO_SUL" if municipios_encontrados else "ESTADUAL_GERAL"
            if severidade_encontrada:
                relevancia = "alta_local" if municipios_encontrados else "alta_estadual"
            elif municipios_encontrados or contexto_encontrado:
                relevancia = "media"
            else:
                relevancia = "geral"

            noticias.append({
                "fonte": nome_fonte,
                "tipo_fonte": tipo_fonte,
                "titulo": titulo_limpo,
                "descricao": descricao_limpa[:200],
                "link": limpar_texto(link.group(1)) if link else "",
                "data": data_pub,
                "municipios": municipios_encontrados,
                "severidade": severidade_encontrada,
                "contexto": contexto_encontrado,
                "escopo": escopo,
                "relevancia": relevancia,
            })

        return noticias
    except Exception as e:
        print(f"   ⚠️ {nome_fonte}: {e}")
        return []


def ler_dados_arcturus() -> dict:
    dados = {"cota_atual": None, "v11c": None}
    try:
        import psycopg2
        conn = psycopg2.connect("postgresql:///arcturus")
        cur = conn.cursor()
        cur.execute("SELECT timestamp, cota_cm FROM leituras WHERE qc = 'VALIDO' ORDER BY timestamp DESC LIMIT 1")
        row = cur.fetchone()
        if row:
            dados["cota_atual"] = {"timestamp": row[0].isoformat(), "cota_cm": float(row[1])}
        cur.close()
        conn.close()
    except Exception:
        pass

    try:
        log_sombra = BASE_DIR / "logs" / "sombra_v11c.jsonl"
        if log_sombra.exists():
            linhas = [ln for ln in log_sombra.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if linhas:
                ultima = json.loads(linhas[-1])
                dados["v11c"] = {
                    "cota_atual_cm": ultima.get("cota_atual_cm"),
                    "delta_pred_24h_cm": ultima.get("delta_pred_24h_cm"),
                    "cota_prevista_24h_cm": ultima.get("cota_prevista_24h_cm"),
                    "confianca": ultima.get("confianca_operacional"),
                }
    except Exception:
        pass
    return dados


def main():
    parser = argparse.ArgumentParser(description="Validação contextual de notícias/comunicados.")
    parser.add_argument("--saida", default=str(DATA_DIR / "validacao_contextual_noticias.json"))
    parser.add_argument("--max-horas", type=int, default=12)
    args = parser.parse_args()

    todas_fontes = {**FONTES}
    for f in FONTES_ADICIONAIS:
        todas_fontes[f["nome"]] = {"url": f["url"], "tipo": f["tipo"]}

    todas_noticias = []
    for nome, cfg in todas_fontes.items():
        itens = buscar_feed(cfg["url"], cfg["tipo"], nome, max_horas=args.max_horas)
        todas_noticias.extend(itens)
        print(f"   {nome} ({cfg['tipo']}): {len(itens)} itens")

    ordem = {"alta_local": 0, "alta_estadual": 1, "media": 2, "geral": 3}
    todas_noticias.sort(key=lambda x: ordem.get(x["relevancia"], 3))

    resultado = {
        "timestamp_consulta": datetime.now().isoformat(),
        "arcturus": ler_dados_arcturus(),
        "noticias": todas_noticias[:15],
    }
    saida = Path(args.saida)
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(json.dumps(resultado, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[OK] JSON salvo em: {saida} ({len(resultado['noticias'])} itens)")


if __name__ == "__main__":
    main()
