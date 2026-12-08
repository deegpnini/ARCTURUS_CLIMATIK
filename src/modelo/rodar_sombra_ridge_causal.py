#!/usr/bin/env python3
"""
Executor em Modo Sombra Paralelo: Ridge Causal (+3h, +6h, +12h).
- Nao altera v8_final_bacia, predicoes oficiais ou alertas do Telegram.
- Verifica frescor explicito de ERAB, Chuva 3 Bracos e SOAP Ramo Norte.
- Quando Chuva ou SOAP estao stale, injeta NaN explicito nas colunas daquela fonte
  para que o SimpleImputer do Pipeline atue sem mascarar dado atrasado.
- Grava linha JSONL atomica em logs/sombra_ridge_causal.jsonl.
"""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import psycopg2

BASE = Path(__file__).resolve().parents[2]
ARTEFATO_PATH = BASE / "modelos" / "ridge_causal_3h_12h.joblib"
RAIN_CSV = BASE / "data" / "chuva_bacia_openmeteo.csv"
PARQUET_SOAP = BASE / "data" / "ana_telemetrica_soap" / "montante_ramo_norte_1h.parquet"
STATUS_SOAP = BASE / "data" / "ana_telemetrica_soap" / "status_montante_soap.json"
LOG_JSONL = BASE / "logs" / "sombra_ridge_causal.jsonl"
LOG_JSONL.parent.mkdir(parents=True, exist_ok=True)

COLS_OESTE = ["lauro_muller", "orleans", "pedras_grandes"]
COLS_NORTE = ["braco_norte", "sao_ludgero", "grao_para", "rio_fortuna"]
COLS_PLANICIE = ["pouso"]


def _slot_chuva_esperado(ts_utc: datetime) -> datetime:
    # Slots de atualizacao da chuva: 00:05, 06:05, 12:05, 18:05 (em hora local -03:00 -> 03:05, 09:05, 15:05, 21:05 UTC)
    tz_local = timezone(timedelta(hours=-3))
    dt_loc = ts_utc.astimezone(tz_local)
    for h_slot in (18, 12, 6, 0):
        cand = dt_loc.replace(hour=h_slot, minute=5, second=0, microsecond=0)
        if dt_loc >= cand:
            return cand.astimezone(timezone.utc)
    ontem = dt_loc - timedelta(days=1)
    return ontem.replace(hour=18, minute=5, second=0, microsecond=0).astimezone(timezone.utc)


def carregar_erab_causal(ts_orig_utc: datetime) -> tuple[pd.Series, dict]:
    dsn = os.getenv("ARCTURUS_DB_DSN", "dbname=arcturus")
    with psycopg2.connect(dsn) as conn:
        df = pd.read_sql(
            """
            SELECT timestamp AS ts, cota_cm
            FROM leituras
            WHERE qc = 'VALIDO' AND cota_cm IS NOT NULL
              AND timestamp >= NOW() - INTERVAL '72 hours'
            ORDER BY timestamp ASC
            """,
            conn,
        )
    s_ts = pd.to_datetime(df["ts"], errors="coerce")
    df["ts"] = s_ts.dt.tz_localize("America/Sao_Paulo", ambiguous="NaT", nonexistent="shift_forward").dt.tz_convert("UTC") if s_ts.dt.tz is None else s_ts.dt.tz_convert("UTC")
    df = df.dropna(subset=["ts"]).drop_duplicates("ts").set_index("ts").sort_index()
    df = df.loc[df.index <= ts_orig_utc]
    if df.empty:
        return pd.Series(dtype=float), {"disponivel": False, "stale": True, "idade_min": None}

    ts_ult = df.index[-1].to_pydatetime()
    idade_min = round((ts_orig_utc - ts_ult).total_seconds() / 60.0, 2)
    cota_atual = float(df["cota_cm"].iloc[-1])
    s_1h = pd.to_numeric(df["cota_cm"], errors="coerce").resample("1h").last()
    return s_1h, {
        "disponivel": True,
        "stale": bool(idade_min > 45.0),
        "idade_min": idade_min,
        "ts_ultima_leitura": ts_ult.isoformat(),
        "cota_atual_cm": cota_atual,
    }


def carregar_chuva_causal(ts_orig_utc: datetime) -> tuple[pd.DataFrame, dict]:
    if not RAIN_CSV.exists():
        return pd.DataFrame(), {"disponivel": False, "stale": True, "motivo": "arquivo_ausente"}

    mtime_utc = datetime.fromtimestamp(RAIN_CSV.stat().st_mtime, tz=timezone.utc)
    slot_esp = _slot_chuva_esperado(ts_orig_utc)
    tol = timedelta(minutes=15)
    stale = bool((mtime_utc + tol) < slot_esp)
    idade_min = round((ts_orig_utc - mtime_utc).total_seconds() / 60.0, 2)

    meta = {
        "disponivel": True,
        "stale": stale,
        "idade_arquivo_min": idade_min,
        "mtime_utc": mtime_utc.isoformat(),
        "slot_esperado_utc": slot_esp.isoformat(),
    }
    if stale:
        return pd.DataFrame(), meta

    df = pd.read_csv(RAIN_CSV, index_col=0, parse_dates=True)
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df.loc[(~df.index.isna()) & (df.index <= ts_orig_utc)].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if df.empty:
        meta["stale"] = True
        meta["motivo"] = "sem_linhas_ate_t0"
        return pd.DataFrame(), meta

    df_1h = df.resample("1h").mean()
    out = pd.DataFrame(index=df_1h.index)
    for nome, cols in [("oeste", COLS_OESTE), ("norte", COLS_NORTE), ("planicie", COLS_PLANICIE)]:
        presentes = [c for c in cols if c in df_1h.columns]
        if presentes:
            out[f"chuva_{nome}_1h"] = pd.to_numeric(df_1h[presentes].mean(axis=1), errors="coerce")
    return out, meta


def carregar_soap_causal(ts_orig_utc: datetime) -> tuple[pd.DataFrame, dict]:
    if not PARQUET_SOAP.exists():
        return pd.DataFrame(), {"disponivel": False, "stale": True, "motivo": "parquet_ausente"}

    stale_status = False
    idades_est = {}
    if STATUS_SOAP.exists():
        try:
            st = json.loads(STATUS_SOAP.read_text(encoding="utf-8"))
            stale_status = not bool(st.get("ok_geral", False))
            for cod, est in st.get("estacoes", {}).items():
                idades_est[cod] = est.get("idade_leitura_min")
        except Exception:
            stale_status = True

    mtime_utc = datetime.fromtimestamp(PARQUET_SOAP.stat().st_mtime, tz=timezone.utc)
    idade_arq_min = round((ts_orig_utc - mtime_utc).total_seconds() / 60.0, 2)
    stale = bool(stale_status or (idade_arq_min > 120.0))

    meta = {
        "disponivel": True,
        "stale": stale,
        "idade_parquet_min": idade_arq_min,
        "idades_estacoes_min": idades_est,
    }
    if stale:
        return pd.DataFrame(), meta

    df = pd.read_parquet(PARQUET_SOAP)
    if not isinstance(df.index, pd.DatetimeIndex):
        col_ts = next((c for c in df.columns if c.lower() in ("ts", "timestamp", "datahora")), None)
        if col_ts:
            df = df.set_index(col_ts)
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df.loc[(~df.index.isna()) & (df.index <= ts_orig_utc)].sort_index()
    df = df[~df.index.duplicated(keep="last")].resample("1h").last()

    out = pd.DataFrame(index=df.index)
    col_rf = next((c for c in df.columns if "84536000" in c or "rf" in c.lower()), None)
    col_sm = next((c for c in df.columns if "84538500" in c or "sm" in c.lower()), None)
    if col_rf:
        s_rf = pd.to_numeric(df[col_rf], errors="coerce")
        if s_rf.dropna().median() > 2000:
            s_rf = s_rf - 9518.0
        out["soap_rf_cota"] = s_rf
    if col_sm:
        s_sm = pd.to_numeric(df[col_sm], errors="coerce")
        if s_sm.dropna().median() > 2000:
            s_sm = s_sm - 9518.0
        out["soap_sm_cota"] = s_sm
    return out, meta


def main():
    if not ARTEFATO_PATH.exists():
        raise SystemExit(f"Artefato ausente: {ARTEFATO_PATH}")

    artefato = joblib.load(ARTEFATO_PATH)
    ts_orig_utc = datetime.now(timezone.utc)

    erab, meta_erab = carregar_erab_causal(ts_orig_utc)
    if erab.empty:
        print("[SOMBRA_RIDGE] ERAB vazia; ciclo ignorado.")
        return

    chuva, meta_chuva = carregar_chuva_causal(ts_orig_utc)
    soap, meta_soap = carregar_soap_causal(ts_orig_utc)

    df = pd.DataFrame({"erab": erab})
    if not chuva.empty:
        df = df.join(chuva, how="left")
    if not soap.empty:
        df = df.join(soap, how="left")

    X = pd.DataFrame(index=df.index)

    # 1. Bloco ERAB
    X["erab_cota"] = df["erab"]
    X["erab_dz_1h"] = df["erab"] - df["erab"].shift(1)
    X["erab_dz_3h"] = df["erab"] - df["erab"].shift(3)
    X["erab_dz_6h"] = df["erab"] - df["erab"].shift(6)
    X["erab_az_1h"] = X["erab_dz_1h"] - (df["erab"].shift(1) - df["erab"].shift(2))

    # 2. Bloco Chuva Causal (se stale, permanece NaN explicito para o SimpleImputer)
    if not meta_chuva["stale"] and "chuva_oeste_1h" in df.columns:
        so = df["chuva_oeste_1h"]
        X["oeste_chuva_3h"] = so.rolling(3, min_periods=2).sum()
        X["oeste_chuva_6h"] = so.rolling(6, min_periods=4).sum()
        X["oeste_chuva_24h"] = so.rolling(24, min_periods=12).sum()
        X["oeste_lag_8h"] = so.shift(8)
        X["oeste_lag_10h"] = so.shift(10)
        X["oeste_chuva_6h_lag6h"] = so.rolling(6, min_periods=4).sum().shift(6)

    if not meta_chuva["stale"] and "chuva_norte_1h" in df.columns:
        sn = df["chuva_norte_1h"]
        X["norte_chuva_3h"] = sn.rolling(3, min_periods=2).sum()
        X["norte_chuva_6h"] = sn.rolling(6, min_periods=4).sum()
        X["norte_chuva_24h"] = sn.rolling(24, min_periods=12).sum()
        X["norte_lag_5h"] = sn.shift(5)
        X["norte_lag_7h"] = sn.shift(7)
        X["norte_chuva_6h_lag4h"] = sn.rolling(6, min_periods=4).sum().shift(4)

    if not meta_chuva["stale"] and "chuva_planicie_1h" in df.columns:
        sp = df["chuva_planicie_1h"]
        X["planicie_chuva_3h"] = sp.rolling(3, min_periods=2).sum()
        X["planicie_chuva_6h"] = sp.rolling(6, min_periods=4).sum()
        X["planicie_chuva_24h"] = sp.rolling(24, min_periods=12).sum()
        X["planicie_lag_3h"] = sp.shift(3)

    if "oeste_chuva_6h" in X.columns and "norte_chuva_6h" in X.columns:
        X["assimetria_oeste_norte_6h"] = X["oeste_chuva_6h"] - X["norte_chuva_6h"]

    # 3. Bloco SOAP Ramo Norte (se stale, permanece NaN explicito para o SimpleImputer)
    if not meta_soap["stale"] and "soap_rf_cota" in df.columns:
        rf = df["soap_rf_cota"]
        X["rf_cota_rel"] = rf
        X["rf_dz_1h"] = rf - rf.shift(1)
        X["rf_dz_3h"] = rf - rf.shift(3)
        X["rf_dz_3h_lag2h"] = (rf - rf.shift(3)).shift(2)
        X["grad_rf_erab"] = rf - df["erab"]

    if not meta_soap["stale"] and "soap_sm_cota" in df.columns:
        sm = df["soap_sm_cota"]
        X["sm_cota_rel"] = sm
        X["sm_dz_1h"] = sm - sm.shift(1)
        X["sm_dz_3h"] = sm - sm.shift(3)
        X["sm_dz_3h_lag2h"] = (sm - sm.shift(3)).shift(2)
        X["grad_sm_erab"] = sm - df["erab"]

    # Garante que todas as colunas esperadas existam (com NaN caso a fonte estivesse stale)
    todas_num = set(artefato["erab_cols"] + artefato["chuva_cols"] + artefato["soap_cols"])
    for c in todas_num:
        if c not in X.columns:
            X[c] = np.nan

    s_rf = X["rf_dz_3h"].fillna(-999)
    s_sm = X["sm_dz_3h"].fillna(-999)
    s_er = X["erab_dz_3h"].fillna(-999)
    conds = [
        (s_rf <= 2.0) & (s_sm <= 2.0) & (s_er <= 2.0),
        (s_rf >= s_sm) & (s_rf >= s_er),
        (s_sm > s_rf) & (s_sm >= s_er),
    ]
    X["regime_propagacao_nominal"] = np.select(
        conds, ["ESTAVEL_SEM_PULSO", "ALTO_NORTE_RF", "MEDIO_NORTE_SM"], default="CALHA_ERAB"
    )

    linha_atual = X.dropna(subset=["erab_cota"]).iloc[[-1]]
    ts_grade_h = linha_atual.index[0].isoformat()
    cota_orig = float(meta_erab["cota_atual_cm"])

    previsoes = {}
    for h_str, minfo in artefato["modelos"].items():
        feats = minfo["features"]
        delta_pred = float(minfo["pipeline"].predict(linha_atual[feats])[0])
        h_int = int(h_str.replace("h", ""))
        previsoes[h_str] = {
            "familia": minfo["familia"],
            "ts_alvo_utc": (ts_orig_utc + timedelta(hours=h_int)).isoformat(),
            "y_pred_delta_cm": round(delta_pred, 2),
            "cota_prevista_cm": round(cota_orig + delta_pred, 1),
            "usa_soap": h_str in ("6h", "12h"),
            "soap_imputado_por_stale": bool((h_str in ("6h", "12h")) and meta_soap["stale"]),
            "chuva_imputada_por_stale": bool(meta_chuva["stale"]),
        }

    registro = {
        "ts_execucao_utc": ts_orig_utc.isoformat(),
        "ts_grade_horaria_utc": ts_grade_h,
        "versao_modelo": artefato["versao"],
        "feature_schema_hash": artefato["feature_schema_hash"],
        "cota_origem_cm": cota_orig,
        "regime_propagacao_nominal": str(linha_atual["regime_propagacao_nominal"].iloc[0]),
        "stale_flags": {
            "stale_geral": bool(meta_erab["stale"] or meta_chuva["stale"] or meta_soap["stale"]),
            "stale_erab": meta_erab["stale"],
            "stale_chuva": meta_chuva["stale"],
            "stale_soap": meta_soap["stale"],
        },
        "fontes": {
            "erab": meta_erab,
            "chuva_3bracos": meta_chuva,
            "soap_ramo_norte": meta_soap,
        },
        "previsoes": previsoes,
    }

    with LOG_JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")

    print(
        f"[SOMBRA_RIDGE] ts={ts_orig_utc.strftime('%Y-%m-%d %H:%M:%S')}Z | "
        f"cota={cota_orig:.1f}cm | schema={artefato['feature_schema_hash']} | "
        f"stale(erab={meta_erab['stale']}, chuva={meta_chuva['stale']}, soap={meta_soap['stale']}) | "
        f"+3h={previsoes['3h']['y_pred_delta_cm']:+.2f}cm | "
        f"+6h={previsoes['6h']['y_pred_delta_cm']:+.2f}cm | "
        f"+12h={previsoes['12h']['y_pred_delta_cm']:+.2f}cm"
    )


if __name__ == "__main__":
    main()
