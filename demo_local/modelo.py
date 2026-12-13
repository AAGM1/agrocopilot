"""Probabilidad de que la lluvia jun-sep alcance a un cultivo (regresión logística).

Si existe la variable de entorno AGRO_ENDPOINT, pregunta al endpoint de SageMaker.
Si no, usa la misma fórmula entrenada aquí (para probar sin AWS).
"""
import json
import math
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

RUTA = Path(__file__).resolve().parent.parent / "data"
ENDPOINT = os.environ.get("AGRO_ENDPOINT")
REGION = os.environ.get("AWS_REGION", "us-west-2")
COLS = ["log_ratio", "nino", "nina", "ln_x_nino", "ln_x_nina"]


@lru_cache(maxsize=None)
def coeficientes(hasta=None):
    """Entrena con estaciones de 15+ temporadas buenas. hasta = usar solo años anteriores."""
    from sklearn.linear_model import LogisticRegression
    d = pd.read_csv(RUTA / "dataset_temporal_morelos.csv")
    req = pd.read_csv(RUTA / "requerimientos_cultivos.csv", encoding="utf-8-sig")
    req["agua_rec"] = (req.agua_min_mm + req.agua_max_mm) / 2
    d = d[(d.calidad_ok == 1) & d.clim_jjas_loo.notna() & d.oni_jja_obs.notna()]
    if hasta:
        d = d[d.anio < hasta]
    d = d[d.groupby("clave").clave.transform("size") >= 15].copy()
    d["nino"] = (d.oni_jja_obs >= 0.5).astype(int)
    d["nina"] = (d.oni_jja_obs <= -0.5).astype(int)
    x = d.merge(req[["agua_rec"]], how="cross")
    x["log_ratio"] = np.log(x.agua_rec / x.clim_jjas_loo)
    x["ln_x_nino"] = x.log_ratio * x.nino
    x["ln_x_nina"] = x.log_ratio * x.nina
    m = LogisticRegression(C=10, max_iter=1000).fit(x[COLS], (x.p_jjas >= x.agua_rec).astype(int))
    return {"intercepto": float(m.intercept_[0]), "coef": dict(zip(COLS, map(float, m.coef_[0]))),
            "frecuencia": {"nino": float(d.nino.mean()), "nina": float(d.nina.mean())}}


def _p(m, lr, nino, nina):
    c = m["coef"]
    z = (m["intercepto"] + c["log_ratio"] * lr + c["nino"] * nino + c["nina"] * nina
         + c["ln_x_nino"] * lr * nino + c["ln_x_nina"] * lr * nina)
    return 1 / (1 + math.exp(-z))


def probabilidades(casos, hasta=None):
    """casos: [{agua_rec, clim_jjas, p_nino?, p_nina?}] -> lista de probabilidades."""
    if ENDPOINT and not hasta:
        import boto3
        r = boto3.client("sagemaker-runtime", region_name=REGION).invoke_endpoint(
            EndpointName=ENDPOINT, ContentType="application/json", Body=json.dumps({"casos": casos}))
        return [x["prob_alcanza"] for x in json.loads(r["Body"].read())]
    m = coeficientes(hasta)
    salida = []
    for c in casos:
        lr = math.log(c["agua_rec"] / c["clim_jjas"])
        pn = c.get("p_nino", m["frecuencia"]["nino"])
        pa = c.get("p_nina", m["frecuencia"]["nina"])
        p = pn * _p(m, lr, 1, 0) + pa * _p(m, lr, 0, 1) + (1 - pn - pa) * _p(m, lr, 0, 0)
        salida.append(round(min(max(p, 0.01), 0.99), 3))
    return salida
