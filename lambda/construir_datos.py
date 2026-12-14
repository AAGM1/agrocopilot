"""Genera lambda/datos.json, lambda/estaciones.json y sagemaker/modelo.json desde data/ (correr desde la raíz del repo).
La Lambda no carga pandas: todo lo pesado se precalcula aquí."""
import json, sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "demo_local"))
import copiloto as cp
import temporal as tp
from modelo import coeficientes

ANIOS_SIM = range(2010, 2027)          # 2026 se simula con lluvia satelital CHIRPS
TEMPORADA = cp.temporada_objetivo()
CORTES = (1, 2, 3)                     # 1 jul, 1 ago, 1 sep


def clima(r):
    return {"clim": r["lluvia_tipica_mm"], "periodo": r["periodo_historial"],
            "inicio": r["inicio_lluvias_tipico"], "rango": r["inicio_lluvias_rango"]}


def redondear(d):
    return {k: (round(v, 1) if isinstance(v, float) else v) for k, v in d.items()}


municipios = {}
for nombre in sorted(cp.MAPA["mun_norm"].unique()):
    r = cp.consultar(nombre, "maiz")
    cvegeo = cp.MAPA[cp.MAPA.mun_norm == nombre].cvegeo.iloc[0]
    clim_mes, _ = tp.lluvia_municipio(nombre, 9999)           # climatología mensual con todos los años
    m = {"nombre": r["municipio"], "estaciones": r["estaciones"],
         "sin_estacion_propia": r["sin_estacion_propia"], **clima(r), "clim_mes": redondear(clim_mes),
         "siap": {}, "suelo": {}, "calendario": {}, "sim": {}}
    for c in cp.REQ.index:
        e = cp.evaluar_cultivo(c, {"clim_jjas": r["lluvia_tipica_mm"]}, cvegeo)
        m["siap"][c] = {"rend": e["rendimiento_t_ha"], "ingreso": e["ingreso_estimado_mxn_ha"],
                        "local": e["se_siembra_en_municipio"]}
        m["suelo"][c] = cp.nota_suelo(nombre, c).strip()
        m["calendario"][c] = cp.nota_calendario(r["_historial"], c, TEMPORADA).strip()
    m["suelo"]["general"] = cp.nota_suelo(nombre).strip()
    s = cp.SUELOS.loc[str(cvegeo).zfill(5)] if cp.SUELOS is not None and str(cvegeo).zfill(5) in cp.SUELOS.index else None
    m["suelo_aviso"] = (f"En tu zona predomina tierra delgada o arenosa ({s['pct_grueso_o_somero']:.0f}% de las tierras de temporal): "
                        "suele retener poca agua, así que una canícula puede pegar más."
                        if s is not None and s["predominio_suelo_grueso_o_somero"] else None)
    for a in ANIOS_SIM:
        s = cp.consultar(nombre, "maiz", simular=a)
        if "realidad" in s:
            cm, obs = tp.lluvia_municipio(nombre, a)
            m["sim"][str(a)] = {**clima(s), "realidad": s["realidad"],
                                "clim_mes": redondear(cm), "obs_mes": redondear(obs) if obs else None}
    municipios[nombre] = m

datos = {
    "temporada": TEMPORADA,
    "cultivos": {c: {"nombre": f.nombre, "agua_min": float(f.agua_min_mm),
                     "agua_rec": float(f.agua_recomendada_mm)} for c, f in cp.REQ.iterrows()},
    "coef": {"actual": coeficientes(), **{str(a): coeficientes(a) for a in ANIOS_SIM}},
    # Modelo "durante el temporal": un juego de coeficientes por fecha de consulta (corte)
    "coef_temporal": {"actual": {str(k): tp.entrenar(k) for k in CORTES},
                      **{str(a): {str(k): tp.entrenar(k, a) for k in CORTES} for a in ANIOS_SIM}},
    "fase_reciente": {str(k): v for k, v in tp.FASE_RECIENTE.items()},
    "alias": cp.ALIAS_MUN,
    "sinonimos": cp.SINONIMOS,
    "municipios": municipios,
}
(RAIZ / "lambda" / "datos.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
(RAIZ / "sagemaker" / "modelo.json").write_text(json.dumps(datos["coef"]["actual"], indent=2))

# Para la Lambda que descarga la lluvia: coordenadas de las estaciones y estaciones de cada municipio
import pandas as pd
est = pd.read_csv(RAIZ / "data" / "dataset_temporal_morelos.csv", dtype={"clave": str}).groupby("clave")[["lat", "lon"]].first()
asig = cp.MAPA[cp.MAPA.clave.isin(est.index)]
estaciones = {
    "estaciones": {c: [round(float(est.lat[c]), 5), round(float(est.lon[c]), 5)] for c in asig.clave.unique()},
    "municipios": {mun: [[f.clave, float(f.distancia_km)] for f in g.itertuples()] for mun, g in asig.groupby("mun_norm")},
}
(RAIZ / "lambda" / "estaciones.json").write_text(json.dumps(estaciones, ensure_ascii=False), encoding="utf-8")
print("Listo:", len(municipios), "municipios ->", "lambda/datos.json, lambda/estaciones.json y sagemaker/modelo.json")
