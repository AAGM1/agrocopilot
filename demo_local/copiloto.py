import re
import unicodedata
from difflib import get_close_matches
from datetime import date
from pathlib import Path

import pandas as pd

import numpy as np

from interprete import BEDROCK_CLIENT, MODELO, interpretar
from modelo import probabilidades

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

# Qué estaciones usa cada municipio: propias y vecinas (36 municipios)
MAPA = pd.read_csv(RUTA / "municipio_estaciones.csv", dtype={"clave": str, "cvegeo": str})
MAPA["mun_norm"] = MAPA["municipio"].map(normalizar)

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
    "maiz": ["maiz", "elote", "mais", "mahiz", "milpa"],
    "sorgo": ["sorgo"],
    "frijol": ["frijol"],
    "cacahuate": ["cacahuate", "mani"],
}
MUNICIPIOS = sorted(MAPA["mun_norm"].unique(), key=len, reverse=True)
ALIAS_MUN = {"JONACATEPEC": "JONACATEPEC DE LEANDRO VALLE", "TLALTIZAPAN": "TLALTIZAPAN DE ZAPATA",
             "ZACUALPAN": "ZACUALPAN DE AMILPAS", "CUERNA": "CUERNAVACA", "ZACA": "ZACATEPEC",
             "YAUTE": "YAUTEPEC", "JIUTE": "JIUTEPEC", "XOCHI": "XOCHITEPEC", "TEPOZ": "TEPOZTLAN",
             "YECA": "YECAPIXTLA", "TLAQUI": "TLAQUILTENANGO", "TLALTI": "TLALTIZAPAN DE ZAPATA"}


def resolver_municipio(nombre):
    """Convierte cualquier forma del nombre al municipio del mapa de estaciones."""
    n = normalizar(nombre or "")
    n = ALIAS_MUN.get(n, n)
    if n in MUNICIPIOS:
        return n
    return next((m for m in MUNICIPIOS if m.startswith(n) or n.startswith(m)), None) if n else None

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


def veredicto(p_min, p_rec):
    if p_rec >= 0.8:
        return "conviene"
    return "riesgoso" if p_min >= 0.8 else "no conviene"


# ---------- 3. Evaluar un cultivo en un municipio ----------
def evaluar_cultivo(cultivo, clima, cvegeo):
    """clima = {clim_jjas, p_nino, p_nina, hasta}: la probabilidad sale del modelo logístico."""
    r = REQ.loc[cultivo]
    base = {k: clima[k] for k in ("clim_jjas", "p_nino", "p_nina") if clima.get(k) is not None}
    p_min, p_rec = probabilidades([dict(base, agua_rec=float(r["agua_min_mm"])),
                                   dict(base, agua_rec=float(r["agua_recomendada_mm"]))],
                                  hasta=clima.get("hasta")) if not clima.get("corte") else (None, None)
    if clima.get("corte"):
        import temporal
        tc = clima["temporal"]
        args = (cultivo, clima["corte"], tc["clim"], tc["obs"], clima.get("fase"), clima.get("hasta"))
        p_min = temporal.probabilidad(*args, agua=float(r["agua_min_mm"]))[0]
        p_rec = temporal.probabilidad(*args)[0]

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
        "veredicto": veredicto(p_min, p_rec),
        "se_siembra_en_municipio": local,
        "rendimiento_t_ha": round(rend, 1) if rend else None,
        "ingreso_estimado_mxn_ha": int(rend * precio) if rend and precio else None,
    }


def consultar(municipio, cultivo, fase_nino=None, hoy=None, simular=None, corte=0):
    """
    simular: año pasado (ej. 2023). Responde como si fuera 1 de enero de ese año,
    usando solo años anteriores, y al final compara contra lo que pasó en realidad.
    """
    mun = resolver_municipio(municipio)
    asignadas = MAPA[MAPA["mun_norm"] == mun] if mun else MAPA.iloc[0:0]
    if asignadas.empty:
        return {"error": f"No tengo datos de lluvia para {municipio}."}
    municipio = asignadas["municipio"].iloc[0].title()
    est_todo = df[df["clave"].isin(asignadas["clave"])]

    temporada = simular or temporada_objetivo(hoy)
    cvegeo = asignadas["cvegeo"].iloc[0]
    est = est_todo[est_todo["anio"] < simular] if simular else est_todo  # sin ver el futuro
    historial = est

    # Lluvia típica del municipio: promedio ponderado (IDW) de sus estaciones
    por_est = est.groupby("clave")["p_jjas"].agg(["mean", "size"])
    dist = asignadas.set_index("clave")["distancia_km"].reindex(por_est.index)
    peso = por_est["size"] / np.maximum(dist, 3) ** 2
    clim = float((por_est["mean"] * peso).sum() / peso.sum())

    # El Niño ya no recorta el historial: entra al modelo como probabilidad
    fases = {"nino": (1.0, 0.0), "nina": (0.0, 1.0), "neutral": (0.0, 0.0)}
    p_nino, p_nina = fases.get(fase_nino, (None, None))
    clima = {"clim_jjas": clim, "p_nino": p_nino, "p_nina": p_nina, "hasta": simular}
    info_corte = {}
    if corte:
        import temporal
        if not simular:
            return {"error": "Para consultar durante el temporal necesito la lluvia de este año, que todavía no tengo conectada. Por ahora pruébalo en modo simulación (elige un año pasado)."}
        cm, obs = temporal.lluvia_municipio(mun, simular)
        if obs is None:
            return {"error": f"No tengo la lluvia de {simular} en {municipio}."}
        clima.update(corte=corte, temporal={"clim": cm, "obs": obs}, fase=fase_nino)
        meses = temporal.MESES[:corte]
        info_corte = {"corte": corte, "fecha_consulta": temporal.CORTES[corte], "fuente_lluvia": obs["fuente"],
                      "lluvia_ya": sum(obs[m] for m in meses), "lluvia_normal_ya": sum(cm[m] for m in meses)}

    principal = evaluar_cultivo(cultivo, clima, cvegeo)

    # Alternativas: todos los demás cultivos, mejores primero
    otros = [evaluar_cultivo(c, clima, cvegeo) for c in REQ.index if c != cultivo]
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
        "modo": (f"simulación (como si fuera {info_corte.get('fecha_consulta', '1 de enero')} de {simular})" if simular else "pronóstico"),
        "fase_nino": fase_nino or "sin pronóstico",
        "estaciones": [e.estacion.title() + ("" if e.tipo == "propia" else f" (vecina, {e.distancia_km} km)")
                       for e in asignadas.itertuples()],
        "sin_estacion_propia": not (asignadas["tipo"] == "propia").any(),
        "periodo_historial": f"{int(historial['anio'].min())}-{int(historial['anio'].max())}",
        "anios_historial": int(historial["anio"].nunique()),
        "lluvia_tipica_mm": int(clim),
        "inicio_lluvias_tipico": doy_a_fecha(q50, temporada),
        "inicio_lluvias_rango": rango_tipico,
        "_q10_q90": (float(q10), float(q90)),
        "_historial": historial,
        "cultivo_pedido": principal,
        "alternativas": otros[:4],
        **info_corte,
    }

    # En simulación: lo que pasó en realidad ese año
    if simular:
        real = est_todo[est_todo["anio"] == simular]
        if not real.empty:
            pr = real.groupby("clave")["p_jjas"].mean()
            w = 1 / np.maximum(dist.reindex(pr.index).fillna(3), 3) ** 2
            lluvia_real = float((pr * w).sum() / w.sum())
            fase_real = real["oni_jja_obs"].iloc[0]
            inicio_real = real["inicio_doy"].median()
            resultado["realidad"] = {
                "inicio_lluvias_real": doy_a_fecha(inicio_real, simular) if pd.notna(inicio_real) else None,
                "inicio_dentro_del_rango": bool(q10 <= inicio_real <= q90) if pd.notna(inicio_real) else None,
                "lluvia_real_mm": int(lluvia_real),
                "fase_nino_real": "El Niño" if fase_real >= 0.5 else ("La Niña" if fase_real <= -0.5 else "neutral"),
                "agua_suficiente": {NOMBRES[c]: bool(lluvia_real >= REQ.loc[c, "agua_recomendada_mm"])
                                    for c in REQ.index},
                "fuente": "estaciones CONAGUA",
            }
        else:  # año sin CLICOM (2026): lo que pasó según CHIRPS
            import temporal
            _, o = temporal.lluvia_municipio(mun, simular)
            if o:
                lluvia_real = sum(o[m] for m in temporal.MESES)
                resultado["realidad"] = {
                    "inicio_lluvias_real": None, "inicio_dentro_del_rango": None,
                    "lluvia_real_mm": int(lluvia_real),
                    "fase_nino_real": temporal.FASE_RECIENTE.get(simular, "sin dato"),
                    "agua_suficiente": {NOMBRES[c]: bool(lluvia_real >= REQ.loc[c, "agua_recomendada_mm"])
                                        for c in REQ.index},
                    "fuente": o["fuente"],
                }
    return resultado


# ---------- 4. Lo que hará Bedrock (aquí, una plantilla de texto) ----------
FASE_TEXTO = {"nino": "con El Niño pronosticado", "nina": "con La Niña pronosticada",
              "neutral": "en condiciones neutrales", "sin pronóstico": "sin pronóstico de El Niño"}


def describir(c):
    texto = f"{NOMBRES[c['cultivo']]}: {c['prob_agua_recomendada']:.0%} de probabilidad de que le alcance el agua"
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
        f"de lluvia en el temporal. Según el modelo (entrenado con {r['periodo_historial']} en estaciones de Morelos), "
        f"la probabilidad de que se junte esa lluvia es de {c['prob_agua_recomendada']:.0%}. "
        f"Lo típico ahí son {r['lluvia_tipica_mm']} mm.\n\n"
        f"Veredicto para {NOMBRES[c['cultivo']]}: {c['veredicto'].upper()}."
    )
    if c["veredicto"] != "conviene":
        texto += f" (La probabilidad de juntar el mínimo de agua es de {c['prob_agua_minima']:.0%}, con menor rendimiento.)"

    if r.get("corte"):
        texto += (f"\n\nAl {r['fecha_consulta']} ya llovieron {r['lluvia_ya']:.0f} mm según {r['fuente_lluvia']} "
                  f"(lo normal a esa fecha: {r['lluvia_normal_ya']:.0f} mm). "
                  "Las probabilidades ya toman en cuenta esa lluvia.")
    mejores = [a for a in r["alternativas"] if a["prob_agua_recomendada"] > c["prob_agua_recomendada"]]
    if c["veredicto"] == "conviene":
        titulo = "Otros cultivos que también te convienen"
        lista = [a for a in r["alternativas"] if a["veredicto"] == "conviene"]
    else:
        titulo = "Mejor considera estos cultivos"
        lista = mejores
    if r.get("corte", 0) >= 2:
        lista = []
        if c["veredicto"] != "conviene":
            texto += ("\n\nA estas alturas ya es tarde para cambiar de cultivo. Si ya sembraste y el riesgo es alto, "
                      "considera un riego de auxilio en las semanas secas o asegurar la cosecha.")
    elif r.get("corte") == 1:
        titulo = "Si todavía no siembras, considera"
    if lista:
        texto += f"\n\n{titulo}:\n" + "\n".join(f"  • {describir(a)}" for a in lista)
        if any(not a["se_siembra_en_municipio"] for a in lista):
            texto += "\n  (Los marcados como 'promedio en Morelos' casi no se siembran de temporal en tu municipio.)"
        texto += "\n  (Valor bruto = rendimiento x precio medio rural del SIAP, sin descontar costos.)"
    elif c["veredicto"] != "conviene" and r.get("corte", 0) < 2:
        texto += "\n\nNinguno de los cultivos que conozco aguanta mejor en tu zona este temporal; considera riego de apoyo."

    if not r.get("corte"):
        texto += (f"\n\nInicio de lluvias: normalmente cerca del {r['inicio_lluvias_tipico']}; "
                  f"en 8 de cada 10 años arrancan {r['inicio_lluvias_rango']}.")
        texto += " Siembra cuando ya hayan entrado parejo."

    if "realidad" in r:
        x = r["realidad"]
        c_nombre = NOMBRES[c["cultivo"]]
        suficiente = x["agua_suficiente"][c_nombre]
        texto += (f"\n\n----- LO QUE PASÓ EN REALIDAD EN {r['temporada'].split()[-1]} -----\n"
                  f"Fase de El Niño ese verano: {x['fase_nino_real']}.\n"
                  f"Lluvia real del temporal: {x['lluvia_real_mm']} mm (lo típico eran {r['lluvia_tipica_mm']} mm; "
                  f"fuente: {x.get('fuente', 'estaciones CONAGUA')}).\n")
        if x["inicio_lluvias_real"]:
            dentro = "dentro" if x["inicio_dentro_del_rango"] else "FUERA"
            texto += f"Inicio real de lluvias: {x['inicio_lluvias_real']} ({dentro} del rango que se le dio).\n"
        texto += (f"Al {c_nombre} {'SÍ' if suficiente else 'NO'} le alcanzó el agua para buen rendimiento. "
                  f"La recomendación fue: {c['veredicto'].upper()}.")
    texto += "\n\nLos porcentajes se estiman con lluvias pasadas; no garantizan lo que pasará este año."
    if r.get("sin_estacion_propia"):
        texto += "\n\nNo hay estación en tu municipio; usé las más cercanas."
    texto += f"\n\nEstaciones CONAGUA usadas: {', '.join(r['estaciones'])}."
    return texto


# ---------- 5. Entender el mensaje (en producción lo hace Bedrock) ----------
def detectar_cultivo(m):
    for cultivo, palabras in SINONIMOS.items():
        if any(normalizar(p) in m for p in palabras):
            return cultivo
    return None


def parecido(mensaje, opciones, minimo):
    """Busca en el mensaje algo escrito casi igual a alguna de las opciones."""
    palabras = re.findall(r"[A-Z]+", mensaje)
    for largo in (4, 3, 2, 1):  # nombres de varias palabras primero
        for i in range(len(palabras) - largo + 1):
            trozo = " ".join(palabras[i:i + largo])
            if len(trozo) < 4:
                continue
            igual = get_close_matches(trozo, opciones, n=1, cutoff=minimo)
            if igual:
                return igual[0]
    return None


def chat_local(mensaje, fase_nino=None, simular=None, corte=0):
    """Respaldo sin Bedrock: tolera faltas de ortografía."""
    m = normalizar(mensaje)
    municipio = next((mu for mu in MUNICIPIOS if mu in m), None) or parecido(m, MUNICIPIOS, 0.8)
    if not municipio:
        municipio = next((v for k, v in ALIAS_MUN.items() if re.search(rf"\b{k}\b", m)), None)
    if not municipio:
        return "¿De qué municipio de Morelos eres?"

    cultivo = detectar_cultivo(m)
    if not cultivo:
        nombres = {normalizar(p): c for c, lista in SINONIMOS.items() for p in lista}
        hallado = parecido(m, list(nombres), 0.75)
        cultivo = nombres.get(hallado)
    if cultivo not in REQ.index:
        cultivo = None
    return analizar(municipio.title(), cultivo, fase_nino, simular, corte)


# ---------- Suelo en zonas de temporal (INEGI edafología 1:250,000 Serie II + USV Serie VIII) ----------
# Informativo: en pruebas fuera de muestra contra el SIAP el suelo no mejoró la predicción,
# así que NO cambia la probabilidad ni el veredicto, que son por lluvia.
RUTA_SUELO = RUTA / "suelo_temporal_morelos.csv"
SUELOS = (pd.read_csv(RUTA_SUELO, dtype={"cvegeo": str}, encoding="utf-8").set_index("cvegeo")
          if RUTA_SUELO.exists() else None)

NOTA_TEXTURA = {
    "gruesa": "es arenoso: suele drenar rápido y retener poca agua",
    "media": "es de textura media: en general equilibra bien agua y aire",
    "fina": "es arcilloso: suele retener bien el agua, pero puede encharcarse",
}
AVISO_CULTIVO = {
    ("cacahuate", "fina"): "Al cacahuate le cuesta en suelo arcilloso y se pierden vainas al cosechar.",
    ("jitomate", "fina"): "Cuiden el drenaje, el jitomate no aguanta encharcamientos.",
    ("frijol", "fina"): "Cuiden el drenaje, el frijol no aguanta encharcamientos.",
}
AVISO_SUELO = {
    "Leptosol": "El leptosol suele ser delgado o pedregoso; revisen la profundidad antes de sembrar.",
    "Durisol": "El durisol puede tener una capa endurecida que frena las raíces.",
    "Calcisol": "El calcisol suele tener mucha cal; conviene un análisis de suelo.",
}


def nota_suelo(municipio, cultivo=None):
    """Texto sobre el suelo donde se siembra de temporal. No cambia el veredicto."""
    if SUELOS is None:
        return ""
    asignadas = MAPA[MAPA["mun_norm"] == resolver_municipio(municipio)]
    if asignadas.empty:
        return ""
    cve = str(asignadas["cvegeo"].iloc[0]).zfill(5)
    if cve not in SUELOS.index:
        return ""
    s = SUELOS.loc[cve]
    donde = "en las tierras de temporal del municipio" if s["mascara"] == "temporal" else "en el municipio"
    textura = max(NOTA_TEXTURA, key=lambda t: s[f"pct_textura_{t}"])
    texto = (f"\n\nSuelo {donde}: predomina {s['suelo_1']} ({s['pct_suelo_1']:.0f}%), "
             f"seguido de {s['suelo_2']} ({s['pct_suelo_2']:.0f}%). "
             f"Mayormente {NOTA_TEXTURA[textura]}.")
    if s["predominio_suelo_grueso_o_somero"]:
        partes = [f"{s['pct_somero']:.0f}% es tierra delgada (roca a menos de 50 cm)" if s["pct_somero"] >= 5 else "",
                  f"{s['pct_grueso']:.0f}% es tierra arenosa" if s["pct_grueso"] >= 5 else ""]
        texto += (f" Ojo: {' y '.join(p for p in partes if p)}. Ese tipo de tierra suele retener poca agua; "
                  "en una canícula o racha seca, el cultivo puede resentirla antes.")
    for aviso in (AVISO_SUELO.get(s["suelo_1"]), AVISO_CULTIVO.get((cultivo, textura))):
        if aviso:
            texto += " " + aviso
    return texto + " Es un dato regional (INEGI 1:250,000), no de tu parcela, y no cambia la probabilidad de lluvia."


# ---------- Calendario de siembra ----------
CICLO_DIAS = {"maiz": 120, "frijol": 90, "sorgo": 120,
              "jitomate": 120, "tomate_verde": 110, "cacahuate": 120}  # orientativos, ajústalos

# (columna, día del año en que empieza el mes, día en que termina)
DIAS_MES = [("p_jun", 152, 181), ("p_jul", 182, 212), ("p_ago", 213, 243), ("p_sep", 244, 273)]

# Meses (1-12) en que el precio suele estar alto, por cultivo.
# LLÉNALO con datos del SIAP; si un cultivo no está aquí, no se dice nada de temporada alta.
# Ejemplo: "frijol": [10, 11, 12]
MESES_PRECIO_ALTO = {
}


def prob_ciclo(historial, mm, ini, dias):
    """Probabilidad de juntar mm de lluvia entre el día ini y ini+dias."""
    fin = ini + dias - 1
    lluvia = sum(historial[col] * max(0, min(fin, b) - max(ini, a) + 1) / (b - a + 1)
                 for col, a, b in DIAS_MES)
    anios = historial["anio"].nunique()
    p = (float((lluvia >= mm).mean()) * anios + 1) / (anios + 2)
    return min(max(p, 0.01), 0.99)


def nota_calendario(historial, cultivo, temporada):
    if cultivo not in CICLO_DIAS or cultivo not in REQ.index:
        return ""
    mm = REQ.loc[cultivo, "agua_recomendada_mm"]
    dias = CICLO_DIAS[cultivo]
    cands = [(doy, prob_ciclo(historial, mm, doy, dias)) for doy in range(152, 213, 7)]  # 1 jun - 31 jul
    mejor = max(p for _, p in cands)
    buenas = [d for d, p in cands if p >= mejor - 0.05]
    desde, hasta = min(buenas), max(buenas)

    ventana = (f"alrededor del {doy_a_fecha(desde, temporada)}" if desde == hasta else
               f"entre el {doy_a_fecha(desde, temporada)} y el {doy_a_fecha(hasta, temporada)}")
    texto = (f"\n\nCalendario para {NOMBRES[cultivo]}: lo mejor es sembrar {ventana} "
             f"(en esa ventana, {mejor:.0%} de los años juntó el agua durante el ciclo de ~{dias} días).")

    altos = MESES_PRECIO_ALTO.get(cultivo)
    if altos:
        mes_cosecha = (pd.Timestamp(temporada, 1, 1) + pd.Timedelta(days=hasta + dias - 1)).month
        nombres = ", ".join(MESES[m - 1] for m in altos)
        if mes_cosecha in altos:
            texto += f" Cosecharías en {MESES[mes_cosecha - 1]}, cuando el precio suele estar alto ({nombres})."
        else:
            texto += (f" Ojo: el precio suele estar más alto en {nombres}, "
                      f"pero con esa siembra cosecharías en {MESES[mes_cosecha - 1]}.")
    return texto

def analizar(municipio, cultivo, fase_nino=None, simular=None, corte=0):
    if cultivo:
        r = consultar(municipio, cultivo, fase_nino=fase_nino, simular=simular, corte=corte)
        if "error" in r:
            return r["error"]
        return (responder(r) + nota_suelo(municipio, cultivo)
                + ("" if corte else nota_calendario(r["_historial"], cultivo, simular or temporada_objetivo())))

    # Sin cultivo o sin datos de él: recomendar lo que sí conviene en su municipio
    base = consultar(municipio, "maiz", fase_nino=fase_nino, simular=simular, corte=corte)
    if "error" in base:
        return base["error"]
    todos = [base["cultivo_pedido"]] + base["alternativas"]
    rango = {"conviene": 2, "riesgoso": 1, "no conviene": 0}
    todos = sorted(todos, key=lambda o: (rango[o["veredicto"]], o["se_siembra_en_municipio"],
                                         o["prob_agua_recomendada"]), reverse=True)
    return (
        f"No identifiqué un cultivo del que tenga datos. Para el temporal {base['temporada']} en {municipio} "
        f"({FASE_TEXTO[base['fase_nino']]}), esta es la comparación "
        f"(registros {base['periodo_historial']}):\n\n" + "\n".join(f"  • {describir(o)}" for o in todos)
        + nota_suelo(municipio)
    )


def redactar(pregunta, analisis):
    """Bedrock resume en palabras sencillas; los números salen del análisis."""
    respuesta = BEDROCK_CLIENT.converse(
        modelId=MODELO,
        system=[{"text": "Eres AgroCopilot, asistente agrícola de Morelos. Contesta la pregunta "
                         "en español sencillo y máximo 4 líneas, usando solo el análisis dado. "
                         "No inventes cifras ni consejos, y no garantices la cosecha."}],
        messages=[{"role": "user", "content": [{"text":
            f"Pregunta: {pregunta}\n\nAnálisis:\n{analisis}"}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0.2},
    )
    return respuesta["output"]["message"]["content"][0]["text"].strip()


_pendiente = ""  

def chat(mensaje, fase_nino=None, simular=None, corte=0):
    global _pendiente
    pregunta = f"{_pendiente} {mensaje}".strip()
    try:
        datos = interpretar(pregunta)
    except Exception as error:
        print("Bedrock no disponible:", error)
        return "[Sin conexión a Bedrock]\n\n" + chat_local(pregunta, fase_nino, simular, corte)

    municipio = resolver_municipio(datos["municipio"])
    municipio = municipio.title() if municipio else None
    cultivo = datos["cultivo"]
    if not municipio:
        _pendiente = pregunta
        return "¿De qué municipio de Morelos eres?"
    if not cultivo and datos["aclaracion"]:
        _pendiente = pregunta
        return datos["aclaracion"]
    _pendiente = ""

    # "tomate verde" -> "tomate_verde"; si no hay datos del cultivo queda en None
    clave = normalizar(cultivo).lower().replace(" ", "_") if cultivo else None
    if clave not in REQ.index:
        clave = None

    analisis = analizar(municipio, clave, fase_nino, simular, corte)
    if datos["riego"]:
        analisis += "\n\nOjo: este análisis solo considera la lluvia (temporal), no tu riego."
    try:
        return f"{redactar(pregunta, analisis)}\n\n----- DETALLE -----\n{analisis}"
    except Exception as error:
        print("No se pudo redactar con Bedrock:", error)
        return analisis