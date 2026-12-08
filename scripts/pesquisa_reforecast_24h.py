"""
Bancada Histórica Isolada (2021-2026) — Linha Experimental 24h / Cruzamento de Limiar.
NÃO altera produção (v8_final_bacia 1h/3h/6h permanece intocado).
"""
import json
import time
from pathlib import Path
import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import average_precision_score, brier_score_loss, mean_absolute_error, roc_auc_score
from sklearn.model_selection import GroupKFold

ROOT = Path(__file__).resolve().parents[1]
CACHE_PARQUET = ROOT / "data" / "reforecast_bacia_2021_2026.parquet"
ANA_PARQUET = ROOT / "data" / "ana_84580000_saneada.parquet"
OUT_JSON = ROOT / "resultados" / "benchmark_reforecast_24h_2021_2026.json"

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

START_DATE = "2020-12-15"  # margem de 15 dias para API_14d antes de 2021-01-01
END_DATE = "2026-02-02"


def baixar_ou_carregar_reforecast() -> pd.DataFrame:
    if CACHE_PARQUET.exists():
        df = pd.read_parquet(CACHE_PARQUET)
        if len(df) > 40000:
            print(f"[CACHE] Reforecast carregado: {CACHE_PARQUET} ({len(df)} horas)")
            return df

    print("[DOWNLOAD] Baixando Historical Forecast API (2020-12-15 -> 2026-02-02) para 8 pontos...")
    series = {}
    for idx, (nome, (lat, lon)) in enumerate(PONTOS_BACIA.items(), 1):
        url = (
            "https://historical-forecast-api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            f"&start_date={START_DATE}&end_date={END_DATE}"
            "&hourly=precipitation&timezone=America%2FSao_Paulo"
        )
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        js = r.json()
        h = js["hourly"]
        s = pd.Series(
            pd.to_numeric(h["precipitation"], errors="coerce"),
            index=pd.to_datetime(h["time"]),
            name=nome,
        )
        series[nome] = s
        print(f"  ({idx}/8) {nome}: {len(s)}h | validos={int(s.notna().sum())} | soma={s.sum():.1f}mm")
        time.sleep(0.4)

    df = pd.DataFrame(series).sort_index()
    df.to_parquet(CACHE_PARQUET)
    print(f"[SALVO] {CACHE_PARQUET} ({df.shape})")
    return df


def construir_dataset_diario(df_h: pd.DataFrame) -> pd.DataFrame:
    ana = pd.read_parquet(ANA_PARQUET)
    cota = pd.to_numeric(ana["cota_oficial_cm"], errors="coerce").dropna()
    cota.index = pd.to_datetime(cota.index).normalize()
    cota = cota[~cota.index.duplicated(keep="last")].sort_index()

    # Ramo Oeste (Orleans + Lauro Müller), Ramo Norte (Braço do Norte + São Ludgero + Grão-Pará + Rio Fortuna), Planície (Pedras Grandes + Pouso)
    df_h = df_h.fillna(0.0).copy()
    df_h["oeste"] = df_h[["lauro_muller", "orleans"]].mean(axis=1)
    df_h["norte"] = df_h[["braco_norte", "sao_ludgero", "grao_para", "rio_fortuna"]].mean(axis=1)
    df_h["planicie"] = df_h[["pedras_grandes", "pouso"]].mean(axis=1)
    df_h["bacia_media"] = df_h[list(PONTOS_BACIA.keys())].mean(axis=1)
    df_h["bacia_max_pt"] = df_h[list(PONTOS_BACIA.keys())].max(axis=1)

    diario = pd.DataFrame(index=pd.date_range("2021-01-01", "2026-01-31", freq="D"))
    diario["cota_t"] = cota.reindex(diario.index)
    diario["cota_t_m1"] = cota.shift(1).reindex(diario.index)
    diario["cota_t_m2"] = cota.shift(2).reindex(diario.index)
    diario["delta_cota_1d"] = diario["cota_t"] - diario["cota_t_m1"]
    diario["delta_cota_2d"] = diario["cota_t"] - diario["cota_t_m2"]
    diario["cota_alvo_24h"] = cota.shift(-1).reindex(diario.index)
    diario["delta_alvo_24h"] = diario["cota_alvo_24h"] - diario["cota_t"]

    # Chuva observada/arquivada até fim do dia t e previsão arquivada para o dia t+1 (sem leakage)
    chuva_d_bacia = df_h["bacia_media"].resample("D").sum()
    chuva_d_oeste = df_h["oeste"].resample("D").sum()
    chuva_d_norte = df_h["norte"].resample("D").sum()
    chuva_d_plan = df_h["planicie"].resample("D").sum()
    chuva_d_max_pt = df_h["bacia_max_pt"].resample("D").sum()
    pico_1h_d = df_h["bacia_max_pt"].resample("D").max()
    pico_6h_d = df_h["bacia_max_pt"].rolling(6).sum().resample("D").max()

    # Antecedente até dia t (inclusive)
    diario["chuva_t_bacia"] = chuva_d_bacia.reindex(diario.index)
    diario["chuva_t_oeste"] = chuva_d_oeste.reindex(diario.index)
    diario["chuva_t_norte"] = chuva_d_norte.reindex(diario.index)
    diario["chuva_t_plan"] = chuva_d_plan.reindex(diario.index)
    diario["chuva_t_pico_6h"] = pico_6h_d.reindex(diario.index)

    for k in (3, 7, 14):
        w = np.array([0.85 ** i for i in range(k)][::-1])
        api = chuva_d_bacia.rolling(k).apply(lambda x: float(np.dot(x, w)), raw=True)
        diario[f"api_{k}d"] = api.reindex(diario.index)

    # Previsão arquivada para o dia alvo t+1 (conhecida na emissão do boletim de 24h)
    diario["prev_tp1_bacia"] = chuva_d_bacia.shift(-1).reindex(diario.index)
    diario["prev_tp1_oeste"] = chuva_d_oeste.shift(-1).reindex(diario.index)
    diario["prev_tp1_norte"] = chuva_d_norte.shift(-1).reindex(diario.index)
    diario["prev_tp1_plan"] = chuva_d_plan.shift(-1).reindex(diario.index)
    diario["prev_tp1_max_pt"] = chuva_d_max_pt.shift(-1).reindex(diario.index)
    diario["prev_tp1_pico_1h"] = pico_1h_d.shift(-1).reindex(diario.index)
    diario["prev_tp1_pico_6h"] = pico_6h_d.shift(-1).reindex(diario.index)

    # Interação física solo úmido x chuva prevista
    diario["inter_api7_prev_bacia"] = diario["api_7d"] * diario["prev_tp1_bacia"]
    diario["inter_cota_prev_oeste_norte"] = (diario["cota_t"] / 100.0) * (
        diario["prev_tp1_oeste"] + diario["prev_tp1_norte"]
    )

    diario = diario.dropna(subset=["cota_t", "cota_t_m1", "cota_alvo_24h", "prev_tp1_bacia"]).copy()

    # Agrupamento por episódio hidrológico (blocos contínuos com cota >= 145 cm, separados por >= 3 dias)
    ativo = (diario["cota_t"] >= 145.0) | (diario["cota_alvo_24h"] >= 145.0)
    ep_id = np.zeros(len(diario), dtype=int)
    cur_ep = 0
    gap = 99
    for i, flag in enumerate(ativo.values):
        if flag:
            if gap >= 3:
                cur_ep += 1
            ep_id[i] = cur_ep
            gap = 0
        else:
            gap += 1
            ep_id[i] = 0
    diario["episodio_id"] = ep_id
    return diario


def avaliar(diario: pd.DataFrame) -> dict:
    features = [
        "cota_t", "cota_t_m1", "cota_t_m2", "delta_cota_1d", "delta_cota_2d",
        "chuva_t_bacia", "chuva_t_oeste", "chuva_t_norte", "chuva_t_plan", "chuva_t_pico_6h",
        "api_3d", "api_7d", "api_14d",
        "prev_tp1_bacia", "prev_tp1_oeste", "prev_tp1_norte", "prev_tp1_plan",
        "prev_tp1_max_pt", "prev_tp1_pico_1h", "prev_tp1_pico_6h",
        "inter_api7_prev_bacia", "inter_cota_prev_oeste_norte",
    ]
    X = diario[features].fillna(0.0)
    y_delta = diario["delta_alvo_24h"].values
    cota_t = diario["cota_t"].values
    cota_alvo = diario["cota_alvo_24h"].values

    # Grupos: cada episódio hidrológico é um grupo; dias secos agrupados por trimestre
    grupos = np.where(
        diario["episodio_id"].values > 0,
        "EP_" + diario["episodio_id"].astype(str),
        "SECO_" + diario.index.to_period("Q").astype(str),
    )

    gkf = GroupKFold(n_splits=6)
    oof_q50 = np.zeros(len(diario))
    oof_q85 = np.zeros(len(diario))
    oof_p200 = np.zeros(len(diario))
    oof_p300 = np.zeros(len(diario))

    y_200 = (cota_alvo >= 200.0).astype(int)
    y_300 = (cota_alvo >= 300.0).astype(int)

    for tr, va in gkf.split(X, y_delta, grupos):
        m50 = HistGradientBoostingRegressor(
            loss="quantile", quantile=0.50, max_depth=3, min_samples_leaf=15,
            learning_rate=0.04, max_iter=180, l2_regularization=5.0, random_state=42
        )
        m85 = HistGradientBoostingRegressor(
            loss="quantile", quantile=0.85, max_depth=3, min_samples_leaf=15,
            learning_rate=0.04, max_iter=180, l2_regularization=5.0, random_state=42
        )
        c200 = HistGradientBoostingClassifier(
            max_depth=3, min_samples_leaf=15, learning_rate=0.04, max_iter=160,
            l2_regularization=5.0, random_state=42
        )
        c300 = HistGradientBoostingClassifier(
            max_depth=3, min_samples_leaf=12, learning_rate=0.04, max_iter=160,
            l2_regularization=5.0, random_state=42
        )
        m50.fit(X.iloc[tr], y_delta[tr])
        m85.fit(X.iloc[tr], y_delta[tr])
        c200.fit(X.iloc[tr], y_200[tr])
        c300.fit(X.iloc[tr], y_300[tr])

        oof_q50[va] = m50.predict(X.iloc[va])
        oof_q85[va] = np.maximum(oof_q50[va], m85.predict(X.iloc[va]))
        oof_p200[va] = c200.predict_proba(X.iloc[va])[:, 1]
        oof_p300[va] = c300.predict_proba(X.iloc[va])[:, 1]

    # Segmentação por fase hidrológica
    subida = y_delta >= 30.0
    recessao = (cota_t >= 145.0) & (y_delta <= -20.0)
    cheia_alvo = cota_alvo >= 200.0

    def metricas_reg(mask):
        return {
            "n": int(mask.sum()),
            "mae_persistencia_cm": round(float(mean_absolute_error(y_delta[mask], np.zeros(mask.sum()))), 2),
            "mae_reforecast_q50_cm": round(float(mean_absolute_error(y_delta[mask], oof_q50[mask])), 2),
            "vies_persistencia_cm": round(float(np.mean(-y_delta[mask])), 2),
            "vies_reforecast_q50_cm": round(float(np.mean(oof_q50[mask] - y_delta[mask])), 2),
            "vies_reforecast_q85_cm": round(float(np.mean(oof_q85[mask] - y_delta[mask])), 2),
            "cobertura_q85_pct": round(float(np.mean(y_delta[mask] <= oof_q85[mask]) * 100.0), 1),
        }

    # Split temporal estrito: Treino <= 2023-12-31 | Teste Cego 2024-01-01..2026-01-31
    tr_t = diario.index <= "2023-12-31"
    te_t = diario.index >= "2024-01-01"
    m50_t = HistGradientBoostingRegressor(
        loss="quantile", quantile=0.50, max_depth=3, min_samples_leaf=15,
        learning_rate=0.04, max_iter=180, l2_regularization=5.0, random_state=42
    ).fit(X[tr_t], y_delta[tr_t])
    pred_te_t = m50_t.predict(X[te_t])
    sub_te = te_t & subida

    res = {
        "amostra": {
            "dias_validos": int(len(diario)),
            "inicio": str(diario.index.min().date()),
            "fim": str(diario.index.max().date()),
            "dias_cota_alvo_ge_200": int(y_200.sum()),
            "dias_cota_alvo_ge_300": int(y_300.sum()),
            "dias_subida_ge_30cm": int(subida.sum()),
        },
        "loeo_groupkfold": {
            "geral": metricas_reg(np.ones(len(diario), dtype=bool)),
            "subida_ge_30cm": metricas_reg(subida),
            "recessao_le_m20cm": metricas_reg(recessao),
            "alvo_ge_200cm": metricas_reg(cheia_alvo),
        },
        "classificacao_limiar_loeo": {
            "ge_200cm": {
                "positivos": int(y_200.sum()),
                "roc_auc": round(float(roc_auc_score(y_200, oof_p200)), 4),
                "pr_auc": round(float(average_precision_score(y_200, oof_p200)), 4),
                "brier": round(float(brier_score_loss(y_200, oof_p200)), 4),
            },
            "ge_300cm": {
                "positivos": int(y_300.sum()),
                "roc_auc": round(float(roc_auc_score(y_300, oof_p300)), 4),
                "pr_auc": round(float(average_precision_score(y_300, oof_p300)), 4),
                "brier": round(float(brier_score_loss(y_300, oof_p300)), 4),
            },
        },
        "split_temporal_2024_2026": {
            "n_treino_2021_2023": int(tr_t.sum()),
            "n_teste_2024_2026": int(te_t.sum()),
            "mae_geral_persistencia_cm": round(float(mean_absolute_error(y_delta[te_t], np.zeros(te_t.sum()))), 2),
            "mae_geral_reforecast_cm": round(float(mean_absolute_error(y_delta[te_t], pred_te_t)), 2),
            "subida_2024_2026_n": int(sub_te.sum()),
            "mae_subida_persistencia_cm": round(float(mean_absolute_error(y_delta[sub_te], np.zeros(sub_te.sum()))), 2),
            "mae_subida_reforecast_cm": round(float(mean_absolute_error(y_delta[sub_te], m50_t.predict(X[sub_te]))), 2),
        },
    }
    return res


if __name__ == "__main__":
    df_h = baixar_ou_carregar_reforecast()
    diario = construir_dataset_diario(df_h)
    res = avaliar(diario)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=2, ensure_ascii=False))
