"""AgroCopilot - Lambda que descarga la lluvia del temporal en curso (CHIRPS v3 mensual) y la deja en S3.

La dispara EventBridge una vez al día. Si CHC ya publicó un mes nuevo de junio a septiembre,
lo muestrea en las estaciones CONAGUA de cada municipio, calcula la lluvia del municipio con IDW
(misma fórmula que demo_local/temporal.py) y reescribe s3://LLUVIA_BUCKET/agrocopilot/lluvia/actual.json.
La Lambda del copiloto lee ese archivo para responder "durante el temporal".

Requiere la capa con rasterio y numpy.
"""
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import boto3
import rasterio

BUCKET = os.environ["LLUVIA_BUCKET"]
KEY = "agrocopilot/lluvia/actual.json"
URL = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/monthly/global/tifs/chirps-v3.0.{a}.{m:02d}.tif"
MESES = {6: "p_jun", 7: "p_jul", 8: "p_ago", 9: "p_sep"}
CFG = json.loads((Path(__file__).parent / "estaciones.json").read_text(encoding="utf-8"))
s3 = boto3.client("s3")


def leer_actual():
    try:
        return json.loads(s3.get_object(Bucket=BUCKET, Key=KEY)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def muestrear(anio, mes):
    """Lluvia del mes en cada estación (mm), o None si CHC aún no publica ese mes."""
    ruta = f"/tmp/chirps_{anio}_{mes:02d}.tif"
    try:
        urllib.request.urlretrieve(URL.format(a=anio, m=mes), ruta)
    except Exception as e:
        print(f"{anio}-{mes:02d} no disponible: {e}")
        return None
    claves = list(CFG["estaciones"])
    puntos = [(CFG["estaciones"][c][1], CFG["estaciones"][c][0]) for c in claves]  # (lon, lat)
    with rasterio.open(ruta) as tif:
        valores = [v[0] for v in tif.sample(puntos)]
    os.remove(ruta)
    return {c: float(v) for c, v in zip(claves, valores) if v >= 0}


def por_municipio(por_estacion):
    """IDW: peso = 1 / max(distancia, 3 km)^2 sobre las estaciones del municipio con dato."""
    salida = {}
    for mun, estaciones in CFG["municipios"].items():
        pares = [(por_estacion[c], 1 / max(d, 3) ** 2) for c, d in estaciones if c in por_estacion]
        if pares:
            salida[mun] = round(sum(v * w for v, w in pares) / sum(w for _, w in pares), 1)
    return salida


def lambda_handler(event, context):
    hoy = datetime.now(timezone.utc)
    anio = int(event.get("anio") or hoy.year)            # se puede forzar un año para probar: {"anio": 2026}
    actual = leer_actual()
    if not actual or actual.get("anio") != anio:
        actual = {"anio": anio, "fuente": "satélite CHIRPS v3", "meses": [], "municipios": {}}

    nuevos = []
    for mes, col in MESES.items():
        if mes in actual["meses"]:
            continue
        if anio == hoy.year and mes >= hoy.month:          # el mes aún no termina
            break
        datos = muestrear(anio, mes)
        if datos is None:                                   # CHC publica con retraso: se reintenta mañana
            break
        for mun, mm in por_municipio(datos).items():
            actual["municipios"].setdefault(mun, {})[col] = mm
        actual["meses"].append(mes)
        nuevos.append(mes)

    if nuevos:
        actual["actualizado"] = hoy.strftime("%Y-%m-%d")
        s3.put_object(Bucket=BUCKET, Key=KEY, Body=json.dumps(actual, ensure_ascii=False).encode("utf-8"),
                      ContentType="application/json")
    resumen = {"anio": anio, "meses_nuevos": nuevos, "meses_totales": actual["meses"]}
    print(resumen)
    return resumen
