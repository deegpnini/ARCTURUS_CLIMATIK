"""
Extrator compartilhado de features para o modelo experimental v12_reforecast_24h.
Garante paridade exata (nomes, unidades e ordem) entre treino histórico e inferência ao vivo.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

PONTOS_BACIA = {
    "lauro_muller": (-28.39, -49.40),
    "orleans": (-28.36, -49.29),
    "grao_para": (-28.18, -49.22),
    "braco_norte": (-28.27, -49.16),
    "sao_ludgero": (-28.33, -49.18),
    "rio_fortuna": (-28.13, -49.10),
    "pedras_grandes": (-28.44, -49.19),
    "pouso": (-28.48, -49.01),
}

FEATURE_COLUMNS = [
    "cota_t",
    "cota_t_m1",
    "cota_t_m2",
    "delta_cota_1d",
    "delta_cota_2d",
    "chuva_t_bacia",
    "chuva_t_oeste",
    "chuva_t_norte",
    "chuva_t_plan",
    "chuva_t_pico_6h",
    "api_3d",
    "api_7d",
    "api_14d",
    "prev_tp1_bacia",
    "prev_tp1_oeste",
    "prev_tp1_norte",
    "prev_tp1_plan",
    "prev_tp1_max_pt",
    "prev_tp1_pico_1h",
    "prev_tp1_pico_6h",
    "inter_api7_prev_bacia",
    "inter_cota_prev_oeste_norte",
]


def _preparar_grade_horaria(df_h: pd.DataFrame) -> pd.DataFrame:
    cols = list(PONTOS_BACIA.keys())
    out = df_h[cols].fillna(0.0).copy()
    out["oeste"] = out[["lauro_muller", "orleans"]].mean(axis=1)
    out["norte"] = out[["braco_norte", "sao_ludgero", "grao_para", "rio_fortuna"]].mean(axis=1)
    out["planicie"] = out[["pedras_grandes", "pouso"]].mean(axis=1)
    out["bacia_media"] = out[cols].mean(axis=1)
    out["bacia_max_pt"] = out[cols].max(axis=1)
    return out


def construir_tabela_treino_diaria(df_h: pd.DataFrame, cota_diaria: pd.Series) -> pd.DataFrame:
    """Constrói matriz diária histórica (2021-2026) usando estritamente FEATURE_COLUMNS."""
    h = _preparar_grade_horaria(df_h)
    cota = pd.to_numeric(cota_diaria, errors="coerce").dropna()
    cota.index = pd.to_datetime(cota.index).normalize()
    cota = cota[~cota.index.duplicated(keep="last")].sort_index()

    diario = pd.DataFrame(index=pd.date_range("2021-01-01", "2026-01-31", freq="D"))
    diario["cota_t"] = cota.reindex(diario.index)
    diario["cota_t_m1"] = cota.shift(1).reindex(diario.index)
    diario["cota_t_m2"] = cota.shift(2).reindex(diario.index)
    diario["delta_cota_1d"] = diario["cota_t"] - diario["cota_t_m1"]
    diario["delta_cota_2d"] = diario["cota_t"] - diario["cota_t_m2"]
    diario["cota_alvo_24h"] = cota.shift(-1).reindex(diario.index)
    diario["delta_alvo_24h"] = diario["cota_alvo_24h"] - diario["cota_t"]

    chuva_d_bacia = h["bacia_media"].resample("D").sum()
    chuva_d_oeste = h["oeste"].resample("D").sum()
    chuva_d_norte = h["norte"].resample("D").sum()
    chuva_d_plan = h["planicie"].resample("D").sum()
    chuva_d_max_pt = h["bacia_max_pt"].resample("D").sum()
    pico_1h_d = h["bacia_max_pt"].resample("D").max()
    pico_6h_d = h["bacia_max_pt"].rolling(6).sum().resample("D").max()

    diario["chuva_t_bacia"] = chuva_d_bacia.reindex(diario.index)
    diario["chuva_t_oeste"] = chuva_d_oeste.reindex(diario.index)
    diario["chuva_t_norte"] = chuva_d_norte.reindex(diario.index)
    diario["chuva_t_plan"] = chuva_d_plan.reindex(diario.index)
    diario["chuva_t_pico_6h"] = pico_6h_d.reindex(diario.index)

    for k in (3, 7, 14):
        w = np.array([0.85 ** i for i in range(k)][::-1])
        api = chuva_d_bacia.rolling(k).apply(lambda x: float(np.dot(x, w)), raw=True)
        diario[f"api_{k}d"] = api.reindex(diario.index)

    diario["prev_tp1_bacia"] = chuva_d_bacia.shift(-1).reindex(diario.index)
    diario["prev_tp1_oeste"] = chuva_d_oeste.shift(-1).reindex(diario.index)
    diario["prev_tp1_norte"] = chuva_d_norte.shift(-1).reindex(diario.index)
    diario["prev_tp1_plan"] = chuva_d_plan.shift(-1).reindex(diario.index)
    diario["prev_tp1_max_pt"] = chuva_d_max_pt.shift(-1).reindex(diario.index)
    diario["prev_tp1_pico_1h"] = pico_1h_d.shift(-1).reindex(diario.index)
    diario["prev_tp1_pico_6h"] = pico_6h_d.shift(-1).reindex(diario.index)

    diario["inter_api7_prev_bacia"] = diario["api_7d"] * diario["prev_tp1_bacia"]
    diario["inter_cota_prev_oeste_norte"] = (diario["cota_t"] / 100.0) * (
        diario["prev_tp1_oeste"] + diario["prev_tp1_norte"]
    )

    diario = diario.dropna(subset=["cota_t", "cota_t_m1", "cota_alvo_24h", "prev_tp1_bacia"]).copy()
    diario[FEATURE_COLUMNS] = diario[FEATURE_COLUMNS].fillna(0.0)
    return diario


def montar_vetor_inferencia_24h(
    ts_origem: pd.Timestamp,
    cota_t: float,
    cota_t_m1: float,
    cota_t_m2: float,
    df_chuva_horaria: pd.DataFrame,
) -> pd.DataFrame:
    """
    Monta linha única de inferência em t_0 com exatamente FEATURE_COLUMNS:
      - Passado (últimas 24h e últimos 14 dias): estritamente index <= ts_origem
      - Futuro (+1h a +24h): estritamente ts_origem < index <= ts_origem + 24h
    """
    h = _preparar_grade_horaria(df_chuva_horaria).sort_index()
    ts_ref = pd.Timestamp(ts_origem).floor("h")

    # Últimas 24h observadas/arquivadas até ts_ref (inclusive)
    jan_24h = h.loc[ts_ref - pd.Timedelta(hours=23) : ts_ref]
    # Próximas 24h previstas (ts_ref + 1h até ts_ref + 24h)
    jan_prev = h.loc[ts_ref + pd.Timedelta(hours=1) : ts_ref + pd.Timedelta(hours=24)]

    # Acumulados diários passados (blocos de 24h terminando em ts_ref) para API_3d, API_7d, API_14d
    blocos_24h = []
    for d in range(13, -1, -1):
        fim_b = ts_ref - pd.Timedelta(hours=24 * d)
        ini_b = fim_b - pd.Timedelta(hours=23)
        sub_b = h.loc[ini_b:fim_b, "bacia_media"]
        blocos_24h.append(float(sub_b.sum()) if len(sub_b) > 0 else 0.0)
    arr_d = np.array(blocos_24h, dtype=float)

    def _api(k: int) -> float:
        w = np.array([0.85 ** i for i in range(k)][::-1])
        return float(np.dot(arr_d[-k:], w))

    api_3d = _api(3)
    api_7d = _api(7)
    api_14d = _api(14)

    prev_bacia = float(jan_prev["bacia_media"].sum()) if len(jan_prev) > 0 else 0.0
    prev_oeste = float(jan_prev["oeste"].sum()) if len(jan_prev) > 0 else 0.0
    prev_norte = float(jan_prev["norte"].sum()) if len(jan_prev) > 0 else 0.0
    prev_plan = float(jan_prev["planicie"].sum()) if len(jan_prev) > 0 else 0.0
    prev_max_pt = float(jan_prev[list(PONTOS_BACIA.keys())].sum().max()) if len(jan_prev) > 0 else 0.0
    prev_pico_1h = float(jan_prev["bacia_max_pt"].max()) if len(jan_prev) > 0 else 0.0
    prev_pico_6h = (
        float(jan_prev["bacia_max_pt"].rolling(6, min_periods=1).sum().max())
        if len(jan_prev) > 0
        else 0.0
    )

    row = {
        "cota_t": float(cota_t),
        "cota_t_m1": float(cota_t_m1),
        "cota_t_m2": float(cota_t_m2),
        "delta_cota_1d": float(cota_t - cota_t_m1),
        "delta_cota_2d": float(cota_t - cota_t_m2),
        "chuva_t_bacia": float(jan_24h["bacia_media"].sum()) if len(jan_24h) > 0 else 0.0,
        "chuva_t_oeste": float(jan_24h["oeste"].sum()) if len(jan_24h) > 0 else 0.0,
        "chuva_t_norte": float(jan_24h["norte"].sum()) if len(jan_24h) > 0 else 0.0,
        "chuva_t_plan": float(jan_24h["planicie"].sum()) if len(jan_24h) > 0 else 0.0,
        "chuva_t_pico_6h": (
            float(jan_24h["bacia_max_pt"].rolling(6, min_periods=1).sum().max())
            if len(jan_24h) > 0
            else 0.0
        ),
        "api_3d": api_3d,
        "api_7d": api_7d,
        "api_14d": api_14d,
        "prev_tp1_bacia": prev_bacia,
        "prev_tp1_oeste": prev_oeste,
        "prev_tp1_norte": prev_norte,
        "prev_tp1_plan": prev_plan,
        "prev_tp1_max_pt": prev_max_pt,
        "prev_tp1_pico_1h": prev_pico_1h,
        "prev_tp1_pico_6h": prev_pico_6h,
        "inter_api7_prev_bacia": float(api_7d * prev_bacia),
        "inter_cota_prev_oeste_norte": float((cota_t / 100.0) * (prev_oeste + prev_norte)),
    }
    return pd.DataFrame([row], columns=FEATURE_COLUMNS)
