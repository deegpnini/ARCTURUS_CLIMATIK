#!/usr/bin/env python3
"""
Avaliacao predict (magnitude) + predict_proba (excedencia) na serie longa ANA 84580000.

- Alvo classificacao: cota(t0+H) >= L          -> predict_proba (calibrado, isotonica)
- Alvo regressao:     cota(t0+H) - cota(t0)     -> predict
- Features: somente dados <= t0 (rolling/diff trailing). Sem chuva (serie longa so tem cota).
- Split cronologico: treino | calibracao | teste, com lacuna (H+7 dias) entre blocos.
- Limiar de decisao escolhido na janela de CALIBRACAO (maximiza CSI), nunca no teste.
- Baselines: persistencia (cota atual >= L) e climatologia (taxa mensal do treino).
- Valores da coluna 'Cota (m)' JA ESTAO EM cm. Nao multiplicar por 100.
"""
import argparse

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import average_precision_score, brier_score_loss, mean_absolute_error


def carregar(path):
    s = pd.read_csv(path, parse_dates=["Data"]).set_index("Data")["Cota (m)"].astype(float)
    s = s[~s.index.duplicated()].sort_index()
    return s.asfreq("D")


def features(z):
    f = pd.DataFrame({"z": z})
    f["vz"] = z.diff(1)
    f["az"] = f["vz"].diff(1)
    f["vz2"] = z.diff(2)
    f["max3"] = z.rolling(3, min_periods=2).max()
    f["max7"] = z.rolling(7, min_periods=4).max()
    f["mean30"] = z.rolling(30, min_periods=15).mean()
    doy = z.index.day_of_year.to_numpy()
    f["sin_doy"] = np.sin(2 * np.pi * doy / 365.25)
    f["cos_doy"] = np.cos(2 * np.pi * doy / 365.25)
    return f


def contingencia(y, yhat):
    y = np.asarray(y).astype(int)
    yhat = np.asarray(yhat).astype(int)
    tp = int(((y == 1) & (yhat == 1)).sum())
    fp = int(((y == 0) & (yhat == 1)).sum())
    fn = int(((y == 1) & (yhat == 0)).sum())
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "POD": tp / (tp + fn) if tp + fn else np.nan,
        "FAR": fp / (tp + fp) if tp + fp else np.nan,
        "CSI": tp / (tp + fp + fn) if tp + fp + fn else np.nan,
    }


def melhor_limiar(y, p):
    best, th_best = -1.0, 0.5
    for th in np.linspace(0.02, 0.90, 45):
        csi = contingencia(y, p >= th)["CSI"]
        if csi == csi and csi > best:
            best, th_best = csi, th
    return th_best


def fmt(c):
    return (f"POD {c['POD']:.2f} | FAR {c['FAR']:.2f} | CSI {c['CSI']:.2f} "
            f"(tp {c['tp']}, fp {c['fp']}, fn {c['fn']})")


def avaliar(z, f, L, H, train_end, calib_end):
    zfut = z.shift(-H)
    y = (zfut >= L).astype(int)
    ok = z.notna() & zfut.notna()
    gap = pd.Timedelta(days=H + 7)
    t_end, c_end = pd.Timestamp(train_end), pd.Timestamp(calib_end)
    idx = z.index
    m_tr = ok & (idx <= t_end - gap)
    m_ca = ok & (idx > t_end) & (idx <= c_end - gap)
    m_te = ok & (idx > c_end)

    print(f"\n===== L={L} cm | H=+{H}d =====")
    for nome, m in (("treino", m_tr), ("calib ", m_ca), ("teste ", m_te)):
        on = int((m & (z < L) & (y == 1)).sum())
        print(f"{nome}: {int(m.sum())} dias | positivos {int(y[m].sum())} | inicios (z<L -> alvo>=L) {on}")
    if y[m_tr].sum() < 30 or y[m_ca].sum() < 10 or y[m_te].sum() < 10:
        print("AVISO: positivos insuficientes em algum bloco; resultado sem valor estatistico.")

    X = f.copy()
    clf = HistGradientBoostingClassifier(max_depth=4, learning_rate=0.05, max_iter=300,
                                         min_samples_leaf=40, early_stopping=False, random_state=0)
    clf.fit(X[m_tr], y[m_tr])
    p_ca_raw = clf.predict_proba(X[m_ca])[:, 1]
    p_te_raw = clf.predict_proba(X[m_te])[:, 1]

    if y[m_ca].sum() >= 10:
        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(p_ca_raw, y[m_ca])
        p_ca, p_te = iso.predict(p_ca_raw), iso.predict(p_te_raw)
    else:
        p_ca, p_te = p_ca_raw, p_te_raw
        print("AVISO: calibracao pulada (poucos positivos na janela de calibracao).")

    th = melhor_limiar(y[m_ca].values, p_ca)
    yt = y[m_te].values
    zt = z[m_te].values

    p_pers = (z[m_te] >= L).astype(float).values
    taxa_mes = y[m_tr].groupby(idx[m_tr].month).mean()
    p_clim = pd.Series(idx[m_te].month, index=idx[m_te]).map(taxa_mes).fillna(y[m_tr].mean()).values
    th_clim = melhor_limiar(y[m_ca].values,
                            pd.Series(idx[m_ca].month, index=idx[m_ca]).map(taxa_mes).fillna(0).values)

    print(f"limiar de decisao (escolhido na calibracao): {th:.2f}")
    print(f"{'modelo':<12} Brier={brier_score_loss(yt, p_te):.4f} PR-AUC={average_precision_score(yt, p_te):.3f}")
    print(f"{'persistencia':<12} Brier={brier_score_loss(yt, p_pers):.4f} PR-AUC={average_precision_score(yt, p_pers):.3f}")
    print(f"{'climatologia':<12} Brier={brier_score_loss(yt, p_clim):.4f} PR-AUC={average_precision_score(yt, p_clim):.3f}")
    print("-- teste, todos os dias --")
    print("  modelo      :", fmt(contingencia(yt, p_te >= th)))
    print("  persistencia:", fmt(contingencia(yt, p_pers >= 0.5)))
    print("  climatologia:", fmt(contingencia(yt, p_clim >= th_clim)))
    sub = zt < L
    if sub.sum() and yt[sub].sum():
        print(f"-- teste, so dias com z<L (inicio de evento; {int(yt[sub].sum())} inicios) --")
        print("  modelo      :", fmt(contingencia(yt[sub], p_te[sub] >= th)))

    tab = pd.DataFrame({"p": p_te, "y": yt})
    tab["faixa"] = pd.qcut(tab["p"].rank(method="first"), 5, labels=False)
    print("confiabilidade (prev media -> freq observada):",
          [(round(g["p"].mean(), 3), round(g["y"].mean(), 3)) for _, g in tab.groupby("faixa")])

    dz = (zfut - z)
    reg = HistGradientBoostingRegressor(max_depth=4, learning_rate=0.05, max_iter=300,
                                        min_samples_leaf=40, early_stopping=False, random_state=0)
    reg.fit(X[m_tr], dz[m_tr])
    dz_hat = reg.predict(X[m_te])
    dz_te = dz[m_te].values
    alto = yt == 1
    print(f"MAE dz (cm): modelo {mean_absolute_error(dz_te, dz_hat):.1f} vs persistencia {np.abs(dz_te).mean():.1f}"
          f" | nos dias alvo>=L: modelo {mean_absolute_error(dz_te[alto], dz_hat[alto]):.1f}"
          f" vs persistencia {np.abs(dz_te[alto]).mean():.1f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/ana_longa84580000.csv")
    ap.add_argument("--L", type=float, nargs="+", default=[200, 300])
    ap.add_argument("--H", type=int, default=1)
    ap.add_argument("--train-end", default="2004-12-31")
    ap.add_argument("--calib-end", default="2012-12-31")
    a = ap.parse_args()
    z = carregar(a.csv)
    f = features(z)
    print(f"serie: {z.index.min().date()} a {z.index.max().date()} | NaN {z.isna().mean()*100:.1f}% | max {z.max()} cm")
    for L in a.L:
        avaliar(z, f, L, a.H, a.train_end, a.calib_end)


if __name__ == "__main__":
    main()
