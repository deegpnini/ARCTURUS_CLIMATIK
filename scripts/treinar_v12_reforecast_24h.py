"""
Treina e salva o artefato oficial do modo sombra v12_reforecast_24h:
  modelos/modelo_reforecast_24h_v12.joblib
Usa exclusivamente a série histórica saneada (2021-2026) + previsões arquivadas reais
do Historical Forecast API, com extrator compartilhado FEATURE_COLUMNS.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.modelo.features_reforecast_24h import FEATURE_COLUMNS, construir_tabela_treino_diaria

CACHE_PARQUET = ROOT / "data" / "reforecast_bacia_2021_2026.parquet"
ANA_PARQUET = ROOT / "data" / "ana_84580000_saneada.parquet"
OUT_JOBLIB = ROOT / "modelos" / "modelo_reforecast_24h_v12.joblib"


def main() -> None:
    df_h = pd.read_parquet(CACHE_PARQUET)
    ana = pd.read_parquet(ANA_PARQUET)
    diario = construir_tabela_treino_diaria(df_h, ana["cota_oficial_cm"])

    X = diario[FEATURE_COLUMNS].copy()
    y = diario["delta_alvo_24h"].values
    cota_t = diario["cota_t"].values
    y_200 = (diario["cota_alvo_24h"].values >= 200.0).astype(int)

    w_tr = np.where((cota_t >= 130.0) | (X["prev_tp1_bacia"].values >= 20.0), 3.0, 1.0)

    m_pond = HistGradientBoostingRegressor(
        loss="squared_error",
        max_depth=3,
        min_samples_leaf=15,
        learning_rate=0.04,
        max_iter=180,
        l2_regularization=3.0,
        random_state=42,
    ).fit(X, y, sample_weight=w_tr)

    m_q85 = HistGradientBoostingRegressor(
        loss="quantile",
        quantile=0.85,
        max_depth=3,
        min_samples_leaf=12,
        learning_rate=0.04,
        max_iter=180,
        l2_regularization=3.0,
        random_state=42,
    ).fit(X, y)

    base200 = HistGradientBoostingClassifier(
        max_depth=3,
        min_samples_leaf=12,
        learning_rate=0.04,
        max_iter=150,
        l2_regularization=3.0,
        random_state=42,
    )
    c200 = CalibratedClassifierCV(base200, method="sigmoid", cv=5).fit(X, y_200)

    schema_hash = hashlib.sha256(",".join(FEATURE_COLUMNS).encode("utf-8")).hexdigest()[:16]
    pacote = {
        "model_name": "v12_reforecast_24h",
        "model_version": "v12.0_sombra_24h",
        "horizonte": "24h",
        "treinado_em": datetime.now().isoformat(timespec="seconds"),
        "janela_treino": f"{diario.index.min().date()}..{diario.index.max().date()}",
        "n_dias_treino": int(len(diario)),
        "feature_columns": list(FEATURE_COLUMNS),
        "feature_schema_hash": schema_hash,
        "limiar_alerta_prob_200cm": 0.25,
        "modelo_mse_ponderado": m_pond,
        "modelo_banda_sup_q85": m_q85,
        "classificador_ge_200cm": c200,
    }

    OUT_JOBLIB.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pacote, OUT_JOBLIB)
    print(f"[OK] Artefato salvo: {OUT_JOBLIB} | n={len(diario)} dias | schema_hash={schema_hash}")


if __name__ == "__main__":
    main()
