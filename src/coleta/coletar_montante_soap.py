#!/usr/bin/env python3
"""
Coletor Telemétrico a Montante via SOAP Público (hidroana) — Ramo Norte (Braço do Norte).
Estações:
  - 84536000: Rio Fortuna Jusante (cota altimétrica em cm; delta relativo sobre base fixa 10857.0)
  - 84538500: São Maurício Jusante (cota altimétrica em cm; delta relativo sobre base fixa 9518.0)

Isolado do motor de produção v8_final_bacia. Falhas de rede/SOAP são registradas no status
sem interromper o run_cycle.sh.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[2]
OUT_DIR = BASE_DIR / "data" / "ana_telemetrica_soap"
OUT_DIR.mkdir(parents=True, exist_ok=True)
STATUS_FILE = OUT_DIR / "status_montante_soap.json"
PARQUET_1H = OUT_DIR / "montante_ramo_norte_1h.parquet"

LIMITE_FRESCOR_MIN = 120.0   # Telemetria ANA é horária; > 2h indica atraso/stale
BASE_DATUM_RF_CM = 10857.0   # Referência fixa de base (mediana seca) para Rio Fortuna (84536000)
BASE_DATUM_SM_CM = 9518.0    # Referência fixa de base (mediana seca) para São Maurício (84538500)
MIN_COTA_ALTIMETRICA_CM = 8000.0
MAX_COTA_ALTIMETRICA_CM = 13000.0

ESTACOES_RAMO_NORTE = {
    "84536000": {
        "nome": "RIO_FORTUNA_JUSANTE",
        "trecho_bacia": "Ramo Norte (Braço do Norte - Montante)",
        "tipo_datum": "altimetrico_cm_base_10857",
        "base_datum_cm": BASE_DATUM_RF_CM,
    },
    "84538500": {
        "nome": "SAO_MAURICIO_JUSANTE",
        "trecho_bacia": "Ramo Norte (Braço do Norte - Médio/Montante)",
        "tipo_datum": "altimetrico_cm_base_9518",
        "base_datum_cm": BASE_DATUM_SM_CM,
    },
}


def filtrar_faixa_fisica_cm(serie: pd.Series) -> pd.Series:
    num = pd.to_numeric(serie, errors="coerce")
    return num.where((num >= MIN_COTA_ALTIMETRICA_CM) & (num <= MAX_COTA_ALTIMETRICA_CM))


def calcular_cota_relativa_cm(cod: str, cota_bruta_cm: float) -> float:
    base = ESTACOES_RAMO_NORTE[cod]["base_datum_cm"]
    return round(float(cota_bruta_cm) - base, 2)


def _salvar_csv_atomico(df: pd.DataFrame, destino: Path) -> None:
    fd, tmp_path = tempfile.mkstemp(dir=str(OUT_DIR), prefix=f".{destino.stem}_", suffix=".tmp")
    os.close(fd)
    try:
        df.to_csv(tmp_path, index=False)
        os.replace(tmp_path, destino)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _dias_busca_necessarios(arq_dest: Path, agora: datetime) -> int:
    if not arq_dest.exists():
        return 7
    try:
        df_ant = pd.read_csv(arq_dest, usecols=["DataHora"])
        ts_max = pd.to_datetime(df_ant["DataHora"], errors="coerce").max()
        if pd.isna(ts_max):
            return 7
        atraso_h = (agora - ts_max.to_pydatetime()).total_seconds() / 3600.0
        return 2 if atraso_h <= 24.0 else 7
    except Exception:
        return 7


def _atualizar_estacao(cod: str, meta: dict, agora: datetime) -> dict:
    import hidroana

    arq_dest = OUT_DIR / f"{cod}.csv"
    dias_busca = _dias_busca_necessarios(arq_dest, agora)
    d_i = (agora - timedelta(days=dias_busca)).strftime("%Y-%m-%d")
    d_f = agora.strftime("%Y-%m-%d")

    with tempfile.TemporaryDirectory() as tmp_dir:
        hidroana.get_telemetric_list(
            list_est=[cod],
            d_i=d_i,
            d_f=d_f,
            caminho=tmp_dir + "/",
            disp=False,
        )
        arq_novo = Path(tmp_dir) / f"{cod}.csv"
        if not arq_novo.exists():
            raise FileNotFoundError(f"SOAP não gerou {cod}.csv")
        df_novo = pd.read_csv(arq_novo)

    if arq_dest.exists():
        df_ant = pd.read_csv(arq_dest)
        df_comb = pd.concat([df_ant, df_novo], ignore_index=True)
    else:
        df_comb = df_novo.copy()

    df_comb["_ts"] = pd.to_datetime(df_comb["DataHora"], errors="coerce")
    df_comb = df_comb.dropna(subset=["_ts"]).sort_values("_ts")
    df_comb = df_comb.drop_duplicates(subset=["_ts"], keep="last")
    df_comb["DataHora"] = df_comb["_ts"].dt.strftime("%Y-%m-%d %H:%M:%S")
    df_out = df_comb.drop(columns=["_ts"])
    _salvar_csv_atomico(df_out, arq_dest)

    nivel = filtrar_faixa_fisica_cm(df_out["Nivel (m)"])
    validos = df_out[nivel.notna()].copy()
    if validos.empty:
        return {
            "codigo": cod,
            "nome": meta["nome"],
            "trecho_bacia": meta["trecho_bacia"],
            "tipo_datum": meta["tipo_datum"],
            "ok": False,
            "fresco": False,
            "motivo": "sem_leituras_na_faixa_fisica",
        }

    ts_ult = pd.to_datetime(validos["DataHora"].iloc[-1])
    idade_min = round((agora - ts_ult.to_pydatetime()).total_seconds() / 60.0, 1)
    cota_bruta = float(nivel.loc[validos.index[-1]])
    cota_rel = calcular_cota_relativa_cm(cod, cota_bruta)

    return {
        "codigo": cod,
        "nome": meta["nome"],
        "trecho_bacia": meta["trecho_bacia"],
        "tipo_datum": meta["tipo_datum"],
        "ok": True,
        "fresco": bool(0.0 <= idade_min <= LIMITE_FRESCOR_MIN),
        "janela_busca_dias": dias_busca,
        "ultima_leitura": ts_ult.isoformat(timespec="seconds"),
        "idade_leitura_min": idade_min,
        "cota_bruta_cm": round(cota_bruta, 2),
        "cota_relativa_cm": cota_rel,
        "total_registros_arquivo": int(len(df_out)),
    }


def _consolidar_parquet_1h() -> str | None:
    series = {}
    for cod, col in [("84536000", "rf_cota_cm"), ("84538500", "sm_cota_bruta_cm")]:
        arq = OUT_DIR / f"{cod}.csv"
        if not arq.exists():
            continue
        df = pd.read_csv(arq)
        df["ts"] = pd.to_datetime(df["DataHora"], errors="coerce")
        df[col] = filtrar_faixa_fisica_cm(df["Nivel (m)"])
        df = df.dropna(subset=["ts", col]).sort_values("ts")
        if not df.empty:
            series[col] = df.set_index("ts")[col].resample("1h").mean().interpolate(limit=1)

    if not series:
        return None

    df_1h = pd.DataFrame(series).sort_index()
    if "rf_cota_cm" in df_1h.columns:
        df_1h["rf_cota_cm"] = df_1h["rf_cota_cm"].round(2)
        df_1h["rf_cota_rel_cm"] = (df_1h["rf_cota_cm"] - BASE_DATUM_RF_CM).round(2)
        df_1h["rf_delta_1h_cm"] = df_1h["rf_cota_rel_cm"].diff(1).round(2)
        df_1h["rf_delta_3h_cm"] = df_1h["rf_cota_rel_cm"].diff(3).round(2)
    if "sm_cota_bruta_cm" in df_1h.columns:
        df_1h["sm_cota_rel_cm"] = (df_1h["sm_cota_bruta_cm"] - BASE_DATUM_SM_CM).round(2)
        df_1h["sm_delta_1h_cm"] = df_1h["sm_cota_rel_cm"].diff(1).round(2)
        df_1h["sm_delta_3h_cm"] = df_1h["sm_cota_rel_cm"].diff(3).round(2)

    df_1h.to_parquet(PARQUET_1H)
    return str(PARQUET_1H)


def main() -> int:
    agora = datetime.now()
    resultados = {}
    erros = {}

    for cod, meta in ESTACOES_RAMO_NORTE.items():
        try:
            resultados[cod] = _atualizar_estacao(cod, meta, agora)
        except Exception as exc:
            erros[cod] = f"{type(exc).__name__}: {exc}"
            resultados[cod] = {
                "codigo": cod,
                "nome": meta["nome"],
                "trecho_bacia": meta["trecho_bacia"],
                "tipo_datum": meta["tipo_datum"],
                "ok": False,
                "fresco": False,
                "erro": erros[cod],
            }

    parquet_gerado = None
    try:
        parquet_gerado = _consolidar_parquet_1h()
    except Exception as exc:
        erros["consolidacao_1h"] = f"{type(exc).__name__}: {exc}"

    frescas = [r for r in resultados.values() if r.get("fresco")]
    status = {
        "timestamp_coleta": agora.isoformat(timespec="seconds"),
        "fonte": "ANA_HIDROWEB_SOAP_PUBLICO",
        "cobertura_hidrografica": "RAMO_NORTE_BRACO_DO_NORTE_APENAS",
        "limite_frescor_min": LIMITE_FRESCOR_MIN,
        "ok_geral": len(frescas) > 0,
        "estacoes_frescas": len(frescas),
        "total_estacoes": len(ESTACOES_RAMO_NORTE),
        "parquet_1h": parquet_gerado,
        "estacoes": resultados,
        "erros": erros,
    }
    STATUS_FILE.write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")

    resumo = ", ".join(
        f"{c}: {r.get('cota_relativa_cm')}cm (idade={r.get('idade_leitura_min')}m, fresco={r.get('fresco')})"
        if r.get("ok")
        else f"{c}: FALHA"
        for c, r in resultados.items()
    )
    print(f"[MONTANTE SOAP | Ramo Norte] {resumo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
