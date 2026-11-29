#!/usr/bin/env python3
"""Auditoria somente leitura da cobertura temporal montante/jusante."""

import json
import os
from pathlib import Path

import pandas as pd
import psycopg2

# Episódios observados; janelas inclusivas.
EPISODIOS = [
    ("ep10", "2026-11-20 21:01:03", "2026-11-24 06:30:31"),
    ("ep11", "2026-11-24 20:30:40", "2026-11-26 09:00:32"),
    ("ep12", "2026-11-26 21:16:09", "2026-11-27 00:15:37"),
    ("ep13", "2026-11-27 07:45:34", "2026-11-27 08:30:30"),
]

RAIZES = [
    Path("data/consolidado"),
    Path("data/historico_montante"),
]

ARQUIVOS = [
    Path("data/chuva_montante_historica.csv"),
    Path("data/contorno_jusante_laguna.json"),
]

# Variações comuns de nome para colunas de horário.
COLS_TEMPO = {
    "timestamp", "ts", "datetime", "date", "data_hora",
    "datahora", "data_hora_medicao", "data_atualizacao",
    "data", "hora", "time", "ts_origem",
}


def parse_ts(s):
    """Converte datas para UTC, preservando o fuso quando presente."""
    return pd.to_datetime(s, errors="coerce", utc=True)


def encontrar_coluna_tempo(df):
    for col in df.columns:
        nome = str(col).strip().lower()
        if nome in COLS_TEMPO or "timestamp" in nome or nome.startswith("ts_"):
            return col
    return None


def resumir(nome, df, coluna_tempo):
    ts = parse_ts(df[coluna_tempo])
    ok = ts.notna()
    if not ok.any():
        print(f"\n{nome}: coluna temporal '{coluna_tempo}', mas sem datas válidas.")
        return

    dados = df.loc[ok].copy()
    dados["_ts_utc"] = ts[ok]
    print(
        f"\n{nome} [{coluna_tempo}]: {len(dados)} linhas com horário; "
        f"{dados['_ts_utc'].min()} → {dados['_ts_utc'].max()}"
    )

    for ep, inicio, fim in EPISODIOS:
        a = parse_ts(inicio)
        b = parse_ts(fim)
        if pd.isna(a) or pd.isna(b):
            print(f"  {ep}: janela inválida ({inicio} -> {fim})")
            continue
        trecho = dados[dados["_ts_utc"].between(a, b)]
        if trecho.empty:
            print(f"  {ep}: 0 linhas no episódio")
        else:
            print(
                f"  {ep}: n={len(trecho)}, "
                f"{trecho['_ts_utc'].min()} → {trecho['_ts_utc'].max()}"
            )


def ler_json(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj, list):
            return pd.json_normalize(obj)
        if isinstance(obj, dict):
            for chave in ("data", "leituras", "registros", "items", "observations", "estacoes"):
                if isinstance(obj.get(chave), list):
                    return pd.json_normalize(obj[chave])
            return pd.json_normalize(obj)
    except Exception as exc:
        print(f"\n{path}: não foi possível interpretar o JSON: {exc}")
    return pd.DataFrame()


def auditar_arquivo(path):
    if not path.exists():
        print(f"\n{path}: arquivo não encontrado")
        return

    try:
        if path.suffix.lower() == ".csv":
            df = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
        elif path.suffix.lower() == ".json":
            df = ler_json(path)
        else:
            return
    except Exception as exc:
        print(f"\n{path}: erro de leitura: {exc}")
        return

    if df.empty:
        print(f"\n{path}: sem linhas ou formato vazio")
        return

    col_tempo = encontrar_coluna_tempo(df)
    if col_tempo is None:
        print(
            f"\n{path}: sem coluna temporal reconhecida. "
            f"Colunas: {list(df.columns)}"
        )
        return

    resumir(str(path), df, col_tempo)


def auditar_postgres():
    dsn = os.environ.get("DATABASE_URL") or "dbname=arcturus user=oikos"
    try:
        with psycopg2.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'contorno_jusante'
                    ORDER BY ordinal_position
                    """
                )
                colunas = [r[0] for r in cur.fetchall()]
                if not colunas:
                    print("\nPostgres contorno_jusante: tabela não encontrada.")
                    return

                tempo = next(
                    (
                        c for c in colunas
                        if c.lower() in COLS_TEMPO
                        or "timestamp" in c.lower()
                        or c.lower().startswith("ts_")
                    ),
                    None,
                )
                if tempo is None:
                    print(
                        f"\nPostgres contorno_jusante: sem coluna temporal óbvia. "
                        f"Colunas: {colunas}"
                    )
                    return

                cur.execute(
                    f'SELECT * FROM public.contorno_jusante '
                    f'WHERE "{tempo}" IS NOT NULL ORDER BY "{tempo}"'
                )
                linhas = cur.fetchall()
                df = pd.DataFrame(linhas, columns=[d[0] for d in cur.description])

        resumir("Postgres public.contorno_jusante", df, tempo)

    except Exception as exc:
        print(f"\nPostgres contorno_jusante: falha na consulta somente leitura: {exc}")


def main():
    print("=== AUDITORIA SOMENTE LEITURA: MONTANTE / JUSANTE ===")
    for raiz in RAIZES:
        if raiz.exists():
            for path in sorted(raiz.rglob("*")):
                if path.suffix.lower() in {".csv", ".json"}:
                    auditar_arquivo(path)
        else:
            print(f"\nDiretório não encontrado: {raiz}")

    for path in ARQUIVOS:
        auditar_arquivo(path)

    auditar_postgres()


if __name__ == "__main__":
    main()
