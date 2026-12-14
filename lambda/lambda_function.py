"""AgroCopilot - Lambda detrás de API Gateway.
Entrada (POST JSON): {"mensaje", "pendiente"?, "fase"?: nino|nina|neutral, "simular"?: 2023, "corte"?: 0-3}
corte = fecha de consulta: 0 = antes del temporal (1 ene), 1 = 1 jul, 2 = 1 ago, 3 = 1 sep.
Salida: {"respuesta", "tarjeta", "detalle", "pendiente", "bedrock", "fuente"}
  tarjeta = respuesta corta para el campesino; detalle = análisis técnico con porcentajes.
"""
import json
import math
import os
import re
import unicodedata
from difflib import get_close_matches
from pathlib import Path

import boto3

D = json.loads((Path(__file__).parent / "datos.json").read_text(encoding="utf-8"))
CULT = D["cultivos"]
MUNS = sorted(D["municipios"], key=len, reverse=True)
ENDPOINT = os.environ.get("AGRO_ENDPOINT")
USAR_BEDROCK = os.environ.get("USAR_BEDROCK", "1") == "1"
FASE_TEXTO = {"nino": "con El Niño pronosticado", "nina": "con La Niña pronosticada",
              "neutral": "en condiciones neutrales", None: "sin pronóstico de El Niño"}
FASES = {"nino": (1.0, 0.0), "nina": (0.0, 1.0), "neutral": (0.0, 0.0)}
MESES = ["p_jun", "p_jul", "p_ago", "p_sep"]
CORTES = {0: "1 de enero", 1: "1 de julio", 2: "1 de agosto", 3: "1 de septiembre"}
NOMBRE_MES = {"p_jun": "junio", "p_jul": "julio", "p_ago": "agosto", "p_sep": "septiembre"}
MES_SECO = 0.5       # un mes con menos de la mitad de su lluvia normal
LLUVIA_BUCKET = os.environ.get("LLUVIA_BUCKET")
LLUVIA_KEY = "agrocopilot/lluvia/actual.json"


def norm(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().upper().strip()


def resolver_municipio(nombre):
    n = norm(nombre)
    n = D["alias"].get(n, n)
    if n in D["municipios"]:
        return n
    return next((m for m in MUNS if m.startswith(n) or n.startswith(m)), None) if n else None


# ---------- Probabilidades: endpoint de SageMaker, con respaldo local ----------
def _p(m, lr, nino, nina):
    c = m["coef"]
    z = (m["intercepto"] + c["log_ratio"] * lr + c["nino"] * nino + c["nina"] * nina
         + c["ln_x_nino"] * lr * nino + c["ln_x_nina"] * lr * nina)
    return 1 / (1 + math.exp(-z))


def prob_local(casos, m):
    out = []
    for c in casos:
        lr = math.log(c["agua_rec"] / c["clim_jjas"])
        pn = c.get("p_nino", m["frecuencia"]["nino"])
        pa = c.get("p_nina", m["frecuencia"]["nina"])
        out.append(pn * _p(m, lr, 1, 0) + pa * _p(m, lr, 0, 1) + (1 - pn - pa) * _p(m, lr, 0, 0))
    return out


def probabilidades(casos, simular):
    """En simulación usa el modelo entrenado solo con años anteriores (local)."""
    if ENDPOINT and not simular:
        try:
            r = boto3.client("sagemaker-runtime").invoke_endpoint(
                EndpointName=ENDPOINT, ContentType="application/json", Body=json.dumps({"casos": casos}))
            return [x["prob_alcanza"] for x in json.loads(r["Body"].read())], "sagemaker"
        except Exception as e:
            print("Endpoint falló, uso coeficientes locales:", e)
    m = D["coef"][str(simular)] if simular else D["coef"]["actual"]
    return prob_local(casos, m), "local"


# ---------- Modelo durante el temporal (con la lluvia que ya cayó) ----------
def prob_temporal(agua, k, clim_mes, obs_mes, m, fase):
    """P(lluvia jun-sep >= agua) sabiendo la lluvia de los primeros k meses (misma fórmula que demo_local/temporal.py)."""
    ya = sum(obs_mes[x] for x in MESES[:k])
    falta = agua - ya
    if falta <= 0:
        return 1.0
    c_obs = sum(clim_mes[x] for x in MESES[:k])
    lr = math.log(falta / sum(clim_mes[x] for x in MESES[k:]))
    anom = math.log((ya + 10) / (c_obs + 10))
    fases = {"nino": [(1.0, 1, 0)], "nina": [(1.0, 0, 1)], "neutral": [(1.0, 0, 0)]}
    f = m["frecuencia"]
    mezcla = fases.get(fase) or [(f["nino"], 1, 0), (f["nina"], 0, 1), (1 - f["nino"] - f["nina"], 0, 0)]
    c, p = m["coef"], 0.0
    for peso, nino, nina in mezcla:
        z = (m["intercepto"] + c["lr"] * lr + c["nino"] * nino + c["nina"] * nina
             + c["lr_nino"] * lr * nino + c["lr_nina"] * lr * nina + c["anom"] * anom)
        p += peso / (1 + math.exp(-z))
    return p


_cache_lluvia = {}


def lluvia_en_vivo():
    """Lluvia de este temporal por municipio, que deja en S3 la Lambda agrocopilot-actualiza-lluvia."""
    if not LLUVIA_BUCKET:
        return None
    import time
    if _cache_lluvia.get("t", 0) > time.time() - 3600:
        return _cache_lluvia["datos"]
    try:
        obj = boto3.client("s3").get_object(Bucket=LLUVIA_BUCKET, Key=LLUVIA_KEY)
        datos = json.loads(obj["Body"].read())
    except Exception as e:
        print("Sin lluvia en vivo:", e)
        datos = None
    _cache_lluvia.update(t=time.time(), datos=datos)
    return datos


def meses_secos(obs, clim, meses):
    """Meses ya observados con menos de la mitad de su lluvia normal (dato observado, no del modelo)."""
    return [(NOMBRE_MES[x], obs[x], clim[x]) for x in meses
            if obs.get(x) is not None and clim.get(x) and obs[x] < MES_SECO * clim[x]]


def aviso_seco(secos, alcanzo="en_curso"):
    """alcanzo: "en_curso" (temporal sin terminar), True/False (ya se sabe si le alcanzó al cultivo), None (sin cultivo)."""
    partes = [f"{n} llovió {o:.0f} mm contra {c:.0f} normales" for n, o, c in secos]
    cola = {"en_curso": "Aunque el total del temporal alcance, una sequía así a media temporada puede dañar la siembra.",
            True: "Aunque el total sí alcanzó, una sequía así a media temporada pudo dañar la siembra.",
            False: "Esa sequía a media temporada contribuyó a que no alcanzara.",
            None: "Una sequía así a media temporada puede dañar la siembra."}[alcanzo]
    return "Ojo: " + "; ".join(partes) + ". " + cola


def en_10(p):
    """De cada 10 años, redondeado hacia abajo para que cuadre con el veredicto (80 % o más = conviene)."""
    return max(0, min(10, math.floor(p * 10 + 1e-9)))


def veredicto(p_min, p_rec):
    if p_rec >= 0.8:
        return "conviene"
    return "riesgoso" if p_min >= 0.8 else "no conviene"


# ---------- Análisis ----------
def analizar(mun, cultivo, fase, simular, corte=0, solo=None):
    m = D["municipios"][mun]
    clima = m["sim"].get(str(simular)) if simular else m
    if simular and not clima:
        return f"No tengo datos de {simular} para {m['nombre']}; prueba otro año.", "local", None
    temporada = simular or D["temporada"]

    obs = None
    if corte:
        if simular:
            obs = clima.get("obs_mes")
            fuente_lluvia = obs and obs.get("fuente")
        else:
            vivo = lluvia_en_vivo()
            if vivo and vivo.get("anio") == temporada and mun in vivo.get("municipios", {}):
                obs = vivo["municipios"][mun]
                fuente_lluvia = f"{vivo['fuente']} (actualizado {vivo['actualizado']})"
        if not obs or any(obs.get(x) is None for x in MESES[:corte]):
            return (f"Todavía no tengo la lluvia del temporal {temporada} hasta el {CORTES[corte]} en {m['nombre']}. "
                    "Elige 'Antes del temporal' o prueba en modo simulación con un año pasado."), "local", None

    if corte:
        coef = D["coef_temporal"][str(simular) if simular else "actual"][str(corte)]
        cm = clima["clim_mes"]
        probs = [prob_temporal(agua, corte, cm, obs, coef, fase)
                 for info in CULT.values() for agua in (info["agua_min"], info["agua_rec"])]
        fuente = "local"
    else:
        pn, pa = FASES.get(fase, (None, None))
        casos = []
        for c, info in CULT.items():
            for agua in (info["agua_min"], info["agua_rec"]):
                caso = {"cultivo": c, "agua_rec": agua, "clim_jjas": clima["clim"]}
                if pn is not None:
                    caso.update(p_nino=pn, p_nina=pa)
                casos.append(caso)
        probs, fuente = probabilidades(casos, simular)
    ev = {}
    for i, c in enumerate(CULT):
        p_min, p_rec = (min(max(p, 0.01), 0.99) for p in probs[2 * i:2 * i + 2])
        ev[c] = {"c": c, "p_min": p_min, "p_rec": p_rec, "v": veredicto(p_min, p_rec), **m["siap"][c]}

    rango = {"conviene": 2, "riesgoso": 1, "no conviene": 0}
    orden = lambda e: (rango[e["v"]], e["local"], e["p_rec"])
    t = ""
    if simular:
        t += f"[SIMULACIÓN: como si fuera {CORTES[corte]} de {simular}, sin ver lo que venía]\n\n"
    if corte:
        ya = sum(obs[x] for x in MESES[:corte])
        normal = sum(clima["clim_mes"][x] for x in MESES[:corte])
        t += (f"Al {CORTES[corte]} ya llovieron {ya:.0f} mm según {fuente_lluvia} "
              f"(lo normal a esa fecha: {normal:.0f} mm). Las probabilidades ya toman en cuenta esa lluvia.\n\n")
        secos_ya = meses_secos(obs, clima["clim_mes"], MESES[:corte])
        if secos_ya:
            t += aviso_seco(secos_ya) + "\n\n"

    if cultivo:
        e = ev[cultivo]
        nom = CULT[cultivo]["nombre"]
        t += (f"Temporal junio-septiembre {temporada} en {m['nombre']} ({FASE_TEXTO.get(fase)}).\n\n"
              f"El {nom} necesita unos {CULT[cultivo]['agua_rec']:.0f} mm para buen rendimiento "
              f"(mínimo {CULT[cultivo]['agua_min']:.0f} mm). Lo típico ahí son {clima['clim']} mm.\n"
              f"Probabilidad de buen rendimiento: {e['p_rec']:.0%}. Probabilidad de juntar el mínimo: {e['p_min']:.0%}.\n"
              f"Veredicto: {e['v'].upper()}.")
        otros = sorted((x for k, x in ev.items() if k != cultivo and x["p_rec"] > e["p_rec"]
                        and x["v"] != "no conviene"), key=orden, reverse=True)[:4]
        if corte >= 2:
            if e["v"] != "conviene":
                t += ("\n\nA estas alturas ya es tarde para cambiar de cultivo. Si ya sembraste y el riesgo es alto, "
                      "considera un riego de auxilio en las semanas secas o asegurar la cosecha.")
        elif otros:
            titulo = ("Si todavía no siembras, considera:" if corte == 1 else
                      "Otros que también te convienen:" if e["v"] == "conviene" else "Mejor considera:")
            t += "\n\n" + titulo + "".join("\n  • " + describir(x) for x in otros)
    else:
        t += (f"Comparación para el temporal {temporada} en {m['nombre']} ({FASE_TEXTO.get(fase)}), "
              f"lluvia típica {clima['clim']} mm:")
        lista = [ev[c] for c in solo] if solo else ev.values()
        t += "".join("\n  • " + describir(x) for x in sorted(lista, key=orden, reverse=True))

    if not corte:
        t += (f"\n\nInicio de lluvias: normalmente cerca del {clima['inicio']}; "
              f"en 8 de cada 10 años arrancan {clima['rango']}. Siembra cuando ya hayan entrado parejo.")
    if cultivo and not simular and not corte and m["calendario"].get(cultivo):
        t += "\n\n" + m["calendario"][cultivo]
    suelo = m["suelo"].get(cultivo or "general")
    if suelo:
        t += "\n\n" + suelo

    if simular:
        x = clima["realidad"]
        t += (f"\n\n----- LO QUE PASÓ EN REALIDAD EN {simular} -----\n"
              f"El Niño ese verano: {x['fase_nino_real']}. Lluvia real: {x['lluvia_real_mm']} mm "
              f"(lo típico eran {clima['clim']} mm; fuente: {x.get('fuente', 'estaciones CONAGUA')}).")
        if cultivo:
            nom = CULT[cultivo]["nombre"]
            t += (f"\nAl {nom} {'SÍ' if x['agua_suficiente'][nom] else 'NO'} le alcanzó para buen rendimiento. "
                  f"La recomendación fue: {ev[cultivo]['v'].upper()}.")
        secos_real = meses_secos(clima.get("obs_mes") or {}, clima["clim_mes"], MESES[corte:]) if clima.get("clim_mes") else []
        if secos_real:
            t += "\n" + aviso_seco(secos_real, x["agua_suficiente"][CULT[cultivo]["nombre"]] if cultivo else None)
    t += f"\n\nDatos: estaciones CONAGUA {clima['periodo']} ({', '.join(m['estaciones'])})"
    if m["sin_estacion_propia"]:
        t += "; no hay estación en tu municipio, usé las más cercanas"
    t += ". Los porcentajes salen de lluvias pasadas; no garantizan la cosecha."

    tarjeta = hacer_tarjeta(m, cultivo, ev, orden, clima, temporada, simular, corte, obs, solo)
    return t, fuente, tarjeta


VEREDICTO_CORTO = {"conviene": "SÍ CONVIENE", "riesgoso": "ES RIESGOSO", "no conviene": "NO CONVIENE"}


def hacer_tarjeta(m, cultivo, ev, orden, clima, temporada, simular, corte, obs, solo=None):
    """Respuesta corta y en palabras sencillas para el campesino. Los porcentajes quedan en el detalle técnico."""
    avisos, consejos = [], []
    nombre = lambda c: CULT[c]["nombre"]
    mun = re.sub(r" (De|Del|La|Las|Los) ", lambda x: " " + x.group(1).lower() + " ", m["nombre"])
    if corte:
        ya = sum(obs[x] for x in MESES[:corte])
        normal = sum(clima["clim_mes"][x] for x in MESES[:corte])
        comp = "más de lo normal" if ya > normal * 1.1 else "menos de lo normal" if ya < normal * 0.9 else "lo normal"
        contexto = f"Hasta el {CORTES[corte]} ya llovió {comp} ({ya:.0f} mm; lo normal son {normal:.0f})."
        secos = meses_secos(obs, clima["clim_mes"], MESES[:corte])
        if secos:
            avisos.append(aviso_seco(secos))
    else:
        contexto = None

    if cultivo:
        e = ev[cultivo]
        v, n_rec = e["v"], en_10(e["p_rec"])
        titulo = f"{nombre(cultivo).capitalize()} en {mun} · temporal {temporada}"
        if v == "conviene":
            frase = f"Sí le alcanza el agua: en {n_rec} de cada 10 años llueve lo que el {nombre(cultivo)} necesita para dar buena cosecha."
        elif v == "riesgoso":
            frase = (f"Es apostado: solo en {n_rec} de cada 10 años llueve lo que el {nombre(cultivo)} necesita para buena cosecha. "
                     "Casi siempre junta lo mínimo, pero rindiendo menos.")
        else:
            frase = f"No conviene: en la mayoría de los años no llueve lo suficiente para el {nombre(cultivo)}."
        otros = sorted((x for k, x in ev.items() if k != cultivo and x["p_rec"] > e["p_rec"] and x["v"] != "no conviene"),
                       key=orden, reverse=True)[:2]
        if corte >= 2:
            if v != "conviene":
                consejos.append("Ya es tarde para cambiar de cultivo: si puedes, dale riego de auxilio en las semanas secas o asegura la cosecha.")
        elif otros and v != "conviene":
            consejos.append("Mejor considera " + " o ".join(f"{nombre(x['c'])} (le alcanza en {en_10(x['p_rec'])} de cada 10 años)" for x in otros) + ".")
        if not corte:
            consejos.append(f"Siembra cuando las lluvias ya hayan entrado parejo (normalmente cerca del {clima['inicio']}).")
    elif solo:
        v = None
        xs = sorted((ev[c] for c in solo), key=lambda x: x["p_rec"], reverse=True)
        titulo = f"¿Qué aguanta más en {mun}? · temporal {temporada}"
        frase = (f"Entre {' y '.join(nombre(c) for c in solo)}, el que mejor aguanta la lluvia de tu zona es el "
                 f"{nombre(xs[0]['c'])}: le alcanza en {en_10(xs[0]['p_rec'])} de cada 10 años.")
        consejos = [f"{nombre(x['c']).capitalize()}: le alcanza en {en_10(x['p_rec'])} de cada 10 años "
                    f"({VEREDICTO_CORTO[x['v']].lower()})." for x in xs]
    else:
        v = None
        titulo = f"¿Qué conviene sembrar en {mun}? · temporal {temporada}"
        mejores = [x for x in sorted(ev.values(), key=orden, reverse=True) if x["v"] == "conviene"][:3]
        frase = ("Lo que mejor aguanta la lluvia de tu zona: " + ", ".join(nombre(x["c"]) for x in mejores) + "."
                 if mejores else "Este temporal ningún cultivo tiene la lluvia asegurada; considera riego de apoyo.")
    if m.get("suelo_aviso"):
        avisos.append(m["suelo_aviso"])

    realidad = None
    if simular and clima.get("realidad"):
        x = clima["realidad"]
        realidad = f"Lo que pasó en {simular}: llovieron {x['lluvia_real_mm']} mm (lo normal eran {clima['clim']})."
        if cultivo:
            realidad += f" Al {nombre(cultivo)} {'sí' if x['agua_suficiente'][nombre(cultivo)] else 'no'} le alcanzó para buena cosecha."
        secos = meses_secos(clima.get("obs_mes") or {}, clima.get("clim_mes") or {}, MESES[corte:])  # sin repetir los ya avisados
        if secos:
            realidad += " " + aviso_seco(secos, x["agua_suficiente"][nombre(cultivo)] if cultivo else None)
    return {"titulo": titulo, "veredicto": v, "etiqueta": VEREDICTO_CORTO.get(v), "frase": frase,
            "contexto": contexto, "consejos": consejos, "avisos": avisos, "realidad": realidad,
            "simulacion": f"Simulación: como si fuera {CORTES[corte]} de {simular}" if simular else None}


def describir(e):
    t = f"{CULT[e['c']]['nombre']}: {e['p_rec']:.0%} de que le alcance el agua"
    if e["rend"]:
        t += f"; rinde ~{e['rend']} t/ha"
        if e["ingreso"]:
            t += f" (valor bruto ~${e['ingreso']:,}/ha)"
        t += ", en tu municipio" if e["local"] else ", promedio en Morelos"
    return t


# ---------- Entender el mensaje ----------
# Formas extra de nombrar cultivos (diminutivos, plurales)
EXTRA_SIN = {"maiz": ["maicito", "maicitos", "maices"], "frijol": ["frijolito", "frijolitos", "frijoles"],
             "sorgo": ["sorguito"], "cacahuate": ["cacahuates", "cacahuatito"], "jitomate": ["jitomates"]}


def cultivos_en(m):
    """Todos los cultivos que menciona el mensaje, en el orden en que aparecen."""
    pares = sorted(((norm(p), c) for c, ps in D["sinonimos"].items() for p in ps + EXTRA_SIN.get(c, [])),
                   key=lambda x: -len(x[0]))
    texto, hallados = f" {m} ", []
    for p, c in pares:                      # los más largos primero: "jitomate" antes que "tomate"
        patron = rf"(?<![A-Z]){re.escape(p)}" + (r"(?![A-Z])" if len(p) <= 4 else "")
        for x in re.finditer(patron, texto):
            hallados.append((x.start(), c))
            texto = texto[:x.start()] + " " * len(p) + texto[x.end():]
    vistos = []
    for _, c in sorted(hallados):
        if c not in vistos:
            vistos.append(c)
    return vistos


# Lo que el campesino dice de su propia tierra (más confiable que el promedio del municipio)
SUELO_DICHO = [
    (r"ARENOS|\bARENA\b|SE SECA (LUEGO|RAPIDO|PRONTO|LUEGUITO)|DELGAD|PEDREG|\bPIEDR|TEPETATE",
     "Dices que tu tierra es arenosa, delgada o se seca rápido: ese tipo de tierra suele retener poca agua. "
     "Te conviene más un cultivo que pida menos agua, como el frijol, y cuidarte de la canícula."),
    (r"BARRIAL|\bBARRO|ARCILL|SE ENCHARCA|TIERRA NEGRA",
     "Dices que tu tierra es barrosa o negra: suele retener bien el agua, pero cuida que no se encharque; "
     "el frijol, el jitomate y el cacahuate lo resienten."),
]


def suelo_dicho(m):
    return next((aviso for patron, aviso in SUELO_DICHO if re.search(patron, m)), None)


def interpretar_local(texto):
    m = norm(texto)
    mun = next((x for x in MUNS if x in m), None)
    palabras = re.findall(r"[A-Z]+", m)
    if not mun:
        mun = next((v for k, v in D["alias"].items() if k in palabras), None)
    if not mun:
        for w in palabras:
            hit = get_close_matches(w, MUNS, n=1, cutoff=0.8) if len(w) >= 4 else None
            if hit:
                mun = hit[0]
                break
    cultivos = cultivos_en(m)
    return {"municipio": mun, "cultivo": cultivos[0] if cultivos else None, "riego": None, "aclaracion": None, "otro": None}


def interpretar(texto):
    if not USAR_BEDROCK:
        return interpretar_local(texto), False
    try:
        from interprete import interpretar as bedrock_interpretar
        d = bedrock_interpretar(texto)
        clave = norm(d["cultivo"]).lower().replace(" ", "_") if d["cultivo"] else None
        d["otro"] = d["cultivo"] if clave and clave not in CULT else None
        d["cultivo"] = clave if clave in CULT else None
        d["municipio"] = resolver_municipio(d["municipio"])
        return d, True
    except Exception as e:
        print("Bedrock no disponible:", e)
        return interpretar_local(texto), False


def redactar(pregunta, analisis):
    from interprete import BEDROCK_CLIENT, MODELO
    r = BEDROCK_CLIENT.converse(
        modelId=MODELO,
        system=[{"text": "Eres AgroCopilot, asistente agrícola de Morelos. Contesta en español sencillo, "
                         "máximo 4 líneas, usando solo el análisis dado. No inventes cifras ni garantices la cosecha."}],
        messages=[{"role": "user", "content": [{"text": f"Pregunta: {pregunta}\n\nAnálisis:\n{analisis}"}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0.2})
    return r["output"]["message"]["content"][0]["text"].strip()


def chat(mensaje, pendiente="", fase=None, simular=None, corte=0):
    pregunta = f"{pendiente} {mensaje}".strip()
    d, con_bedrock = interpretar(pregunta)
    salida = {"respuesta": None, "tarjeta": None, "detalle": None, "pendiente": "", "bedrock": con_bedrock, "fuente": None}
    if not d["municipio"]:
        salida.update(respuesta="¿De qué municipio de Morelos eres?", pendiente=pregunta)
        return salida
    if not d["cultivo"] and d.get("aclaracion") and not d.get("otro"):
        salida.update(respuesta=d["aclaracion"], pendiente=pregunta)
        return salida

    cultivos = cultivos_en(norm(pregunta))
    solo = cultivos if len(cultivos) >= 2 else None            # "¿qué aguanta más, el maíz o el sorgo?"
    analisis, salida["fuente"], tarjeta = analizar(d["municipio"], None if solo else d["cultivo"], fase, simular, corte, solo)
    if d.get("otro"):
        analisis = f"De {d['otro']} no tengo datos de agua; esto es lo que sí puedo comparar.\n\n" + analisis
        if tarjeta:
            tarjeta["avisos"].insert(0, f"De {d['otro']} no tengo datos de agua; te muestro lo que sí puedo comparar.")
    if d.get("riego"):
        analisis += "\n\nOjo: esto solo considera la lluvia (temporal), no tu riego."
        if tarjeta:
            tarjeta["avisos"].append("Esto solo considera la lluvia (temporal), no tu riego.")
    dicho = suelo_dicho(norm(pregunta))
    if dicho:
        analisis += "\n\n" + dicho
        if tarjeta:      # lo que dice de su parcela pesa más que el promedio del municipio
            municipal = D["municipios"][d["municipio"]].get("suelo_aviso")
            tarjeta["avisos"] = [dicho] + [a for a in tarjeta["avisos"] if a != municipal]
    mes = re.search(r"\b(JULIO|AGOSTO|SEPTIEMBRE)\b", norm(pregunta))
    if mes and not corte and tarjeta:
        k = {"JULIO": 1, "AGOSTO": 2, "SEPTIEMBRE": 3}[mes.group(1)]
        tarjeta["avisos"].append(f"Si ya estamos en {mes.group(1).lower()}, elige la fecha de consulta "
                                 f"'{CORTES[k]}' para que tome en cuenta la lluvia que ya cayó.")
    salida["tarjeta"] = tarjeta
    salida["detalle"] = analisis
    if con_bedrock:
        try:
            salida["respuesta"] = redactar(pregunta, analisis)
        except Exception as e:
            print("No se pudo redactar con Bedrock:", e)
            salida["bedrock"] = False
    return salida


CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "content-type",
        "Access-Control-Allow-Methods": "POST,OPTIONS", "Content-Type": "application/json"}


def lambda_handler(event, context):
    if event.get("requestContext", {}).get("http", {}).get("method") == "OPTIONS":
        return {"statusCode": 204, "headers": CORS}
    try:
        body = event.get("body") or "{}"
        datos = json.loads(body) if isinstance(body, str) else body
        mensaje = (datos.get("mensaje") or "").strip()[:500]
        if not mensaje:
            return {"statusCode": 400, "headers": CORS, "body": json.dumps({"error": "Falta 'mensaje'"})}
        simular = int(datos["simular"]) if datos.get("simular") else None
        fase = datos.get("fase") if datos.get("fase") in FASES else None
        corte = int(datos.get("corte") or 0)
        corte = corte if corte in CORTES else 0
        r = chat(mensaje, datos.get("pendiente", ""), fase, simular, corte)
        return {"statusCode": 200, "headers": CORS, "body": json.dumps(r, ensure_ascii=False)}
    except Exception as e:
        print("Error:", repr(e))
        return {"statusCode": 500, "headers": CORS, "body": json.dumps({"error": "Algo falló, intenta de nuevo."})}
