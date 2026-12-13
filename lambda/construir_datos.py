"""Genera lambda/datos.json y sagemaker/modelo.json desde data/ (correr desde la raíz del repo).
La Lambda no carga pandas: todo lo pesado se precalcula aquí."""
import json, sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "demo_local"))
import copiloto as cp
from modelo import coeficientes

ANIOS_SIM = range(2010, 2026)
TEMPORADA = cp.temporada_objetivo()


def clima(r):
    return {"clim": r["lluvia_tipica_mm"], "periodo": r["periodo_historial"],
            "inicio": r["inicio_lluvias_tipico"], "rango": r["inicio_lluvias_rango"]}


municipios = {}
for nombre in sorted(cp.MAPA["mun_norm"].unique()):
    r = cp.consultar(nombre, "maiz")
    cvegeo = cp.MAPA[cp.MAPA.mun_norm == nombre].cvegeo.iloc[0]
    m = {"nombre": r["municipio"], "estaciones": r["estaciones"],
         "sin_estacion_propia": r["sin_estacion_propia"], **clima(r),
         "siap": {}, "suelo": {}, "calendario": {}, "sim": {}}
    for c in cp.REQ.index:
        e = cp.evaluar_cultivo(c, {"clim_jjas": r["lluvia_tipica_mm"]}, cvegeo)
        m["siap"][c] = {"rend": e["rendimiento_t_ha"], "ingreso": e["ingreso_estimado_mxn_ha"],
                        "local": e["se_siembra_en_municipio"]}
        m["suelo"][c] = cp.nota_suelo(nombre, c).strip()
        m["calendario"][c] = cp.nota_calendario(r["_historial"], c, TEMPORADA).strip()
    m["suelo"]["general"] = cp.nota_suelo(nombre).strip()
    for a in ANIOS_SIM:
        s = cp.consultar(nombre, "maiz", simular=a)
        if "realidad" in s:
            m["sim"][str(a)] = {**clima(s), "realidad": s["realidad"]}
    municipios[nombre] = m

datos = {
    "temporada": TEMPORADA,
    "cultivos": {c: {"nombre": f.nombre, "agua_min": float(f.agua_min_mm),
                     "agua_rec": float(f.agua_recomendada_mm)} for c, f in cp.REQ.iterrows()},
    "coef": {"actual": coeficientes(), **{str(a): coeficientes(a) for a in ANIOS_SIM}},
    "alias": cp.ALIAS_MUN,
    "sinonimos": cp.SINONIMOS,
    "municipios": municipios,
}
(RAIZ / "lambda" / "datos.json").write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
(RAIZ / "sagemaker" / "modelo.json").write_text(json.dumps(datos["coef"]["actual"], indent=2))
print("Listo:", len(municipios), "municipios ->", "lambda/datos.json y sagemaker/modelo.json")
