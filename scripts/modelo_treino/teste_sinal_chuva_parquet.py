#!/usr/bin/env python3
"""
Teste de sinal da chuva em data/dataset_treino_ana_preparado.parquet (2024-2026).

- Avalia alvo futuro t+1 (cota(t0+1) >= L) para L em (145, 200) cm.
- Remove lags falsos em horas (6h/12h/15h/18h viram shift(0) em base diaria) e usa
  apenas chuva do dia (lag0), defasagens reais em dias (1d, 2d) e APIs.
- Compara modelo SEM CHUVA vs modelo COM CHUVA no mesmo recorte, usando
  GroupKFold/Leave-One-Event-Out por episodio e bootstrap por evento nos dias z < L.
- Nota: teste exploratorio de sinal; nao valida desempenho operacional.
"""
import argparse
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score, brier_score_loss
from sklearn.model_selection import GroupKFold


def carregar_parquet(path: str) -> pd.DataFrame:
    df = pd.read_parquet(path).sort_index()
    if not isinstance(df.index, pd.DatetimeIndex):
        for col in ("Data", "timestamp", "data"):
            if col in df.columns:
                df[col] = pd.to_datetime(df[col])
                df = df.set_index(col).sort_index()
                break
    return df


def montar_bases(df: pd.DataFrame, L: float, H: int = 1):
    z = pd.to_numeric(df["ana_cota_m"], errors="coerce")
    zfut = z.shift(-H)
    y = (zfut >= L).astype(int)

    # Identifica episodios/blocos de cheia ou proximidade de L para agrupar sem vazar dias contiguos
    alto = (z >= L * 0.85) | (y == 1)
    evento_id = alto.astype(int).diff().clip(lower=0).cumsum()
    # Dias calmos fora de eventos viram blocos semanais para manter agrupamento temporal
    semana_bloco = df.index.to_period("W").astype(str)
    grupos = np.where(alto, "ev_" + evento_id.astype(str), "wk_" + semana_bloco)

    base = pd.DataFrame(index=df.index)
    base["z"] = z
    base["zfut"] = zfut
    base["y"] = y
    base["grupo"] = grupos

    # Features sem chuva (apenas <= t0)
    cols_sem_chuva = []
    for c in ("ana_cota_m", "ana_vz_m_d", "ana_az_m_d2"):
        if c in df.columns:
            base[c] = pd.to_numeric(df[c], errors="coerce")
            cols_sem_chuva.append(c)
    base["z_diff2"] = z.diff(2)
    base["mes_sin"] = np.sin(2 * np.pi * df.index.month / 12.0)
    base["mes_cos"] = np.cos(2 * np.pi * df.index.month / 12.0)
    cols_sem_chuva += ["z_diff2", "mes_sin", "mes_cos"]

    # Features com chuva limpa (sem lags falsos em horas)
    cols_chuva_limpa = list(cols_sem_chuva)
    estacoes_base = [
        c for c in df.columns
        if c.startswith("openmeteo_chuva_") and c.endswith("_mm") and "_lag_" not in c
    ]
    for c in estacoes_base:
        s_c = pd.to_numeric(df[c], errors="coerce")
        base[c] = s_c
        base[f"{c}_lag1d"] = s_c.shift(1)
        cols_chuva_limpa += [c, f"{c}_lag1d"]

    if estacoes_base:
        chuva_media = df[estacoes_base].apply(pd.to_numeric, errors="coerce").mean(axis=1)
        base["chuva_bacia_media"] = chuva_media
        base["chuva_bacia_lag1d"] = chuva_media.shift(1)
        base["chuva_bacia_lag2d"] = chuva_media.shift(2)
        cols_chuva_limpa += ["chuva_bacia_media", "chuva_bacia_lag1d", "chuva_bacia_lag2d"]

    for api_col in ("api_3d", "api_7d", "api_14d"):
        if api_col in df.columns:
            base[api_col] = pd.to_numeric(df[api_col], errors="coerce")
            cols_chuva_limpa.append(api_col)

    valido = z.notna() & zfut.notna() & base[cols_chuva_limpa].notna().all(axis=1)
    return base.loc[valido], cols_sem_chuva, cols_chuva_limpa


def oof_probs(data: pd.DataFrame, cols: list[str], seed: int = 0) -> np.ndarray:
    X = data[cols]
    y = data["y"].to_numpy()
    groups = data["grupo"].to_numpy()
    n_groups = len(np.unique(groups))
    n_splits = min(6, max(2, n_groups))
    gkf = GroupKFold(n_splits=n_splits)
    oof = np.zeros(len(data), dtype=float)
    for tr_idx, va_idx in gkf.split(X, y, groups=groups):
        clf = HistGradientBoostingClassifier(
            max_depth=3,
            learning_rate=0.05,
            max_iter=150,
            min_samples_leaf=15,
            random_state=seed,
        )
        clf.fit(X.iloc[tr_idx], y[tr_idx])
        oof[va_idx] = clf.predict_proba(X.iloc[va_idx])[:, 1]
    return oof


def pod_inicios(y: np.ndarray, z: np.ndarray, p: np.ndarray, L: float, th: float = 0.30) -> float:
    mask = (z < L) & (y == 1)
    if mask.sum() == 0:
        return np.nan
    return float(((p[mask] >= th).astype(int)).mean())


def bootstrap_delta_pod_inicios(
    y: np.ndarray, z: np.ndarray, p_chuva: np.ndarray, p_sem: np.ndarray,
    grupos: np.ndarray, L: float, th: float = 0.30, n_boot: int = 1000, seed: int = 42
):
    rng = np.random.default_rng(seed)
    mask_inicio = (z < L) & (y == 1)
    idx_inicios = np.flatnonzero(mask_inicio)
    if len(idx_inicios) == 0:
        return np.nan, (np.nan, np.nan), 0

    grupos_inicios = np.unique(grupos[idx_inicios])
    diffs = []
    for _ in range(n_boot):
        amostra_g = rng.choice(grupos_inicios, size=len(grupos_inicios), replace=True)
        sel = np.concatenate([idx_inicios[grupos[idx_inicios] == g] for g in amostra_g])
        pod_c = ((p_chuva[sel] >= th).astype(int)).mean()
        pod_s = ((p_sem[sel] >= th).astype(int)).mean()
        diffs.append(pod_c - pod_s)
    diffs = np.asarray(diffs, dtype=float)
    return float(np.mean(diffs)), (float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))), len(idx_inicios)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", default="data/dataset_treino_ana_preparado.parquet")
    ap.add_argument("--L", type=float, nargs="+", default=[145.0, 200.0])
    ap.add_argument("--H", type=int, default=1)
    ap.add_argument("--th", type=float, default=0.30)
    args = ap.parse_args()

    df = carregar_parquet(args.parquet)
    print(f"Parquet: {len(df)} linhas | {df.index.min().date()} a {df.index.max().date()}")

    for L in args.L:
        base, cols_sem, cols_com = montar_bases(df, L=L, H=args.H)
        y = base["y"].to_numpy()
        z = base["z"].to_numpy()
        grupos = base["grupo"].to_numpy()

        p_sem = oof_probs(base, cols_sem, seed=0)
        p_com = oof_probs(base, cols_com, seed=0)

        n_pos = int(y.sum())
        n_ini = int(((z < L) & (y == 1)).sum())
        pod_s = pod_inicios(y, z, p_sem, L=L, th=args.th)
        pod_c = pod_inicios(y, z, p_com, L=L, th=args.th)
        delta_m, (delta_lo, delta_hi), n_b = bootstrap_delta_pod_inicios(
            y, z, p_com, p_sem, grupos=grupos, L=L, th=args.th
        )

        print(f"\n=== Teste de sinal: L={L:.1f} cm | H=+{args.H}d | n={len(base)} | pos={n_pos} | inicios(z<L)={n_ini} ===")
        print(f"  Sem chuva ({len(cols_sem):2d} feat): Brier={brier_score_loss(y, p_sem):.4f} | PR-AUC={average_precision_score(y, p_sem):.3f} | POD_inicio(th={args.th:.2f})={pod_s:.2f}")
        print(f"  Com chuva ({len(cols_com):2d} feat): Brier={brier_score_loss(y, p_com):.4f} | PR-AUC={average_precision_score(y, p_com):.3f} | POD_inicio(th={args.th:.2f})={pod_c:.2f}")
        if n_b > 0:
            print(f"  Delta POD inicios (chuva - sem chuva, {n_b} casos): {delta_m:+.3f} [IC95%: {delta_lo:+.3f}, {delta_hi:+.3f}]")


if __name__ == "__main__":
    main()
