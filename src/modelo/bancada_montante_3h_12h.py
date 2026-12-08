#!/usr/bin/env python3
"""
Bancada Experimental Isolada (3h, 6h, 12h):
Compara lado a lado:
  1. Persistencia (delta = 0)
  2. Ridge_ERAB (apenas dinamica local da ERAB <= t0)
  3. Ridge_ERAB_Chuva3B (ERAB + Chuva Causal dos 3 Bracos <= t0)
  4. Ridge_ERAB_Chuva3B_MontanteSOAP (ERAB + Chuva 3 Bracos + Telemetria Ramo Norte 84536000/84538500 <= t0)

- Causalidade estrita (nenhuma variavel > t0 na matriz de entrada).
- TimeSeriesSplit(n_splits=4, gap=h) com purga temporal de h horas.
- Nao altera v8_final_bacia nem v12_reforecast_24h.
"""
import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import psycopg2
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

BASE = Path(__file__).resolve().parents[2]
DIR_SOAP = BASE / "data" / "ana_telemetrica_soap"
PARQUET_SOAP = DIR_SOAP / "montante_ramo_norte_1h.parquet"
RAIN_CSV = BASE / "data" / "chuva_bacia_openmeteo.csv"
DIR_OUT = BASE / "resultados"
DIR_OUT.mkdir(parents=True, exist_ok=True)

COLS_OESTE = ["lauro_muller", "orleans", "pedras_grandes"]
COLS_NORTE = ["braco_norte", "sao_ludgero", "grao_para", "rio_fortuna"]
COLS_PLANICIE = ["pouso"]


def carregar_erab_1h() -> pd.Series:
    dsn = os.getenv("ARCTURUS_DB_DSN", "dbname=arcturus")
    with psycopg2.connect(dsn) as conn:
        df = pd.read_sql(
            """
            SELECT timestamp AS ts, cota_cm
            FROM leituras
            WHERE qc = 'VALIDO' AND cota_cm IS NOT NULL
            ORDER BY timestamp ASC
            """,
            conn,
        )
    df["ts"] = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    df = df.dropna(subset=["ts"]).drop_duplicates("ts").set_index("ts").sort_index()
    return pd.to_numeric(df["cota_cm"], errors="coerce").resample("1h").last()


def carregar_chuva_3bracos_1h() -> pd.DataFrame:
    if not RAIN_CSV.exists():
        return pd.DataFrame()
    df = pd.read_csv(RAIN_CSV, index_col=0, parse_dates=True)
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df.loc[~df.index.isna()].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df_1h = df.resample("1h").mean()

    out = pd.DataFrame(index=df_1h.index)
    for nome, cols in [("oeste", COLS_OESTE), ("norte", COLS_NORTE), ("planicie", COLS_PLANICIE)]:
        presentes = [c for c in cols if c in df_1h.columns]
        if presentes:
            out[f"chuva_{nome}_1h"] = pd.to_numeric(df_1h[presentes].mean(axis=1), errors="coerce")
    return out


def carregar_montante_soap_1h() -> pd.DataFrame:
    if PARQUET_SOAP.exists():
        df = pd.read_parquet(PARQUET_SOAP)
        if not isinstance(df.index, pd.DatetimeIndex):
            col_ts = next((c for c in df.columns if c.lower() in ("ts", "timestamp", "datahora")), None)
            if col_ts:
                df = df.set_index(col_ts)
        df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
        df = df.loc[~df.index.isna()].sort_index()
        df = df[~df.index.duplicated(keep="last")].resample("1h").last()

        out = pd.DataFrame(index=df.index)
        col_rf = next((c for c in df.columns if "84536000" in c or "rf" in c.lower()), None)
        col_sm = next((c for c in df.columns if "84538500" in c or "sm" in c.lower()), None)
        if col_rf:
            s_rf = pd.to_numeric(df[col_rf], errors="coerce")
            if s_rf.dropna().median() > 2000:
                s_rf = s_rf - float(s_rf.dropna().iloc[:48].median())
            out["soap_rf_cota"] = s_rf
        if col_sm:
            s_sm = pd.to_numeric(df[col_sm], errors="coerce")
            if s_sm.dropna().median() > 2000:
                s_sm = s_sm - float(s_sm.dropna().iloc[:48].median())
            out["soap_sm_cota"] = s_sm
        return out

    # Fallback para CSVs individuais em data/ana_telemetrica_soap/
    out = pd.DataFrame()
    for cod, pref in [("84536000", "soap_rf_cota"), ("84538500", "soap_sm_cota")]:
        arq = DIR_SOAP / f"{cod}.csv"
        if not arq.exists():
            continue
        d = pd.read_csv(arq)
        col_ts = next((c for c in d.columns if c.lower() in ("datahora", "ts", "timestamp")), None)
        col_v = next((c for c in d.columns if c.lower() in ("cota_relativa_cm", "cota_cm", "nivel (m)", "cota")), None)
        if not col_ts or not col_v:
            continue
        tmp = pd.DataFrame({
            "ts": pd.to_datetime(d[col_ts], utc=True, errors="coerce"),
            "v": pd.to_numeric(d[col_v], errors="coerce"),
        }).dropna().drop_duplicates("ts").set_index("ts").sort_index()
        s = tmp["v"].resample("1h").last()
        if s.dropna().median() > 2000:
            s = s - float(s.dropna().iloc[:48].median())
        out = out.join(s.rename(pref), how="outer") if not out.empty else s.to_frame(pref)
    return out


def montar_dataset_horarios() -> tuple[pd.DataFrame, list[str], list[str], list[str], list[str]]:
    erab = carregar_erab_1h()
    chuva = carregar_chuva_3bracos_1h()
    soap = carregar_montante_soap_1h()

    df = pd.DataFrame({"erab": erab})
    if not chuva.empty:
        df = df.join(chuva, how="left")
    if not soap.empty:
        df = df.join(soap, how="left")

    X = pd.DataFrame(index=df.index)

    # 1. Bloco ERAB (<= t0)
    X["erab_cota"] = df["erab"]
    X["erab_dz_1h"] = df["erab"] - df["erab"].shift(1)
    X["erab_dz_3h"] = df["erab"] - df["erab"].shift(3)
    X["erab_dz_6h"] = df["erab"] - df["erab"].shift(6)
    X["erab_az_1h"] = X["erab_dz_1h"] - (df["erab"].shift(1) - df["erab"].shift(2))

    # 2. Bloco Chuva Causal 3 Bracos (<= t0)
    if "chuva_oeste_1h" in df.columns:
        so = df["chuva_oeste_1h"]
        X["oeste_chuva_3h"] = so.rolling(3, min_periods=2).sum()
        X["oeste_chuva_6h"] = so.rolling(6, min_periods=4).sum()
        X["oeste_chuva_24h"] = so.rolling(24, min_periods=12).sum()
        X["oeste_lag_8h"] = so.shift(8)
        X["oeste_lag_10h"] = so.shift(10)
        X["oeste_chuva_6h_lag6h"] = so.rolling(6, min_periods=4).sum().shift(6)

    if "chuva_norte_1h" in df.columns:
        sn = df["chuva_norte_1h"]
        X["norte_chuva_3h"] = sn.rolling(3, min_periods=2).sum()
        X["norte_chuva_6h"] = sn.rolling(6, min_periods=4).sum()
        X["norte_chuva_24h"] = sn.rolling(24, min_periods=12).sum()
        X["norte_lag_5h"] = sn.shift(5)
        X["norte_lag_7h"] = sn.shift(7)
        X["norte_chuva_6h_lag4h"] = sn.rolling(6, min_periods=4).sum().shift(4)

    if "chuva_planicie_1h" in df.columns:
        sp = df["chuva_planicie_1h"]
        X["planicie_chuva_3h"] = sp.rolling(3, min_periods=2).sum()
        X["planicie_chuva_6h"] = sp.rolling(6, min_periods=4).sum()
        X["planicie_chuva_24h"] = sp.rolling(24, min_periods=12).sum()
        X["planicie_lag_3h"] = sp.shift(3)

    if "oeste_chuva_6h" in X.columns and "norte_chuva_6h" in X.columns:
        X["assimetria_oeste_norte_6h"] = X["oeste_chuva_6h"] - X["norte_chuva_6h"]

    # 3. Bloco Telemetria SOAP Ramo Norte (84536000 + 84538500, <= t0)
    if "soap_rf_cota" in df.columns:
        rf = df["soap_rf_cota"]
        X["rf_cota_rel"] = rf
        X["rf_dz_1h"] = rf - rf.shift(1)
        X["rf_dz_3h"] = rf - rf.shift(3)
        X["rf_dz_3h_lag2h"] = (rf - rf.shift(3)).shift(2)
        X["grad_rf_erab"] = rf - df["erab"]

    if "soap_sm_cota" in df.columns:
        sm = df["soap_sm_cota"]
        X["sm_cota_rel"] = sm
        X["sm_dz_1h"] = sm - sm.shift(1)
        X["sm_dz_3h"] = sm - sm.shift(3)
        X["sm_dz_3h_lag2h"] = (sm - sm.shift(3)).shift(2)
        X["grad_sm_erab"] = sm - df["erab"]

    # Regime nominal de propagacao (sem ordem falsa)
    s_rf = X["rf_dz_3h"].fillna(-999) if "rf_dz_3h" in X.columns else pd.Series(-999, index=X.index)
    s_sm = X["sm_dz_3h"].fillna(-999) if "sm_dz_3h" in X.columns else pd.Series(-999, index=X.index)
    s_er = X["erab_dz_3h"].fillna(-999)
    conds = [
        (s_rf <= 2.0) & (s_sm <= 2.0) & (s_er <= 2.0),
        (s_rf >= s_sm) & (s_rf >= s_er),
        (s_sm > s_rf) & (s_sm >= s_er),
    ]
    X["regime_propagacao_nominal"] = np.select(
        conds, ["ESTAVEL_SEM_PULSO", "ALTO_NORTE_RF", "MEDIO_NORTE_SM"], default="CALHA_ERAB"
    )

    for h in (3, 6, 12):
        X[f"y_delta_{h}h"] = df["erab"].shift(-h) - df["erab"]

    erab_cols = [c for c in ["erab_cota", "erab_dz_1h", "erab_dz_3h", "erab_dz_6h", "erab_az_1h"] if c in X.columns and X[c].notna().any()]
    soap_cols = [
        c for c in ["rf_cota_rel", "rf_dz_1h", "rf_dz_3h", "rf_dz_3h_lag2h", "grad_rf_erab",
                    "sm_cota_rel", "sm_dz_1h", "sm_dz_3h", "sm_dz_3h_lag2h", "grad_sm_erab"]
        if c in X.columns and X[c].notna().any()
    ]
    chuva_cols = [
        c for c in X.columns
        if c not in erab_cols and c not in soap_cols and not c.startswith("y_delta_") and c != "regime_propagacao_nominal" and X[c].notna().any()
    ]
    cat_cols = ["regime_propagacao_nominal"]
    return X, erab_cols, chuva_cols, soap_cols, cat_cols


def criar_pipeline_ridge(num_cols: list[str], cat_cols: list[str], alpha: float) -> Pipeline:
    num_pipe = Pipeline([
        ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
        ("scaler", StandardScaler()),
    ])
    cat_pipe = Pipeline([
        ("imputer", SimpleImputer(strategy="most_frequent")),
        ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
    ])
    pre = ColumnTransformer(
        transformers=[
            ("num", num_pipe, num_cols),
            ("cat", cat_pipe, cat_cols),
        ],
        remainder="drop",
    )
    return Pipeline([("preprocessamento", pre), ("modelo", Ridge(alpha=alpha, random_state=42))])


def executar_avaliacao():
    X, erab_cols, chuva_cols, soap_cols, cat_cols = montar_dataset_horarios()
    feats_erab = erab_cols + cat_cols
    feats_chuva = erab_cols + chuva_cols + cat_cols
    feats_full = erab_cols + chuva_cols + soap_cols + cat_cols

    print(f"\nBlocos ativos -> ERAB: {len(erab_cols)} | Chuva3B: {len(chuva_cols)} | MontanteSOAP: {len(soap_cols)} | Cat: {len(cat_cols)}")
    if soap_cols:
        print(f"Features MontanteSOAP: {soap_cols}")

    resumo = {
        "n_horas_totais": int(len(X)),
        "features_erab": erab_cols,
        "features_chuva_causal": chuva_cols,
        "features_montante_soap": soap_cols,
        "horizontes": {},
    }

    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.7), dpi=130)

    for idx_ax, h in enumerate((3, 6, 12)):
        alvo = f"y_delta_{h}h"
        sub = X.dropna(subset=["erab_cota", alvo]).copy()
        n = len(sub)
        print(f"\n=== HORIZONTE +{h}h | n_horas_validas={n} ({sub.index.min()} -> {sub.index.max()}) ===")

        tscv = TimeSeriesSplit(n_splits=4, gap=h)
        preds_oof = {
            "Persistencia": [],
            "Ridge_ERAB": [],
            "Ridge_ERAB_Chuva3B": [],
            "Ridge_ERAB_Chuva3B_SOAP": [],
        }
        y_oof, dz1_oof = [], []

        for tr_idx, va_idx in tscv.split(sub):
            tr, va = sub.iloc[tr_idx], sub.iloc[va_idx]
            y_tr, y_va = tr[alvo].values, va[alvo].values
            y_oof.extend(y_va)
            dz1_oof.extend(va["erab_dz_1h"].fillna(0).values)
            preds_oof["Persistencia"].extend(np.zeros_like(y_va))

            for m_nome, num_f, alp in [
                ("Ridge_ERAB", erab_cols, 25.0),
                ("Ridge_ERAB_Chuva3B", erab_cols + chuva_cols, 35.0),
                ("Ridge_ERAB_Chuva3B_SOAP", erab_cols + chuva_cols + soap_cols, 45.0),
            ]:
                pipe = criar_pipeline_ridge(num_f, cat_cols, alpha=alp)
                pipe.fit(tr[num_f + cat_cols], y_tr)
                preds_oof[m_nome].extend(pipe.predict(va[num_f + cat_cols]))

        y_oof = np.array(y_oof)
        mask_sub = np.array(dz1_oof) > 5.0
        res_h = {}

        for m_nome, p_list in preds_oof.items():
            p_arr = np.array(p_list)
            mae = float(mean_absolute_error(y_oof, p_arr))
            rmse = float(root_mean_squared_error(y_oof, p_arr))
            if mask_sub.sum() > 0:
                mae_sub = float(mean_absolute_error(y_oof[mask_sub], p_arr[mask_sub]))
                vies_sub = float(np.mean(p_arr[mask_sub] - y_oof[mask_sub]))
            else:
                mae_sub, vies_sub = float("nan"), float("nan")

            res_h[m_nome] = {
                "mae_cm": round(mae, 2),
                "rmse_cm": round(rmse, 2),
                "mae_subida_cm": round(mae_sub, 2),
                "vies_subida_cm": round(vies_sub, 2),
                "n_subida": int(mask_sub.sum()),
            }
            print(
                f"  {m_nome:<24} | MAE={mae:6.2f} cm | RMSE={rmse:6.2f} cm | "
                f"Subida(n={int(mask_sub.sum())}): MAE={mae_sub:6.2f} cm | Vies={vies_sub:+6.2f} cm"
            )

        pipe_full = criar_pipeline_ridge(erab_cols + chuva_cols + soap_cols, cat_cols, alpha=45.0)
        pipe_full.fit(sub[feats_full], sub[alvo].values)
        feat_names = pipe_full.named_steps["preprocessamento"].get_feature_names_out()
        coefs = pipe_full.named_steps["modelo"].coef_
        pares_coef = sorted(
            [(n.replace("num__", "").replace("cat__", ""), round(float(w), 3)) for n, w in zip(feat_names, coefs)],
            key=lambda x: abs(x[1]),
            reverse=True,
        )
        res_h["ridge_full_top10_coefs"] = dict(pares_coef[:10])
        print(f"  Top 6 pesos Ridge Completo (+{h}h): {dict(pares_coef[:6])}")

        corte_val = int(n * 0.80)
        tr_pool = sub.iloc[: max(1, corte_val - h)]
        va_fixo = sub.iloc[corte_val:]
        fracoes = [0.25, 0.40, 0.55, 0.70, 0.85, 1.00]
        curvas = {m: {"n_tr": [], "mae_tr": [], "mae_va": []} for m in ("Ridge_ERAB_Chuva3B", "Ridge_ERAB_Chuva3B_SOAP")}

        for frac in fracoes:
            k = max(25, int(len(tr_pool) * frac))
            tr_sub = tr_pool.iloc[-k:]
            for m_nome, num_f, alp in [
                ("Ridge_ERAB_Chuva3B", erab_cols + chuva_cols, 35.0),
                ("Ridge_ERAB_Chuva3B_SOAP", erab_cols + chuva_cols + soap_cols, 45.0),
            ]:
                pipe = criar_pipeline_ridge(num_f, cat_cols, alpha=alp)
                pipe.fit(tr_sub[num_f + cat_cols], tr_sub[alvo].values)
                curvas[m_nome]["n_tr"].append(int(k))
                curvas[m_nome]["mae_tr"].append(
                    round(float(mean_absolute_error(tr_sub[alvo].values, pipe.predict(tr_sub[num_f + cat_cols]))), 2)
                )
                curvas[m_nome]["mae_va"].append(
                    round(float(mean_absolute_error(va_fixo[alvo].values, pipe.predict(va_fixo[num_f + cat_cols]))), 2)
                )

        res_h["curvas_aprendizado"] = curvas
        resumo["horizontes"][f"{h}h"] = res_h

        ax = axes[idx_ax]
        ax.plot(curvas["Ridge_ERAB_Chuva3B"]["n_tr"], curvas["Ridge_ERAB_Chuva3B"]["mae_va"], "-o", color="#2ca02c", label="ERAB+Chuva3B (Val)")
        ax.plot(curvas["Ridge_ERAB_Chuva3B_SOAP"]["n_tr"], curvas["Ridge_ERAB_Chuva3B_SOAP"]["mae_va"], "-s", color="#9467bd", label="ERAB+Chuva3B+SOAP (Val)")
        ax.plot(curvas["Ridge_ERAB_Chuva3B_SOAP"]["n_tr"], curvas["Ridge_ERAB_Chuva3B_SOAP"]["mae_tr"], "--", color="#9467bd", alpha=0.6, label="ERAB+Chuva3B+SOAP (Treino)")
        mae_pers_va = float(mean_absolute_error(va_fixo[alvo].values, np.zeros(len(va_fixo))))
        ax.axhline(mae_pers_va, color="#555555", linestyle=":", label=f"Persistência Val ({mae_pers_va:.1f} cm)")
        ax.set_title(f"Curva de Erro (+{h}h)")
        ax.set_xlabel("Amostras de Treino (horas)")
        ax.set_ylabel("MAE (cm)")
        ax.grid(True, alpha=0.3)
        if idx_ax == 2:
            ax.legend(fontsize=7.2, loc="best")

    plt.tight_layout()
    fig_path = DIR_OUT / "curvas_erro_montante_3h_12h.png"
    json_path = DIR_OUT / "benchmark_montante_3h_12h.json"
    plt.savefig(fig_path)
    json_path.write_text(json.dumps(resumo, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[OK] Curvas salvas em: {fig_path}")
    print(f"[OK] Relatorio JSON salvo em: {json_path}")


if __name__ == "__main__":
    executar_avaliacao()
