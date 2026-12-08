#!/usr/bin/env python3
"""
Executor em Modo Sombra — v12_reforecast_24h (24h: MSE_Ponderado + Banda_Sup_Q85 + P(>=200cm)).
NUNCA dispara alerta nem interfere no motor de produção v8_final_bacia (1h/3h/6h).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.modelo.features_reforecast_24h import FEATURE_COLUMNS, montar_vetor_inferencia_24h
from src.relatorios.postgres_db import get_postgres_connection

ARTEFATO = ROOT / "modelos" / "modelo_reforecast_24h_v12.joblib"
RAIN_CSV = ROOT / "data" / "chuva_bacia_openmeteo.csv"
LOG_SOMBRA = ROOT / "logs" / "sombra_v12_24h.jsonl"


def _obter_cotas_erab() -> tuple[pd.Timestamp, float, float, float]:
    conn = get_postgres_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT timestamp, cota_cm
            FROM leituras
            WHERE qc = 'VALIDO'
              AND cota_cm IS NOT NULL
              AND timestamp >= NOW() - INTERVAL '72 hours'
            ORDER BY timestamp ASC
            """
        )
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()

    if not rows:
        raise RuntimeError("Sem leituras VALIDO da ERAB nas últimas 72h.")

    df = pd.DataFrame(rows, columns=["timestamp", "cota_cm"])
    df["ts"] = pd.to_datetime(df["timestamp"])
    df["cota_cm"] = pd.to_numeric(df["cota_cm"], errors="coerce")
    df = df.dropna(subset=["ts", "cota_cm"]).sort_values("ts").reset_index(drop=True)

    ts_atual = pd.Timestamp(df["ts"].iloc[-1])
    cota_t = float(df["cota_cm"].iloc[-1])

    def _cota_atras(horas: int) -> float:
        alvo = ts_atual - pd.Timedelta(hours=horas)
        sub = df[(df["ts"] >= alvo - pd.Timedelta(minutes=45)) & (df["ts"] <= alvo + pd.Timedelta(minutes=45))]
        if sub.empty:
            return cota_t
        idx = (sub["ts"] - alvo).abs().idxmin()
        return float(sub.loc[idx, "cota_cm"])

    return ts_atual, cota_t, _cota_atras(24), _cota_atras(48)


def _ja_logado_nesta_hora(slot_hora: str) -> bool:
    if not LOG_SOMBRA.exists():
        return False
    try:
        with open(LOG_SOMBRA, "rb") as f:
            f.seek(0, 2)
            tam = f.tell()
            f.seek(max(0, tam - 8192))
            linhas = f.read().decode("utf-8", errors="ignore").splitlines()
        for ln in reversed(linhas[-15:]):
            ln = ln.strip()
            if not ln:
                continue
            reg = json.loads(ln)
            if reg.get("slot_origem_hora") == slot_hora:
                return True
    except Exception:
        return False
    return False


def main() -> int:
    pacote = joblib.load(ARTEFATO)
    cols_treino = list(pacote["feature_columns"])
    schema_atual = hashlib.sha256(",".join(FEATURE_COLUMNS).encode("utf-8")).hexdigest()[:16]
    if cols_treino != list(FEATURE_COLUMNS) or schema_atual != pacote["feature_schema_hash"]:
        raise RuntimeError(
            f"Falha de paridade de features: treino={pacote['feature_schema_hash']} vs atual={schema_atual}"
        )

    ts_erab, cota_t, cota_m1, cota_m2 = _obter_cotas_erab()
    slot_hora = ts_erab.floor("h").isoformat(timespec="seconds")
    if _ja_logado_nesta_hora(slot_hora):
        print(f"[SOMBRA v12_24h] Slot {slot_hora} já registrado; pulando duplicata.")
        return 0

    df_chuva = pd.read_csv(RAIN_CSV)
    df_chuva["timestamp"] = pd.to_datetime(df_chuva["timestamp"])
    df_chuva = df_chuva.set_index("timestamp").sort_index()

    X_inf = montar_vetor_inferencia_24h(
        ts_origem=ts_erab,
        cota_t=cota_t,
        cota_t_m1=cota_m1,
        cota_t_m2=cota_m2,
        df_chuva_horaria=df_chuva,
    )
    assert list(X_inf.columns) == cols_treino

    delta_mse = float(pacote["modelo_mse_ponderado"].predict(X_inf)[0])
    delta_q85 = float(max(delta_mse, pacote["modelo_banda_sup_q85"].predict(X_inf)[0]))
    prob_200 = float(pacote["classificador_ge_200cm"].predict_proba(X_inf)[0, 1])
    limiar_200 = float(pacote["limiar_alerta_prob_200cm"])

    agora = datetime.now()
    registro = {
        "timestamp": agora.isoformat(timespec="seconds"),
        "slot_origem_hora": slot_hora,
        "ts_leitura_erab": ts_erab.isoformat(timespec="seconds"),
        "modelo": pacote["model_name"],
        "model_version": pacote["model_version"],
        "feature_schema_hash": schema_atual,
        "cota_atual_cm": round(cota_t, 2),
        "cota_24h_atras_cm": round(cota_m1, 2),
        "delta_pred_24h_esperado_cm": round(delta_mse, 2),
        "cota_prev_24h_esperada_cm": round(cota_t + delta_mse, 2),
        "delta_pred_24h_q85_cm": round(delta_q85, 2),
        "cota_prev_24h_q85_cm": round(cota_t + delta_q85, 2),
        "prob_cruzamento_200cm": round(prob_200, 4),
        "limiar_prob_200cm": limiar_200,
        "sinal_sombra_ge_200cm": bool(prob_200 >= limiar_200),
        "entradas_resumo": {
            "api_7d_mm": round(float(X_inf["api_7d"].iloc[0]), 2),
            "prev_tp1_bacia_mm": round(float(X_inf["prev_tp1_bacia"].iloc[0]), 2),
            "prev_tp1_oeste_mm": round(float(X_inf["prev_tp1_oeste"].iloc[0]), 2),
            "prev_tp1_norte_mm": round(float(X_inf["prev_tp1_norte"].iloc[0]), 2),
            "prev_tp1_plan_mm": round(float(X_inf["prev_tp1_plan"].iloc[0]), 2),
        },
    }

    LOG_SOMBRA.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG_SOMBRA, "a", encoding="utf-8") as f:
        f.write(json.dumps(registro, ensure_ascii=False) + "\n")

    print(
        f"[SOMBRA v12_24h] Cota={registro['cota_atual_cm']}cm -> "
        f"Esperada24h={registro['cota_prev_24h_esperada_cm']}cm ({registro['delta_pred_24h_esperado_cm']:+.2f}cm) | "
        f"BandaSupQ85={registro['cota_prev_24h_q85_cm']}cm ({registro['delta_pred_24h_q85_cm']:+.2f}cm) | "
        f"P(>=200cm)={registro['prob_cruzamento_200cm']:.3f}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[SOMBRA v12_24h] AVISO (não bloqueante): {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(0)
