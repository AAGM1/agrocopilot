import unicodedata
from datetime import date
from pathlib import Path

import pandas as pd

RUTA = Path(__file__).resolve().parent.parent / "data"


def normalizar(texto):
    texto = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return texto.upper().strip()


# ---------- 1. Cargar datos ----------
# Clima: una fila por estación CONAGUA y año
df = pd.read_csv(RUTA / "dataset_temporal_morelos.csv", dtype={"clave": str, "cvegeo": str})
df = df[df["calidad_ok"] == 1].copy()
df = df[~(df[["p_jun", "p_jul", "p_ago", "p_sep"]] == 0).any(axis=1)]  # meses con 0 mm = dato faltante
df["mun_norm"] = df["municipio"].map(normalizar)

# Cultivos: agua que necesita cada uno (FAO)
req = pd.read_csv(RUTA / "requerimientos_cultivos.csv", encoding="utf-8-sig")
req["agua_recomendada_mm"] = (req["agua_min_mm"] + req["agua_max_mm"]) / 2  # punto medio = buen rendimiento
REQ = req.set_index("cultivo")
NOMBRES = REQ["nombre"].to_dict()

# Producción real de temporal (SIAP, 2015 en adelante)
siap = pd.read_csv(RUTA / "siap_morelos_temporal_pv.csv", dtype={"cvegeo": str})
siap = siap[siap["anio"] >= 2015]
SIAP_MUN = siap.groupby(["cvegeo", "cultivo"]).agg(
    anios=("anio", "nunique"), rend=("rend_efectivo", "mean"), precio=("precio_mxn", "mean"))
SIAP_EDO = siap.groupby("cultivo").agg(rend=("rend_efectivo", "mean"), precio=("precio_mxn", "mean"))

# Palabras con que el campesino puede nombrar cada cultivo (las más largas primero)
SINONIMOS = {
    "tomate_verde": ["tomate verde", "tomatillo", "tomate de cascara"],
    "jitomate": ["jitomate", "tomate rojo", "tomate"],
    "maiz": ["maiz", "elote"],
    "sorgo": ["sorgo"],
    "frijol": ["frijol"],
    "cacahuate": ["cacahuate", "mani"],
}
MUNICIPIOS = sorted(df["mun_norm"].unique(), key=len, reverse=True)

# ---------- 2. Utilidades de fecha ----------
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def doy_a_fecha(doy, anio):
    fecha = pd.Timestamp(anio, 1, 1) + pd.Timedelta(days=int(round(doy)) - 1)
    return f"{fecha.day} de {MESES[fecha.month - 1]}"


def temporada_objetivo(hoy=None):
    """El próximo temporal (jun-sep). De octubre en adelante ya se habla del año siguiente."""
    hoy = hoy or date.today()
    return hoy.year + 1 if hoy.month >= 10 else hoy.year


def veredicto(p):
    return "conviene" if p >= 0.8 else ("riesgoso" if p >= 0.6 else "no conviene")


# ---------- 3. Evaluar un cultivo en un municipio ----------
def evaluar_cultivo(cultivo, historial, cvegeo):
    r = REQ.loc[cultivo]
    p_min = float((historial["p_jjas"] >= r["agua_min_mm"]).mean())
    p_rec = float((historial["p_jjas"] >= r["agua_recomendada_mm"]).mean())

    nombre_siap = r["cultivo_siap"]
    if (cvegeo, nombre_siap) in SIAP_MUN.index:
        s = SIAP_MUN.loc[(cvegeo, nombre_siap)]
        local = True
    elif nombre_siap in SIAP_EDO.index:
        s = SIAP_EDO.loc[nombre_siap]
        local = False
    else:
        s, local = None, False

    rend = float(s["rend"]) if s is not None else None
    precio = float(s["precio"]) if s is not None else None
    return {
        "cultivo": cultivo,
        "agua_recomendada_mm": int(r["agua_recomendada_mm"]),
        "prob_agua_minima": round(p_min, 2),
        "prob_agua_recomendada": round(p_rec, 2),
        "veredicto": veredicto(p_rec),
        "se_siembra_en_municipio": local,
        "rendimiento_t_ha": round(rend, 1) if rend else None,
        "ingreso_estimado_mxn_ha": int(rend * precio) if rend and precio else None,
    }


def consultar(municipio, cultivo, fase_nino=None, hoy=None, simular=None):
    """
    simular: año pasado (ej. 2023). Responde como si fuera 1 de enero de ese año,
    usando solo años anteriores, y al final compara contra lo que pasó en realidad.
    """
    est_todo = df[df["mun_norm"] == normalizar(municipio)]
    if est_todo.empty:
        return {"error": f"No hay estaciones de CONAGUA para {municipio}."}

    temporada = simular or temporada_objetivo(hoy)
    cvegeo = est_todo["cvegeo"].iloc[0]
    est = est_todo[est_todo["anio"] < simular] if simular else est_todo  # sin ver el futuro

    # Si hay pronóstico de El Niño, usar solo los años con esa misma fase
    historial = est
    if fase_nino == "nino":
        historial = est[est["oni_jja_obs"] >= 0.5]
    elif fase_nino == "nina":
        historial = est[est["oni_jja_obs"] <= -0.5]
    elif fase_nino == "neutral":
        historial = est[est["oni_jja_obs"].between(-0.5, 0.5)]

    principal = evaluar_cultivo(cultivo, historial, cvegeo)

    # Alternativas: todos los demás cultivos, mejores primero
    otros = [evaluar_cultivo(c, historial, cvegeo) for c in REQ.index if c != cultivo]
    otros = [o for o in otros if o["veredicto"] != "no conviene"]
    rango = {"conviene": 2, "riesgoso": 1, "no conviene": 0}
    otros.sort(key=lambda o: (rango[o["veredicto"]], o["se_siembra_en_municipio"],
                              o["prob_agua_recomendada"]), reverse=True)

    # Inicio de lluvias: rango histórico (8 de cada 10 años)
    q10, q50, q90 = est["inicio_doy"].quantile([0.1, 0.5, 0.9])
    rango_tipico = f"entre el {doy_a_fecha(q10, temporada)} y el {doy_a_fecha(q90, temporada)}"

    resultado = {
        "municipio": municipio,
        "temporada": f"junio-septiembre {temporada}",
        "modo": f"simulación (como si fuera 1 de enero de {simular})" if simular else "pronóstico",
        "fase_nino": fase_nino or "sin pronóstico",
        "estaciones": sorted(est_todo["estacion"].unique().tolist()),
        "periodo_historial": f"{int(historial['anio'].min())}-{int(historial['anio'].max())}",
        "anios_historial": int(historial["anio"].nunique()),
        "lluvia_tipica_mm": int(historial["p_jjas"].median()),
        "inicio_lluvias_tipico": doy_a_fecha(q50, temporada),
        "inicio_lluvias_rango": rango_tipico,
        "_q10_q90": (float(q10), float(q90)),
        "cultivo_pedido": principal,
        "alternativas": otros[:4],
    }

    # En simulación: lo que pasó en realidad ese año
    if simular:
        real = est_todo[est_todo["anio"] == simular]
        if not real.empty:
            lluvia_real = float(real["p_jjas"].median())
            fase_real = real["oni_jja_obs"].iloc[0]
            inicio_real = real["inicio_doy"].median()
            resultado["realidad"] = {
                "inicio_lluvias_real": doy_a_fecha(inicio_real, simular) if pd.notna(inicio_real) else None,
                "inicio_dentro_del_rango": bool(q10 <= inicio_real <= q90) if pd.notna(inicio_real) else None,
                "lluvia_real_mm": int(lluvia_real),
                "fase_nino_real": "El Niño" if fase_real >= 0.5 else ("La Niña" if fase_real <= -0.5 else "neutral"),
                "agua_suficiente": {NOMBRES[c]: bool(lluvia_real >= REQ.loc[c, "agua_recomendada_mm"])
                                    for c in REQ.index},
            }
    return resultado


# ---------- 4. Lo que hará Bedrock (aquí, una plantilla de texto) ----------
FASE_TEXTO = {"nino": "con El Niño pronosticado", "nina": "con La Niña pronosticada",
              "neutral": "en condiciones neutrales", "sin pronóstico": "sin pronóstico de El Niño"}


def describir(c):
    texto = f"{NOMBRES[c['cultivo']]}: le alcanza el agua el {c['prob_agua_recomendada']:.0%} de los años"
    if c["rendimiento_t_ha"]:
        donde = "en tu municipio" if c["se_siembra_en_municipio"] else "promedio en Morelos"
        texto += f"; rinde ~{c['rendimiento_t_ha']} t/ha"
        if c["ingreso_estimado_mxn_ha"]:
            texto += f" (valor bruto ~${c['ingreso_estimado_mxn_ha']:,}/ha)"
        texto += f", {donde}"
    return texto


def responder(r):
    if "error" in r:
        return r["error"]
    c = r["cultivo_pedido"]
    texto = ""
    if r["modo"] != "pronóstico":
        texto += f"[MODO {r['modo'].upper()}]\n"
        if r["fase_nino"] != "sin pronóstico":
            texto += "(Ojo: la fase de El Niño la elegiste tú; si es la que realmente ocurrió, es información del futuro.)\n"
        texto += "\n"
    texto += (
        f"Temporal {r['temporada']} en {r['municipio']} ({FASE_TEXTO[r['fase_nino']]}).\n\n"
        f"Para un buen rendimiento, el {NOMBRES[c['cultivo']]} necesita unos {c['agua_recomendada_mm']} mm "
        f"de lluvia en el temporal. En los registros de {r['periodo_historial']} ({r['anios_historial']} temporadas) "
        f"eso se cumplió el {c['prob_agua_recomendada']:.0%} de los años. "
        f"Lo típico ahí son {r['lluvia_tipica_mm']} mm.\n\n"
        f"Veredicto para {NOMBRES[c['cultivo']]}: {c['veredicto'].upper()}."
    )
    if c["veredicto"] != "conviene":
        texto += f" (Con el mínimo de agua sobrevive el {c['prob_agua_minima']:.0%} de los años, pero con menor rendimiento.)"

    mejores = [a for a in r["alternativas"] if a["prob_agua_recomendada"] > c["prob_agua_recomendada"]]
    if c["veredicto"] == "conviene":
        titulo = "Otros cultivos que también te convienen"
        lista = [a for a in r["alternativas"] if a["veredicto"] == "conviene"]
    else:
        titulo = "Mejor considera estos cultivos"
        lista = mejores
    if lista:
        texto += f"\n\n{titulo}:\n" + "\n".join(f"  • {describir(a)}" for a in lista)
        if any(not a["se_siembra_en_municipio"] for a in lista):
            texto += "\n  (Los marcados como 'promedio en Morelos' casi no se siembran de temporal en tu municipio.)"
        texto += "\n  (Valor bruto = rendimiento x precio medio rural del SIAP, sin descontar costos.)"
    elif c["veredicto"] != "conviene":
        texto += "\n\nNinguno de los cultivos que conozco aguanta mejor en tu zona este temporal; considera riego de apoyo."

    texto += (f"\n\nInicio de lluvias: normalmente cerca del {r['inicio_lluvias_tipico']}; "
              f"en 8 de cada 10 años arrancan {r['inicio_lluvias_rango']}.")
    texto += " Siembra cuando ya hayan entrado parejo."

    if "realidad" in r:
        x = r["realidad"]
        c_nombre = NOMBRES[c["cultivo"]]
        suficiente = x["agua_suficiente"][c_nombre]
        texto += (f"\n\n----- LO QUE PASÓ EN REALIDAD EN {r['temporada'].split()[-1]} -----\n"
                  f"Fase de El Niño ese verano: {x['fase_nino_real']}.\n"
                  f"Lluvia real del temporal: {x['lluvia_real_mm']} mm (lo típico eran {r['lluvia_tipica_mm']} mm).\n")
        if x["inicio_lluvias_real"]:
            dentro = "dentro" if x["inicio_dentro_del_rango"] else "FUERA"
            texto += f"Inicio real de lluvias: {x['inicio_lluvias_real']} ({dentro} del rango que se le dio).\n"
        texto += (f"Al {c_nombre} {'SÍ' if suficiente else 'NO'} le alcanzó el agua para buen rendimiento. "
                  f"La recomendación fue: {c['veredicto'].upper()}.")
    texto += f"\n\nEstaciones CONAGUA usadas: {', '.join(r['estaciones'])}."
    return texto


# ---------- 5. Entender el mensaje (en producción lo hace Bedrock) ----------
def detectar_cultivo(m):
    for cultivo, palabras in SINONIMOS.items():
        if any(normalizar(p) in m for p in palabras):
            return cultivo
    return None


def chat(mensaje, fase_nino=None, simular=None):
    m = normalizar(mensaje)
    municipio = next((mu for mu in MUNICIPIOS if mu in m), None)
    if not municipio:
        return "¿De qué municipio de Morelos eres?"

    cultivo = detectar_cultivo(m)
    if cultivo:
        return responder(consultar(municipio.title(), cultivo, fase_nino=fase_nino, simular=simular))

    # Cultivo desconocido: recomendar lo que sí conviene en su municipio
    base = consultar(municipio.title(), "maiz", fase_nino=fase_nino, simular=simular)
    todos = [base["cultivo_pedido"]] + base["alternativas"]
    rango = {"conviene": 2, "riesgoso": 1, "no conviene": 0}
    todos = sorted(todos, key=lambda o: (rango[o["veredicto"]], o["se_siembra_en_municipio"],
                                         o["prob_agua_recomendada"]), reverse=True)
    return (
        f"Todavía no tengo datos de ese cultivo. Para el temporal {base['temporada']} en {municipio.title()} "
        f"({FASE_TEXTO[base['fase_nino']]}), estos son los que mejor aguantan "
        f"(registros {base['periodo_historial']}):\n\n" + "\n".join(f"  • {describir(o)}" for o in todos)
    )