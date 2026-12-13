"""
Prueba local del modelo nuevo: regresión logística + IDW por municipio.
Uso (desde la raíz del repo):  python scripts/probar_modelo.py "Emiliano Zapata"
"""
import sys, unicodedata
from pathlib import Path
import numpy as np, pandas as pd
from sklearn.linear_model import LogisticRegression

P = Path(__file__).resolve().parent.parent / "processed"
norm = lambda s: unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().upper().strip()

d = pd.read_csv(P / "dataset_temporal_morelos.csv")
req = pd.read_csv(P / "requerimientos_cultivos.csv", encoding="utf-8-sig")
mapa = pd.read_csv(P / "municipio_estaciones.csv")
req["agua_rec"] = (req.agua_min_mm + req.agua_max_mm) / 2

# 1) Entrenar con estaciones de 15+ temporadas buenas
t = d[(d.calidad_ok == 1) & d.clim_jjas_loo.notna() & d.oni_jja_obs.notna()].copy()
t = t[t.groupby("clave").clave.transform("size") >= 15]
t["nino"], t["nina"] = (t.oni_jja_obs >= 0.5).astype(int), (t.oni_jja_obs <= -0.5).astype(int)
x = t.merge(req[["cultivo", "agua_rec"]], how="cross")
x["lr"] = np.log(x.agua_rec / x.clim_jjas_loo)
x["lr_nino"], x["lr_nina"] = x.lr * x.nino, x.lr * x.nina
COLS = ["lr", "nino", "nina", "lr_nino", "lr_nina"]
modelo = LogisticRegression(C=10, max_iter=1000).fit(x[COLS], (x.p_jjas >= x.agua_rec).astype(int))
freq = {"nino": t.nino.mean(), "nina": t.nina.mean()}

def prob(lr, p_nino, p_nina):
    filas = [[lr, 1, 0, lr, 0], [lr, 0, 1, 0, lr], [lr, 0, 0, 0, 0]]
    p = modelo.predict_proba(pd.DataFrame(filas, columns=COLS))[:, 1]
    return p_nino * p[0] + p_nina * p[1] + (1 - p_nino - p_nina) * p[2]

# 2) Climatología del municipio por IDW (peso = temporadas / d², d mínima 3 km)
municipio = sys.argv[1] if len(sys.argv) > 1 else "Jojutla"
m = mapa[mapa.municipio.map(norm) == norm(municipio)]
if m.empty:
    sys.exit(f"No encontré '{municipio}'. Opciones: {sorted(mapa.municipio.unique())}")
clim = d[(d.calidad_ok == 1)].groupby("clave").p_jjas.mean()
m = m.assign(clim=m.clave.map(clim), peso=m.temporadas / np.maximum(m.distancia_km, 3) ** 2)
clim_muni = (m.clim * m.peso).sum() / m.peso.sum()

print(f"\n{m.municipio.iloc[0]}: lluvia típica jun-sep {clim_muni:.0f} mm")
for _, e in m.iterrows():
    donde = "en el municipio" if e.tipo == "propia" else f"vecina a {e.distancia_km} km"
    print(f"  - {e.estacion} ({donde}, {e.temporadas} temporadas, {e.clim:.0f} mm, peso {e.peso / m.peso.sum():.0%})")
if (m.tipo == "propia").sum() == 0:
    print("  * No hay estación en este municipio; la predicción usa estaciones vecinas.")

print(f"\n{'cultivo':13s} {'sin pronóstico':>15s} {'si viene El Niño':>17s} {'si viene La Niña':>17s}")
for _, c in req.iterrows():
    lr = np.log(c.agua_rec / clim_muni)
    print(f"{c.nombre:13s} {prob(lr, freq['nino'], freq['nina']):15.0%} {prob(lr, 1, 0):17.0%} {prob(lr, 0, 1):17.0%}")