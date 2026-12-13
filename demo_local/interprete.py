"""Entiende preguntas con modismos y las convierte en datos para AgroCopilot."""
import json
import os
import re

import boto3

REGION = os.environ.get("BEDROCK_REGION", "us-east-1")
MODELO = os.environ.get("BEDROCK_MODEL", "amazon.nova-lite-v1:0")

CULTIVOS = [
    "maíz",
    "frijol",
    "calabaza",
    "sorgo",
    "caña de azúcar",
    "jitomate",
    "tomate verde",
    "cebolla",
    "cacahuate",
    "arroz",
]

MUNICIPIOS_MORELOS = [
    "Amacuzac",
    "Atlatlahucan",
    "Axochiapan",
    "Ayala",
    "Coatetelco",
    "Coatlán del Río",
    "Cuautla",
    "Cuernavaca",
    "Emiliano Zapata",
    "Hueyapan",
    "Huitzilac",
    "Jantetelco",
    "Jiutepec",
    "Jojutla",
    "Jonacatepec",
    "Mazatepec",
    "Miacatlán",
    "Ocuituco",
    "Puente de Ixtla",
    "Temixco",
    "Temoac",
    "Tepalcingo",
    "Tepoztlán",
    "Tetecala",
    "Tetela del Volcán",
    "Tlalnepantla",
    "Tlaquiltenango",
    "Tlaltizapán",
    "Tlayacapan",
    "Totolapan",
    "Xochitepec",
    "Xoxocotla",
    "Yautepec",
    "Yecapixtla",
    "Zacatepec",
    "Zacualpan de Amilpas",
]

GLOSARIO = """
### 1. Cultivos, partes, variedades y diminutivos
- elote, elotito = mazorca de maíz tierna
- jilote, xilotl = mazorca de maíz muy tierna antes de formar grano
- cabellos de elote = estigmas del maíz
- espiga, espigando = inflorescencia masculina del maíz / floración masculina
- milpa = sistema de policultivo o parcela de maíz (AMBIGUA: puede referirse al sistema milpa completo o solo al cultivo de maíz)
- cañuela, rastrojo, tlazole = tallo y hojas secas del maíz tras la cosecha
- olote = corazón leñoso de la mazorca desgranada
- totomoxtle, hoja de tamal = brácteas que envuelven la mazorca
- maíz criollo, maíz de casa, maicito = variedades nativas/locales de maíz
- maíz ancho, pozolero = variedad criolla de grano grande y harinoso
- maíz híbrido, semilla mejorada = variedades comerciales de maíz
- ejote, ejotito = vaina tierna del frijol
- frijol de guía, frijol enredador = frijol trepador/indeterminado
- frijol de mata = frijol arbustivo/determinado
- frijol negro, querétaro, flor de mayo, peruano, frijolito = variedades o diminutivo de frijol
- guía, guías de calabaza = tallos rastreros y zarcillos de calabaza
- flor de calabaza = flor comestible de calabaza
- pipiana, calabaza de castilla, calabacita, calabacita italiana = variedades o diminutivo de calabaza
- pepita = semilla de calabaza
- sorgo, milo = sorgo granífero (VERIFICAR: "milo" se usa en algunas zonas, en Morelos predomina "sorgo")
- panoja, cabezuela = inflorescencia/racimo de granos del sorgo
- caña, vara = tallo de caña de azúcar
- soca = primer rebrote de caña tras el primer corte
- resoca = rebrotes sucesivos de caña (segundo corte en adelante)
- plantilla = primer ciclo de caña recién sembrada
- cogollo, punta = extremo superior tierno de la caña
- bagazo = residuo fibroso de la caña
- jitomate, tomate rojo = jitomate
- tomate, tomate de cáscara, tomatillo, miltomate = tomate verde ("tomate" a secas es AMBIGUA: puede ser jitomate o tomate verde)
- bola, saladette = variedades de jitomate
- cáscara, bolsita = cáliz que envuelve al tomate verde
- rabos, rabitos = hojas verdes de cebolla
- cabeza, bulbo = bulbo de cebolla
- cebolla morada, cebolla blanca = variedades de cebolla
- cacahuate, tlalcacahuate, cacahuatito, maní = cacahuate
- cáscara de cacahuate = vaina leñosa del cacahuate
- arroz palay, arroz en cáscara = arroz sin descascarillar
- espiga de arroz = panícula del arroz con granos

### 2. Formas de preguntar si conviene sembrar
- ¿ya es tiempo de echar semilla?, ¿ya es hora de sembrar? = consulta sobre fecha óptima de siembra
- ¿todavía alcanza?, ¿todavía da tiempo? = consulta sobre si alcanza el ciclo agrícola
- ¿sí se da aquí?, ¿pega bien en esta tierra? = consulta sobre adaptabilidad local
- ¿cómo anda el precio?, ¿sí deja?, ¿sí sale?, ¿me late?, ¿jala?, ¿sí rifa? = consulta sobre rentabilidad o conveniencia de siembra
- ¿qué conviene meter ahorita?, ¿qué se está dando mejor? = consulta sobre cultivo recomendado en la temporada
- ¿ya se puede aventar el maíz? = consulta sobre inicio de siembra de maíz
- ¿aguanta la seca?, ¿aguanta sin agua? = consulta sobre tolerancia a sequía o temporal
- ¿conviene meterle de riego o de temporal? = consulta sobre modalidad hídrica
- ¿no me va a agarrar el frío?, ¿no lo quema la helada? = consulta sobre riesgo de frío/helada
- ¿ya está buena la tierra para sembrar? = consulta sobre condiciones de humedad y suelo para sembrar
- ¿qué semilla me recomiendas?, ¿cuál rinde más? = consulta sobre variedad o rendimiento
- ¿sí pega el frijol junto con el maíz? = consulta sobre asociación en milpa
- ¿está muy cara la inversión?, ¿cuánto se lleva por hectárea? = consulta sobre costos e insumos
- ¿no hay mucha plaga ahorita para ese cultivo? = consulta sobre incidencia de plagas
- ¿cuándo empiezan las aguas para ir preparando? = consulta sobre inicio de lluvias para planificar
- ¿qué tan tardado es?, ¿en cuántos meses sale? = consulta sobre duración del ciclo
- ¿conviene repetir cultivo o descanso la tierra? = consulta sobre rotación o barbecho
- ¿se puede sembrar en loma / en ladera? = consulta sobre siembra en pendiente
- ¿sí hay mercado para sacar la cosecha? = consulta sobre comercialización
- ¿es mejor semilla criolla o mejorada para temporal? = consulta sobre semilla para temporal
- ¿qué tanto gasto de agua tiene? = consulta sobre requerimiento hídrico
- ¿ya pasó el riesgo de heladas? = consulta sobre fin de riesgo de heladas
- ¿me conviene meter caña o mejor sorgo? = comparación entre cultivos
- ¿está muy castigado el precio del jitomate? = consulta sobre precios bajos en mercado

### 3. Labores del campo
- barbechar, dar el fierro = arar o roturar el suelo
- rastrear, pasar la rastra = desmenuzar terrones tras barbecho
- surcar, rayar, abrir surco = trazar surcos o canales
- chaponear, chapear = cortar maleza o arbustos al ras
- limpiar, deshierbar, escardar = eliminar malezas alrededor del cultivo
- sembrar a piquete, a espeque, a palo = siembra manual con vara puntiaguda (espeque)
- sembrar a mateado = depositar varias semillas juntas en un golpe
- sembrar a chorrillo = sembrar de forma continua en el surco
- tapar la semilla = cubrir la semilla con tierra
- arrope, arropar, aporcar, aterrar = arrimar tierra a la base del tallo
- labrar, dar labor, dar beneficio = realizar labores culturales
- abonar, echar abono, fertilizar = aplicar fertilizantes
- echar urea, sulfato, triple 17, DAP = aplicar fertilizantes químicos específicos
- foliar, echar foliar = aplicar fertilizante foliar por aspersión
- fumigar, echar líquido, curar = aplicar plaguicidas (AMBIGUA: puede referirse a herbicida, insecticida o fungicida)
- quemar hierba, echar quemante = aplicar herbicida desecante/de contacto
- despuntar = cortar parte superior/espiga del maíz
- doblar la milpa, doblar = quebrar tallo del maíz bajo la mazorca para secado
- pizcar, piscar = cosechar manualmente mazorcas de maíz
- tapizcar = cosechar maíz quitando totomoxtle en mata (VERIFICAR: usado en centro/sur; en Morelos predomina "pizcar")
- desgranar = separar grano de mazorca o vaina
- trillar = separar grano de paja/vaina
- cortar caña, zafra = cosecha de caña de azúcar y temporada de molienda
- quemar caña = quemar cañaveral previo al corte
- alzar cosecha, levantar cosecha = recolectar y sacar cosecha del terreno
- embolsar, encostalar, arpillar = empacar cosecha en sacos/arpillas
- tutorar, estacar, envarar = colocar tutores/varas/hilos a plantas trepadoras
- podar, deshijar = eliminar brotes laterales/chupones
- trasplantar, poner planta = llevar plántulas a terreno definitivo
- hacer almácigo = producir plántulas en semillero/almácigo

### 4. Agua y riego
- de temporal = sin riego, depende de la lluvia (riego: false)
- de riego = con suministro artificial de agua (riego: true)
- de punta de riego = riego inicial auxiliar antes de lluvias (riego: true)
- medio riego = disponibilidad limitada de agua de riego (riego: true)
- riego de auxilio = riego en sequía para salvar cultivo (riego: true)
- riego rodado, por gravedad, agua rodada = riego superficial por canales/surcos (riego: true)
- apantle = canal o zanja pequeña para agua de riego (riego: true)
- riego por cintilla, goteo = riego localizado por goteo/cintilla (riego: true)
- riego por aspersión = riego por aspersores/cañones (riego: true)
- anegar, encharcar = inundar en exceso por mal drenaje o exceso de agua
- dar un pase de agua, regar = aplicar un riego al cultivo
- turno de agua, tanda = horario/día asignado para regar
- estiaje, tiempo de secas = temporada de niveles mínimos de agua
- canícula = periodo de menor lluvia y mayor calor en verano
- amacizar el agua, establecerse las aguas = estabilización de lluvias para sembrar
- humedad residual, jugo de la tierra = humedad remanente en el suelo
- riego de asiento, riego de nacencia = primer riego tras siembra para germinación
- bombero, regador = quien opera bomba o conduce el riego
- bordo, jagüey = depósito o embalse para captar agua de lluvia

### 5. Clima
- las aguas, tiempo de aguas = temporada de lluvias
- las secas, tiempo de secas = temporada seca
- helada, helar = descenso de temperatura a 0 °C o menos que congela tejido vegetal
- helada negra = congelamiento con aire seco sin escarcha visible
- helada blanca = congelamiento con escarcha sobre plantas
- granizada, cayó piedra = caída de granizo
- cabañuelas = pronóstico tradicional de lluvias en enero
- chipichipi, llovizna = lluvia fina y persistente
- aguacero, tormenta = lluvia intensa y repentina
- nortes, aire frío = masas de aire frío y viento
- bochorno, calorón = calor con humedad alta
- sereno, rocío = condensación nocturna sobre plantas
- nublado, cerrado = cielo cubierto con poca radiación solar
- ventarrón, aire fuerte = ráfagas de viento
- sequía, seca prolongada = falta prolongada de lluvia
- bochorno de canícula = calor seco/intenso en canícula
- chubasco = lluvia fuerte de corta duración
- hielo, escarcha = capa de hielo en madrugada
- solazo, sol fuerte = radiación solar intensa
- luna tierna, luna llena = fases lunares consideradas en labores agrícolas (AMBIGUA: "luna tierna" varía según tradición local entre luna nueva o cuarto creciente)

### 6. Tipos y estado del suelo
- tierra negra, barro negro = suelo arcilloso oscuro (vertisol)
- tierra colorada, tierra roja = suelo rojizo con óxidos de hierro
- tierra arenosa, tierra suelta = suelo ligero con alta proporción de arena
- tierra barrial, barrialosa = suelo arcilloso pegajoso al humedecerse
- tierra tepetatosa, tepetate = suelo endurecido/compactado o capa tepetatosa
- tierra salitrosa, salitre = suelo con acumulación de sales
- tierra pedregosa, pedregal = suelo con abundancia de piedras
- tierra cansada, tierra trabajada = suelo agotado por uso continuo
- tierra virgen, tierra descansada = suelo sin cultivo reciente o en descanso largo
- tierra de humedad, tierra de jugo = suelo con humedad en subsuelo
- tierra en punto, a punto = suelo con humedad ideal para labrar/sembrar
- tierra terronuda = suelo con terrones grandes
- tierra apretada, compactada = suelo compactado con baja porosidad
- tierra lama, tierra de aluvión = suelo aluvial fértil
- tierra ácida, tierra agria = suelo con pH bajo
- tierra dulce = suelo fértil sin exceso de sales ni acidez
- tierra polvosa, seca = suelo superficial seco/polvoriento
- loma, ladera = terreno en pendiente
- plan, bajío = terreno plano o zona baja
- grietas, tierra abierta = fisuras por desecación en suelos arcillosos

### 7. Plagas, enfermedades y malezas
- cogollero, gusano cogollero = Spodoptera frugiperda en cogollo de maíz/sorgo
- gallina ciega, nixticuil = larvas subterráneas de Phyllophaga spp. en raíz
- gusano elotero = Helicoverpa zea en mazorca o fruto
- gusano soldado = Spodoptera exigua defoliador
- gusano alfiler = Keiferia lycopersicella en jitomate
- mosquita blanca, palomilla = Bemisia tabaci (vector viral)
- pulgón, mielecilla = áfidos chupadores y secreción azucarada
- trips, piojito = Frankliniella spp. / Thrips tabaci
- araña roja = Tetranychus urticae (ácaro)
- picudo, gorgojo = escarabajos perforadores o de grano almacenado
- chapulín = ortópteros defoliadores
- conchuela = Epilachna varivestis en frijol
- rata de campo, tuza = roedores plaga de raíces/tallos
- chahuixtle, roya = enfermedad fúngica con pústulas (Puccinia spp. / roya)
- cenicilla, polvillo = oídio / enfermedad fúngica con polvo blanco
- tizón, hielo = enfermedades necróticas foliares/tallo o daño por frío (AMBIGUA: "hielo" puede ser daño por helada o tizón/enfermedad que quema la planta)
- secadera, pata prieta, damping-off = pudrición radicular/cuello por hongos de suelo
- carbón, huitlacoche = Ustilago maydis en maíz
- mancha de asfalto = complejo fúngico en hoja de maíz
- enchinamiento, virus, virosis = síntomas virales (hojas enrolladas/deformadas)
- ojo de gallo, mancha foliar = manchas circulares en hojas
- quelite, quintonil = Amaranthus spp. (maleza/quelite)
- zacate, grama = malezas gramíneas
- coquillo = Cyperus rotundus (maleza perenne)
- acahual = maleza alta de hoja ancha común en Morelos
- chayotillo, pegajosa = malezas trepadoras/espinosas
- verdolaga = Portulaca oleracea
- correhuela = Convolvulus arvensis

### 8. Medidas y dinero
- tarea = unidad tradicional de superficie de trabajo (sin equivalencia fija única; varía por región/municipio)
- hectárea, hectaria = 10,000 metros cuadrados
- cuarto, cuartillo = medida tradicional de volumen para granos (sin equivalencia fija; varía por localidad)
- maquila = medida tradicional de volumen para granos (sin equivalencia fija; varía por región)
- carga = medida tradicional de peso/volumen agrícola (cambia según producto y localidad)
- bulto, costal = saco para granos o insumos (fertilizante suele ser de 50 kg; cosecha varía)
- arpilla = saco de malla para cebolla, jitomate o cacahuate (peso variable)
- reja, caja = huacal o caja para cosecha (peso variable según cultivo y caja)
- tonelada = 1,000 kilogramos
- kilo, kilito = kilogramo (1,000 g)
- manojo, rollo = atado de plantas o forraje
- docena, ciento = conteo por unidades
- jornal, día = pago por jornada laboral agrícola
- peón, chalán = trabajador agrícola
- flete = costo de transporte de carga/cosecha
- varo, lana, feria = dinero
- fiado, a crédito = compra a pagar tras cosecha
- liquidación = pago final del ingenio al productor cañero
- anticipo, avío = adelanto o financiamiento previo a cosecha
- coyote, acopiador = intermediario que compra cosecha

### 9. Municipios y localidades de Morelos (apodos y formas cortas)
- Cuerna, cuerna = Cuernavaca
- Cuautla, cuautla = Cuautla
- Jojutla, jojutla = Jojutla
- Zaca, zaca = Zacatepec
- Puente, puente = Puente de Ixtla
- Tlalti, tlalti = Tlaltizapán
- Ayala, Villa, ayala, villa = Ayala
- Yaute, yaute = Yautepec
- Jiute, jiute = Jiutepec
- Temixco, temixco = Temixco
- Xochi, xochi = Xochitepec
- Emilian, Zapata, zapata = Emiliano Zapata
- Miacatlán, miacatlan = Miacatlán
- Mazatepec, mazatepec = Mazatepec
- Coatlan, Coatlán, coatlan = Coatlán del Río
- Tetecala, tetecala = Tetecala
- Amacuzac, amacuzac = Amacuzac
- Tlaquiltenango, Tlaqui, tlaqui = Tlaquiltenango
- Tepoztlán, Tepoz, tepoz = Tepoztlán
- Tlayacapan, tlayacapan = Tlayacapan
- Totolapan, totolapan = Totolapan
- Atlatlahucan, atlatlahucan = Atlatlahucan
- Yecapixtla, Yeca, yeca = Yecapixtla
- Ocuituco, ocuituco = Ocuituco
- Tetela, Tetela del Volcán, tetela = Tetela del Volcán
- Hueyapan, hueyapan = Hueyapan
- Zacualpan, zacualpan = Zacualpan de Amilpas
- Temoac, temoac = Temoac
- Jantetelco, jantetelco = Jantetelco
- Jonacatepec, Jonaca, jonaca = Jonacatepec
- Axochiapan, Axochia, axochia = Axochiapan
- Tepalcingo, tepalcingo = Tepalcingo
- Huitzilac, huitzilac = Huitzilac
- Alpuyeca, alpuyeca = Xochitepec (localidad de Alpuyeca)
- Galeana, galeana = Zacatepec (localidad de Galeana)
- Tehuixtla, tehuixtla = Jojutla (localidad de Tehuixtla)
- Chinameca, Anenecuilco, chinameca, anenecuilco = Ayala (localidades de Chinameca/Anenecuilco)
- Casasano, casasano = Cuautla (localidad de Casasano)
- Oacalco, Cocoyoc, oacalco, cocoyoc = Yautepec (localidades de Oacalco/Cocoyoc)
- Xoxocotla, Xoxo, xoxo = Xoxocotla
- Coatetelco, coatetelco = Coatetelco

### 10. Errores de escritura comunes (estilo WhatsApp)
- mais, maiz, mahiz = maíz
- frijol, frigol, frihol = frijol
- calavasa, calabasa, kalabaza = calabaza
- sorjo, zorgo = sorgo
- cana, kña = caña de azúcar
- gitomate, jitomat, hitomate = jitomate
- sebolla, ceboya, seboya = cebolla
- cacaguate, kakaguate, cacahuate = cacahuate
- arros, arroz, aros = arroz
- senbrar, cembrar, sembrar = sembrar
- cosechar, kosechar, cosecha = cosechar
- regar, rregar, rriego, riego = regar / riego
- abonar, avonar, havonar = abonar
- fumijar, fumigar, fumiar = fumigar
- yerba, hierva, hierba = hierba / maleza
- gusano, wusano = gusano
- plaga, plaja = plaga
- oja, hoja, ojas = hoja / hojas
- rais, raiz, raizes = raíz / raíces
- elada, helada, eladas = helada / heladas
- yuvia, lluvia, yubia = lluvia
- sequia, sekia, cequia = sequía
- ectarea, hectaria, ectaria = hectárea
- q, k, ke = que
- xq, pq, porq = porque / por qué
- tmb, tambn = también
- aki, aky = aquí
- ay, ahi, ai = ahí / hay (AMBIGUA: en WhatsApp "ay" puede ser "ahí", "hay" o exclamación)
- bas, vas, ba = vas / va
- acer, aser, hacer = hacer
- echar, hechar = echar
- aora, haora, ahorita = ahora / en este momento
- kuanto, cuanto, kuanto sale = cuánto / cuánto cuesta
- fertilisante, fertisante = fertilizante
- insekticida, insectisida = insecticida
- ervicida, herbicida, erbisida = herbicida
- fungisida, fungicida = fungicida
"""


BEDROCK_CLIENT = boto3.client("bedrock-runtime", region_name=REGION)


def _extraer_json(texto: str) -> dict:
    """Extrae un objeto JSON desde la respuesta del modelo de forma segura."""
    limpio = texto.strip()
    limpio = re.sub(r"^```(?:json)?\s*|\s*```$", "", limpio, flags=re.IGNORECASE | re.MULTILINE)
    try:
        data = json.loads(limpio)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        pass

    inicio = limpio.find("{")
    fin = limpio.rfind("}")
    if inicio != -1 and fin != -1 and fin > inicio:
        try:
            data = json.loads(limpio[inicio : fin + 1])
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _limpiar_aclaracion(valor) -> str | None:
    """Normaliza el campo aclaracion a string no vacío o None."""
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    if not texto or texto.lower() in {"null", "none", "n/a"}:
        return None
    return texto


def interpretar(pregunta: str, municipios: list[str] | None = None, client=None) -> dict:
    """Devuelve municipio, cultivo, riego y una aclaración si hace falta."""
    lista_municipios = municipios if municipios is not None else MUNICIPIOS_MORELOS
    if not pregunta or not pregunta.strip():
        return {"municipio": None, "cultivo": None, "riego": None, "aclaracion": None}

    cliente = client or BEDROCK_CLIENT
    instrucciones = f"""Eres un extractor de datos agrícolas para agricultores de Morelos, México.
El usuario puede escribir con modismos, palabras de origen náhuatl, abreviaturas de WhatsApp, faltas de ortografía o sin acentos.

Glosario de referencia:
{GLOSARIO}

Cultivos válidos: {", ".join(CULTIVOS)}
Municipios válidos: {", ".join(lista_municipios)}

Reglas estrictas:
1. Responde ÚNICAMENTE con un objeto JSON válido, sin texto adicional.
2. Claves exactas requeridas:
   - "municipio": exactamente uno de los municipios válidos, o null si no se menciona o no es seguro.
   - "cultivo": exactamente uno de los cultivos válidos, o null si no se menciona, es ambiguo o no es seguro.
   - "riego": true si menciona riego/agua controlada, false si menciona temporal/sin riego/lluvia, o null si no lo indica.
   - "aclaracion": pregunta breve y directa (máximo 12 palabras) para resolver ambigüedad (por ejemplo, si dice "tomate" sin aclarar si es rojo o verde), o null si no hace falta.
3. No adivines ni inventes datos que no estén en la pregunta."""

    respuesta = cliente.converse(
        modelId=MODELO,
        system=[{"text": instrucciones}],
        messages=[{"role": "user", "content": [{"text": pregunta.strip()}]}],
        inferenceConfig={"maxTokens": 400, "temperature": 0},
    )

    contenido = respuesta.get("output", {}).get("message", {}).get("content", [])
    texto = "".join(item.get("text", "") for item in contenido if isinstance(item, dict))
    datos = _extraer_json(texto)

    municipio_raw = datos.get("municipio")
    cultivo_raw = datos.get("cultivo")
    riego_raw = datos.get("riego")

    municipio = municipio_raw if municipio_raw in lista_municipios else None
    cultivo = cultivo_raw if cultivo_raw in CULTIVOS else None
    riego = riego_raw if isinstance(riego_raw, bool) else None
    aclaracion = _limpiar_aclaracion(datos.get("aclaracion"))

    return {
        "municipio": municipio,
        "cultivo": cultivo,
        "riego": riego,
        "aclaracion": aclaracion,
    }


if __name__ == "__main__":
    pruebas = [
        "soy de jojutla, si jala la milpa de temporal?",
        "en cuerna se da el tomate?",
        "me late sembrar cacahuatito, como ves",
        "en zaca conviene meter caña con riego o pura lluvia?",
        "tengo mosquita blanca en el jitomate en yaute",
    ]
    for frase in pruebas:
        print(frase, "->", interpretar(frase))