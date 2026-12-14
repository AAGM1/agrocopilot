"""Predicción DURANTE el temporal: con la lluvia que ya cayó, ¿alcanza lo que falta?

Idea: el pasado (CLICOM) enseña cuánto suele llover en los meses que faltan;
el presente (lluvia observada este año) dice cuánto ya cayó.
Corte = cuántos meses del temporal ya se conocen: 0 = antes (1 ene), 1 = 1 jul, 2 = 1 ago, 3 = 1 sep.
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

RUTA = Path(__file__).resolve().parent.parent / "data"
MESES = ["p_jun", "p_jul", "p_ago", "p_sep"]
CORTES = {0: "1 de enero", 1: "1 de julio", 2: "1 de agosto", 3: "1 de septiembre"}
COLS = ["lr", "nino", "nina", "lr_nino", "lr_nina", "anom"]


def _datos():
    d = pd.read_csv(RUTA / "dataset_temporal_morelos.csv", dtype={"clave": str})
    d = d[(d.calidad_ok == 1) & d.oni_jja_obs.notna()].copy()
    d["nino"] = (d.oni_jja_obs >= 0.5).astype(int)
    d["nina"] = (d.oni_jja_obs <= -0.5).astype(int)
    return d


D = _datos()
REQ = pd.read_csv(RUTA / "requerimientos_cultivos.csv", encoding="utf-8-sig").set_index("cultivo")
REQ["agua_rec"] = (REQ.agua_min_mm + REQ.agua_max_mm) / 2
MAPA = pd.read_csv(RUTA / "municipio_estaciones.csv", dtype={"clave": str})

# Lluvia "en vivo": CHIRPS v3 (satélite + estaciones) en las coordenadas de cada estación.
# Validado contra 58 estaciones CLICOM 2022-2025 (r temporada 0.82, sesgo +6 %) y contra el SMN en 2026.
_ARCH_CHIRPS = RUTA / "chirps_estaciones_2022_2026.csv"
CHIRPS = pd.read_csv(_ARCH_CHIRPS, dtype={"clave": str}) if _ARCH_CHIRPS.exists() else None
# Fase de El Niño de años que aún no están en el dataset (Reporte del Clima en México, SMN)
FASE_RECIENTE = {2026: "El Niño"}


def _filas(d, k):
    """Casos de entrenamiento para el corte k (lluvia observada vs lo que faltaba)."""
    d = d[d.groupby("clave").clave.transform("size") >= 15].copy()
    g = d.groupby("clave")
    for m in MESES:  # climatología mensual sin el propio año
        d["c_" + m] = (g[m].transform("sum") - d[m]) / (g[m].transform("size") - 1)
    obs, rem = MESES[:k], MESES[k:]
    d["obs"] = d[obs].sum(axis=1) if obs else 0.0
    d["c_obs"] = d[["c_" + m for m in obs]].sum(axis=1) if obs else 0.0
    d["c_rem"] = d[["c_" + m for m in rem]].sum(axis=1)
    x = d.merge(REQ.reset_index()[["cultivo", "agua_rec"]], how="cross")
    x["falta"] = x.agua_rec - x.obs
    x = x[x.falta > 0].copy()
    x["alcanza"] = (x.p_jjas >= x.agua_rec).astype(int)
    return _variables(x)


def _variables(x):
    x["lr"] = np.log(x.falta / x.c_rem)
    x["anom"] = np.where(x.c_obs > 0, np.log((x.obs + 10) / (x.c_obs + 10)), 0.0)
    x["lr_nino"] = x.lr * x.nino
    x["lr_nina"] = x.lr * x.nina
    return x


@lru_cache(maxsize=None)
def entrenar(k, hasta=None):
    """Regresión logística del corte k. hasta = usar solo años anteriores (simulación)."""
    from sklearn.linear_model import LogisticRegression
    d = D[D.anio < hasta] if hasta else D
    x = _filas(d, k)
    m = LogisticRegression(C=10, max_iter=2000).fit(x[COLS], x.alcanza)
    return {"intercepto": float(m.intercept_[0]), "coef": dict(zip(COLS, map(float, m.coef_[0]))),
            "frecuencia": {"nino": float(D.nino.mean()), "nina": float(D.nina.mean())}}


def _p(m, fila):
    z = m["intercepto"] + sum(m["coef"][c] * fila[c] for c in COLS)
    return 1 / (1 + np.exp(-z))


def lluvia_municipio(mun_norm, anio):
    """Lluvia de cada mes jun-sep en el municipio ese año (IDW de sus estaciones) y su climatología previa."""
    asig = MAPA[MAPA.municipio.str.upper().str.normalize("NFKD").str.encode("ascii", "ignore").str.decode("ascii") == mun_norm]
    est = D[D.clave.isin(asig.clave)]
    dist = asig.set_index("clave").distancia_km
    previo = est[est.anio < anio]
    por = previo.groupby("clave")
    peso = por.size() / np.maximum(dist.reindex(por.size().index), 3) ** 2
    clim = {m: float((por[m].mean() * peso).sum() / peso.sum()) for m in MESES}
    ese = est[est.anio == anio].set_index("clave")
    obs = None
    if not ese.empty:
        w = 1 / np.maximum(dist.reindex(ese.index).fillna(3), 3) ** 2
        obs = {m: float((ese[m] * w).sum() / w.sum()) for m in MESES}
        obs["fuente"] = "estaciones CONAGUA"
    elif CHIRPS is not None and anio in set(CHIRPS.anio):
        c = CHIRPS[(CHIRPS.anio == anio) & CHIRPS.clave.isin(asig.clave)].pivot(index="clave", columns="mes", values="chirps")
        if len(c.columns) == 4:
            w = 1 / np.maximum(dist.reindex(c.index).fillna(3), 3) ** 2
            obs = {m: float((c[mes] * w).sum() / w.sum()) for m, mes in zip(MESES, [6, 7, 8, 9])}
            obs["fuente"] = "satélite CHIRPS v3"
    return clim, obs


def probabilidad(cultivo, k, clim, obs, fase=None, hasta=None, agua=None):
    """P(lluvia jun-sep >= agua del cultivo) sabiendo la lluvia de los primeros k meses."""
    agua = agua or float(REQ.loc[cultivo, "agua_rec"])
    ya = sum(obs[m] for m in MESES[:k]) if k else 0.0
    falta = agua - ya
    if falta <= 0:
        return 1.0, ya, 0.0
    c_obs = sum(clim[m] for m in MESES[:k])
    fila = {"lr": np.log(falta / sum(clim[m] for m in MESES[k:])),
            "anom": np.log((ya + 10) / (c_obs + 10)) if k else 0.0}
    m = entrenar(k, hasta)
    fases = {"nino": [(1.0, 1, 0)], "nina": [(1.0, 0, 1)], "neutral": [(1.0, 0, 0)]}
    mezcla = fases.get(fase) or [(m["frecuencia"]["nino"], 1, 0), (m["frecuencia"]["nina"], 0, 1),
                                 (1 - m["frecuencia"]["nino"] - m["frecuencia"]["nina"], 0, 0)]
    p = 0.0
    for peso, nino, nina in mezcla:
        f = dict(fila, nino=nino, nina=nina, lr_nino=fila["lr"] * nino, lr_nina=fila["lr"] * nina)
        p += peso * _p(m, f)
    return float(min(max(p, 0.01), 0.99)), ya, falta


if __name__ == "__main__":
    # Simulación: Jojutla 2023, maíz, como si se preguntara en cada fecha del temporal
    import sys
    mun, cultivo, anio = (sys.argv[1:4] + ["JOJUTLA", "maiz", "2023"][len(sys.argv[1:4]):])
    anio = int(anio)
    clim, obs = lluvia_municipio(mun.upper(), anio)
    print(f"{mun.title()} {anio}, {REQ.loc[cultivo, 'nombre']} (necesita {REQ.loc[cultivo, 'agua_rec']:.0f} mm)")
    print(f"Lluvia típica por mes: " + ", ".join(f"{m[2:]} {v:.0f}" for m, v in clim.items()))
    print(f"Lluvia real {anio}:     " + ", ".join(f"{m[2:]} {v:.0f}" for m, v in obs.items()))
    for k, fecha in CORTES.items():
        p, ya, falta = probabilidad(cultivo, k, clim, obs, hasta=anio)
        print(f"  Al {fecha:16s}: ya llovieron {ya:4.0f} mm, faltan {max(falta, 0):4.0f} -> {p:.0%} de que alcance")
    print(f"  Resultado real: {sum(obs.values()):.0f} mm -> {'SÍ' if sum(obs.values()) >= REQ.loc[cultivo, 'agua_rec'] else 'NO'} alcanzó")
