#!/usr/bin/env python3
"""
Treina e serializa os pipelines causais Ridge (+3h, +6h, +12h) em modelos/ridge_causal_3h_12h.joblib:
  - +3h : ERAB + Chuva Causal 3 Bracos (<= t0)
  - +6h : ERAB + Chuva Causal 3 Bracos + Telemetria SOAP Ramo Norte (<= t0)
  - +12h: ERAB + Chuva Causal 3 Bracos + Telemetria SOAP Ramo Norte (<= t0)
"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
from bancada_montante_3h_12h import (
    criar_pipeline_ridge,
    montar_dataset_horarios,
)

BASE = Path(__file__).resolve().parents[2]
OUT_JOBLIB = BASE / "modelos" / "ridge_causal_3h_12h.joblib"
OUT_JOBLIB.parent.mkdir(parents=True, exist_ok=True)


def hash_schema(obj: dict) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def main():
    X, erab_cols, chuva_cols, soap_cols, cat_cols = montar_dataset_horarios()

    specs = {
        "3h": {"num_cols": erab_cols + chuva_cols, "cat_cols": cat_cols, "alpha": 35.0, "familia": "Ridge_ERAB_Chuva3B"},
        "6h": {"num_cols": erab_cols + chuva_cols + soap_cols, "cat_cols": cat_cols, "alpha": 45.0, "familia": "Ridge_ERAB_Chuva3B_SOAP"},
        "12h": {"num_cols": erab_cols + chuva_cols + soap_cols, "cat_cols": cat_cols, "alpha": 45.0, "familia": "Ridge_ERAB_Chuva3B_SOAP"},
    }

    modelos = {}
    schema_meta = {}

    for h_str, cfg in specs.items():
        h_int = int(h_str.replace("h", ""))
        alvo = f"y_delta_{h_int}h"
        sub = X.dropna(subset=["erab_cota", alvo]).copy()
        feats = cfg["num_cols"] + cfg["cat_cols"]

        pipe = criar_pipeline_ridge(cfg["num_cols"], cfg["cat_cols"], alpha=cfg["alpha"])
        pipe.fit(sub[feats], sub[alvo].values)

        modelos[h_str] = {
            "pipeline": pipe,
            "features": feats,
            "num_cols": cfg["num_cols"],
            "cat_cols": cfg["cat_cols"],
            "familia": cfg["familia"],
            "n_treino": int(len(sub)),
            "janela_inicio": str(sub.index.min()),
            "janela_fim": str(sub.index.max()),
        }
        schema_meta[h_str] = {
            "familia": cfg["familia"],
            "alpha": cfg["alpha"],
            "num_cols": cfg["num_cols"],
            "cat_cols": cfg["cat_cols"],
        }

    schema_hash = hash_schema(schema_meta)
    artefato = {
        "versao": "ridge_causal_sombra_v1.0",
        "feature_schema_hash": schema_hash,
        "treinado_em_utc": datetime.now(timezone.utc).isoformat(),
        "erab_cols": erab_cols,
        "chuva_cols": chuva_cols,
        "soap_cols": soap_cols,
        "cat_cols": cat_cols,
        "modelos": modelos,
    }
    joblib.dump(artefato, OUT_JOBLIB)
    print(f"[OK] Artefato serializado em: {OUT_JOBLIB}")
    print(f"[OK] feature_schema_hash={schema_hash}")
    for h_str, info in modelos.items():
        print(f"  - {h_str}: {info['familia']} | n_treino={info['n_treino']} | n_feats={len(info['features'])}")


if __name__ == "__main__":
    main()
