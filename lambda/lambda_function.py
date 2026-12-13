"""AgroCopilot - Lambda detrás de API Gateway.
Entrada (POST JSON): {"mensaje", "pendiente"?, "fase"?: nino|nina|neutral, "simular"?: 2023}
Salida: {"respuesta", "detalle", "pendiente", "bedrock", "fuente"}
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


def veredicto(p_min, p_rec):
    if p_rec >= 0.8:
        return "conviene"
    return "riesgoso" if p_min >= 0.8 else "no conviene"


# ---------- Análisis ----------
def analizar(mun, cultivo, fase, simular):
    m = D["municipios"][mun]
    clima = m["sim"].get(str(simular)) if simular else m
    if simular and not clima:
        return f"No tengo datos de {simular} para {m['nombre']}; prueba otro año.", "local"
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
    temporada = simular or D["temporada"]
    t = ""
    if simular:
        t += f"[SIMULACIÓN: como si fuera 1 de enero de {simular}, sin ver ese año]\n\n"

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
        if otros:
            t += "\n\n" + ("Otros que también te convienen:" if e["v"] == "conviene" else "Mejor considera:")
            t += "".join("\n  • " + describir(x) for x in otros)
    else:
        t += (f"Comparación para el temporal {temporada} en {m['nombre']} ({FASE_TEXTO.get(fase)}), "
              f"lluvia típica {clima['clim']} mm:")
        t += "".join("\n  • " + describir(x) for x in sorted(ev.values(), key=orden, reverse=True))

    t += (f"\n\nInicio de lluvias: normalmente cerca del {clima['inicio']}; "
          f"en 8 de cada 10 años arrancan {clima['rango']}. Siembra cuando ya hayan entrado parejo.")
    if cultivo and not simular and m["calendario"].get(cultivo):
        t += "\n\n" + m["calendario"][cultivo]
    suelo = m["suelo"].get(cultivo or "general")
    if suelo:
        t += "\n\n" + suelo

    if simular:
        x = clima["realidad"]
        t += (f"\n\n----- LO QUE PASÓ EN REALIDAD EN {simular} -----\n"
              f"El Niño ese verano: {x['fase_nino_real']}. Lluvia real: {x['lluvia_real_mm']} mm "
              f"(lo típico eran {clima['clim']} mm).")
        if cultivo:
            nom = CULT[cultivo]["nombre"]
            t += (f"\nAl {nom} {'SÍ' if x['agua_suficiente'][nom] else 'NO'} le alcanzó para buen rendimiento. "
                  f"La recomendación fue: {ev[cultivo]['v'].upper()}.")
    t += f"\n\nDatos: estaciones CONAGUA {clima['periodo']} ({', '.join(m['estaciones'])})"
    if m["sin_estacion_propia"]:
        t += "; no hay estación en tu municipio, usé las más cercanas"
    t += ". Los porcentajes salen de lluvias pasadas; no garantizan la cosecha."
    return t, fuente


def describir(e):
    t = f"{CULT[e['c']]['nombre']}: {e['p_rec']:.0%} de que le alcance el agua"
    if e["rend"]:
        t += f"; rinde ~{e['rend']} t/ha"
        if e["ingreso"]:
            t += f" (valor bruto ~${e['ingreso']:,}/ha)"
        t += ", en tu municipio" if e["local"] else ", promedio en Morelos"
    return t


# ---------- Entender el mensaje ----------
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
    cultivo = next((c for c, ps in D["sinonimos"].items() if any(norm(p) in m for p in ps)), None)
    return {"municipio": mun, "cultivo": cultivo, "riego": None, "aclaracion": None, "otro": None}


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


def chat(mensaje, pendiente="", fase=None, simular=None):
    pregunta = f"{pendiente} {mensaje}".strip()
    d, con_bedrock = interpretar(pregunta)
    salida = {"respuesta": None, "detalle": None, "pendiente": "", "bedrock": con_bedrock, "fuente": None}
    if not d["municipio"]:
        salida.update(respuesta="¿De qué municipio de Morelos eres?", pendiente=pregunta)
        return salida
    if not d["cultivo"] and d.get("aclaracion") and not d.get("otro"):
        salida.update(respuesta=d["aclaracion"], pendiente=pregunta)
        return salida

    analisis, salida["fuente"] = analizar(d["municipio"], d["cultivo"], fase, simular)
    if d.get("otro"):
        analisis = f"De {d['otro']} no tengo datos de agua; esto es lo que sí puedo comparar.\n\n" + analisis
    if d.get("riego"):
        analisis += "\n\nOjo: esto solo considera la lluvia (temporal), no tu riego."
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
        r = chat(mensaje, datos.get("pendiente", ""), fase, simular)
        return {"statusCode": 200, "headers": CORS, "body": json.dumps(r, ensure_ascii=False)}
    except Exception as e:
        print("Error:", repr(e))
        return {"statusCode": 500, "headers": CORS, "body": json.dumps({"error": "Algo falló, intenta de nuevo."})}
