# 🌽 AgroCopilot Morelos

**Copiloto para campesinos de temporal (sin riego) en Morelos.** El productor escribe como habla —*"acá por Tlaquiltenango pega bien recio la canícula, ¿qué aguanta más, el maíz o el sorgo?"*— y AgroCopilot le contesta en corto si le conviene sembrar, qué tan seguido le alcanza la lluvia a su cultivo y qué le conviene más si no.

Hackathon **AWS desde Cero 2026 (Código Facilito)** · Reto 1: *Copilotos inteligentes* · Equipo **Addr-arpa**

- 🌐 **Demo en línea:** https://main.d275dv9992l57t.amplifyapp.com
- 🎥 **Video:** _(enlace)_
- 🗂️ **Datos y pipeline reproducible:** https://github.com/AAGM1/recopilacion-datos-hakaton

---

## En 30 segundos

| | |
|---|---|
| **Problema** | En Morelos el maíz, el sorgo y el frijol se siembran de temporal. Si la lluvia no alcanza, se pierde la inversión, y la decisión se toma con intuición. |
| **Solución** | Un chat que entiende el español del campo y responde con datos de 70 años de lluvia (CONAGUA), lluvia satelital del temporal en curso (CHIRPS v3), producción real (SIAP) y suelo (INEGI). |
| **Respuesta** | Para el campesino: un veredicto con color (**sí conviene / es riesgoso / no conviene**), una frase como *"le alcanza en 7 de cada 10 años"*, qué hacer y avisos. Para el técnico: probabilidades, estaciones y fuentes, plegadas abajo. |
| **AWS** | SageMaker (Studio + endpoint serverless), Lambda ×2, API Gateway, Amplify, EventBridge, S3, Bedrock (integrado), IAM y CloudShell. |
| **Probado contra la realidad** | Modo simulación: responde como si fuera una fecha de un año pasado, sin ver el futuro, y luego muestra lo que pasó de verdad. |

## El problema (impacto)

- La decisión de **qué sembrar** se toma antes de que empiecen las lluvias, y la de **seguir o no invirtiendo** (riego de auxilio, seguro) se toma a media temporada. Para ninguna de las dos hay una herramienta sencilla en el lenguaje del campesino.
- Los pronósticos del clima dicen "va a llover" o "no va a llover". No dicen **si le alcanza a su cultivo, en su municipio**, ni qué alternativa le conviene.
- Un año malo no siempre es un año con poca lluvia total: en **Puente de Ixtla 2018** llovió más de lo normal (884 mm contra 747), pero **julio casi no llovió** (36 mm contra 187). Quien sembró en junio lo resintió. AgroCopilot avisa eso cuando ya se ve en los datos.

## Qué hace

**Entiende cómo habla el campesino**
- Modismos y apodos de municipios ("Zaca", "Cuerna", "milpa", "¿sí rifa?"), diminutivos ("maicito", "frijolitos"), faltas de ortografía y abreviaturas de WhatsApp.
- Si pregunta por **dos cultivos** ("¿el maíz o el sorgo?"), los compara.
- Si describe **su tierra** ("está medio arenoso", "se seca luego luego", "tierra negra"), le da un aviso para su parcela.
- Si falta el municipio, lo pregunta y recuerda lo anterior ("quiero sembrar cacahuate" → "¿de qué municipio?" → "de Jojutla").

**Responde en dos niveles**
- **Tarjeta para el campesino:** veredicto con color, una frase en palabras sencillas ("en 7 de cada 10 años llueve lo que el maíz necesita"), qué hacer (alternativas, cuándo sembrar, riego de auxilio) y avisos en amarillo.
- **Análisis técnico (plegado):** probabilidades, agua que necesita el cultivo (FAO), rendimiento y valor bruto según el SIAP, estaciones usadas, calendario de siembra y fuentes.

**Sirve antes y durante el temporal**
- **Antes (1 de enero):** probabilidad de que la lluvia de junio a septiembre alcance a 6 cultivos: maíz, sorgo, frijol, cacahuate, jitomate y tomate verde. Se puede elegir pronóstico de El Niño / La Niña.
- **Durante (1 de julio, 1 de agosto, 1 de septiembre):** con la lluvia que **ya cayó**, recalcula si alcanza lo que falta. La lluvia del temporal en curso se **descarga sola cada día** (EventBridge → Lambda → S3).
- **Aviso de mes seco:** si un mes ya observado llovió menos de la mitad de lo normal, lo dice, aunque el total vaya bien.
- **Suelo:** qué suelo predomina **en las tierras de temporal** de su municipio (INEGI). Es informativo, no cambia la probabilidad (ver [Suelo](#suelo-qué-probamos-y-qué-decidimos)).

## Casos reales (modo simulación, sin ver el futuro)

| Caso | Lo que dijo el copiloto | Lo que pasó |
|---|---|---|
| **Jojutla 2023, maíz** | 1 de enero, con El Niño: 58 % → **RIESGOSO**, mejor frijol. Al **1 de julio** (40 mm contra 193 normales): 21 % → **NO CONVIENE**. | Llovieron 461 mm contra 726 típicos. Al maíz **no** le alcanzó. |
| **Jojutla 2026, maíz** (lluvia satelital) | 1 de julio (273 mm contra 192): 91 % → CONVIENE. **1 de agosto** (julio llovió la mitad de lo normal): → **RIESGOSO**. **1 de septiembre**: 34 %. | Llovieron 554 mm contra 730. Al maíz **no** le alcanzó. Agosto llovió 81 mm contra 183. |
| **Puente de Ixtla 2018, maíz** | 1 de enero: 71 % → RIESGOSO. **1 de agosto**: 62 % → RIESGOSO, con aviso: *"julio llovió 36 mm contra 187 normales"*. | El total sí alcanzó (884 mm), pero el julio seco golpeó a quien sembró en junio. |

## Arquitectura en AWS

```mermaid
flowchart LR
    U[Campesino<br>navegador / celular] --> A[AWS Amplify<br>web]
    A -->|POST| G[Amazon API Gateway<br>HTTP API]
    G --> L[AWS Lambda<br>agrocopilot]
    L -->|interpreta y redacta| B[Amazon Bedrock<br>Nova Lite]
    L -->|probabilidad| S[Endpoint serverless<br>Amazon SageMaker]
    L -->|lluvia del temporal| M[(Amazon S3)]
    S --- M
    N[SageMaker Studio<br>datos y entrenamiento] --> M
    E[Amazon EventBridge<br>todos los días] --> LL[AWS Lambda<br>actualiza-lluvia]
    LL -->|descarga CHIRPS v3| C[(CHC · UCSB)]
    LL -->|lluvia por municipio| M
```

| Servicio | Cómo lo usamos |
|---|---|
| **Amazon SageMaker Studio** | Exploración de datos, construcción de datasets y entrenamiento/validación del modelo (`notebooks/entrenar_temporal.ipynb`). |
| **Amazon SageMaker (endpoint serverless)** | `agrocopilot-temporal` sirve la regresión logística (`sagemaker/inference.py`). Serverless: no cobra mientras nadie pregunta. |
| **AWS Lambda `agrocopilot`** | Orquesta cada consulta: entiende el mensaje, pide la probabilidad al endpoint, aplica la lluvia ya caída, arma la tarjeta y el análisis técnico. Sin pandas: los datos pesados se precalculan (`lambda/datos.json`). |
| **AWS Lambda `agrocopilot-actualiza-lluvia`** | Descarga la lluvia mensual de CHIRPS v3, la muestrea en las estaciones CONAGUA de cada municipio, calcula la lluvia del municipio (IDW) y la guarda en S3. Usa una capa con `rasterio`. |
| **Amazon EventBridge** | Dispara `actualiza-lluvia` todos los días. Si CHC todavía no publica el mes, se reintenta al día siguiente sin duplicar nada. |
| **Amazon S3** | Artefacto del modelo, capa de Lambda y `lluvia/actual.json`, la lluvia del temporal en curso que lee el copiloto. |
| **Amazon API Gateway** | API HTTP pública con CORS para la web. |
| **AWS Amplify** | Hospeda la web (`web/index.html`). |
| **Amazon Bedrock (Nova Lite)** | Extrae municipio, cultivo y riego de lenguaje informal (glosario de ~300 modismos) y redacta la respuesta en máximo 4 líneas, solo con las cifras del análisis. Ver [Estado de Bedrock](#estado-de-amazon-bedrock). |
| **IAM + CloudShell** | Un rol por función con permisos mínimos (en S3, la Lambda del copiloto solo puede leer `lluvia/*` y la de lluvia solo escribir ahí). Todo se despliega con un solo script: `lambda/desplegar.sh`. |

**Tolerante a fallas:**
- Si el endpoint de SageMaker está frío o falla, la Lambda calcula con los mismos coeficientes.
- Si Bedrock no responde, interpreta con búsqueda aproximada y redacta con plantilla.
- Si todavía no hay lluvia del temporal en curso, lo dice en vez de inventar.
- Cada respuesta indica de dónde salió la probabilidad (SageMaker o local) y quién redactó el texto (Bedrock o plantilla).

## Datos

| Fuente | Uso |
|---|---|
| **CONAGUA – CLICOM** (80 estaciones de Morelos, diarios 1955–2025) | Lluvia jun–sep por estación, mes y año; inicio de lluvias |
| **CHIRPS v3** (CHC, UCSB) | Lluvia mensual del temporal en curso y de 2026 (sin estaciones todavía) |
| **NOAA – ONI** | Fase de El Niño / La Niña de cada verano |
| **SIAP** (temporal, primavera-verano) | Rendimiento, precio rural y qué se siembra en cada municipio |
| **INEGI – Edafología 1:250,000 Serie II + Uso de Suelo Serie VIII** | Suelo en las tierras de temporal de cada municipio |
| **FAO** | Agua que necesita cada cultivo (punto medio del rango para buen rendimiento, y el mínimo) |

- **3,265** temporadas estación-año, **2,917** con calidad suficiente (jun–sep completos, sin meses en 0 mm).
- Los **36 municipios** están cubiertos. Si un municipio tiene menos de 15 temporadas propias, se agregan estaciones vecinas (máx. 25 km). La lluvia del municipio se calcula con **IDW**: peso = temporadas / max(distancia, 3 km)².

### ¿Por qué CHIRPS y no ERA5 para la lluvia en vivo?
Comparamos ambos contra **58 estaciones CLICOM** (jun–sep 2022–2025, 194 temporadas) antes de elegir:

| Fuente | r por temporada | Error medio | Sesgo |
|---|---|---|---|
| **CHIRPS v3** | **0.82** | **18 %** | +6 % |
| ERA5 (Open-Meteo) | 0.41 | 40 % | — |

Por eso el histórico usa estaciones reales y la lluvia en vivo usa CHIRPS, que es satélite calibrado con estaciones.

## Modelo

**Regresión logística** que estima P(lluvia jun–sep ≥ agua que necesita el cultivo).

- Variables: `log(agua_cultivo / lluvia_típica_estación)`, fase de El Niño, fase de La Niña y sus interacciones.
- Se entrena con estaciones con 15 temporadas o más. La lluvia típica de cada fila se calcula *leave-one-out* (sin su propio año).
- El Niño entra **como probabilidad**: sin pronóstico se usa su frecuencia histórica (El Niño 17 %, La Niña 14 % de los veranos).
- Hallazgo: en Morelos, **con El Niño la lluvia de jun–sep baja en promedio 13 %; con La Niña sube 7 %**.

**Durante el temporal** hay un modelo por fecha de consulta (1 jul, 1 ago, 1 sep). Agrega la lluvia ya caída y su anomalía, y estima si alcanza **lo que falta** con la lluvia típica de los meses restantes.

### Validación honesta
Validación cruzada **agrupada por año** (GroupKFold, 10 particiones): el modelo siempre se evalúa con años completos que nunca vio.

| Modelo | Brier ↓ | AUC ↑ |
|---|---|---|
| Logística + fase de El Niño | **0.0810** | **0.788** |
| Logística sin El Niño | 0.0817 | 0.773 |
| Promedio histórico de la estación (línea base) | 0.0817 | 0.777 |

La mejora con El Niño es modesta y supone conocer la fase del verano; sin pronóstico, el modelo equivale al promedio histórico. **AgroCopilot no "predice el clima"**: da una estimación de riesgo estable y comparable entre municipios y cultivos, la ajusta si hay pronóstico de El Niño y la actualiza con la lluvia real durante el temporal.

**Veredicto:**
- *Conviene* si la probabilidad de buen rendimiento es de 80 % o más.
- *Riesgoso* si no llega a eso, pero la de juntar el mínimo es de 80 % o más.
- *No conviene* en otro caso.

En la tarjeta se muestra como "en N de cada 10 años", redondeado hacia abajo para que siempre cuadre con el veredicto.

### Suelo: qué probamos y qué decidimos
- Construimos el % de suelo **grueso o somero** (arenoso, o con roca a ≤ 50 cm) en las tierras de temporal de cada municipio, cruzando la edafología del INEGI con la máscara de agricultura de temporal de la Serie VIII.
- Lo probamos como predictor contra el rendimiento y el siniestro del SIAP, con validación **fuera de muestra** por municipio y por año. **No mejoró la predicción.** El corte de 50 % que eligieron los datos fue estable, pero el Brier no cambió más allá del ruido.
- Por eso el suelo se muestra como **información y aviso**, y **no modifica la probabilidad**.
- También evaluamos SoilGrids (su capacidad de campo no varía con la textura medida en laboratorio, así que invierte el agua disponible) e INIFAP (valores no interpretables con las unidades disponibles), y los descartamos.

El detalle está en el [repositorio de datos](https://github.com/AAGM1/recopilacion-datos-hakaton).

## Estructura del repositorio

```
data/            CSV procesados (lluvia, CHIRPS, estaciones por municipio, SIAP, cultivos, suelo)
notebooks/       entrenar_temporal.ipynb (SageMaker: entrenamiento y validación)
sagemaker/       inference.py + modelo.json (código del endpoint)
lambda/          lambda_function.py (copiloto), actualiza_lluvia.py (lluvia diaria),
                 construir_datos.py, desplegar.sh, datos.json, estaciones.json
web/             index.html (Amplify)
demo_local/      app de escritorio + interprete.py (Bedrock) + temporal.py
```

## Cómo reproducirlo

```bash
# 1. Regenerar los datos de la Lambda y los coeficientes del modelo
pip install -r demo_local/requirements.txt
python lambda/construir_datos.py

# 2. Desplegar en AWS (desde CloudShell, us-east-1)
bash lambda/desplegar.sh
```

El script:
- crea el bucket, los roles y el endpoint serverless;
- crea o actualiza las dos Lambdas, la API y la capa con `rasterio`;
- programa la regla diaria de EventBridge;
- prueba el copiloto y la descarga de lluvia.

La web se sube a Amplify con `web/index.html` apuntando a la URL de la API.

## Estado de Amazon Bedrock

- El código de Bedrock está integrado y probado en local (`demo_local/interprete.py`).
- Durante el hackathon, la cuota diaria de tokens de Nova Lite de nuestras cuentas nuevas estaba en 0, y soporte de AWS rechazó el aumento por historial de la cuenta.
- La Lambda intenta Bedrock en cada consulta y, si no responde, usa el respaldo sin LLM. Se activa con la variable `USAR_BEDROCK=1`, sin cambiar código.
- El sistema está diseñado para que el campesino siempre reciba su respuesta.

## Limitaciones

- El modelo usa la **cantidad** de lluvia jun–sep, no su reparto dentro del temporal. El aviso de mes seco lo compensa en parte, solo con meses ya observados.
- La necesidad de agua es la de la FAO, no la de variedades locales.
- Los datos son por **municipio**, no por parcela. El SIAP municipal puede no reflejar pérdidas de parcelas individuales.
- El suelo es regional (1:250,000) y no cambia la probabilidad.

## Equipo Addr-arpa

- **Axel Guzmán** ([@AAGM1](https://github.com/AAGM1)): recopilación, limpieza y validación de todos los datos (CONAGUA/CLICOM, SIAP, CHIRPS v3, INEGI) y su [repositorio reproducible](https://github.com/AAGM1/recopilacion-datos-hakaton); modelo de probabilidad y su validación; predicción durante el temporal; validación de CHIRPS contra ERA5; análisis de suelo; desarrollo de las dos Lambdas, la API y la web; despliegue en AWS (endpoint de SageMaker, Lambda, API Gateway, Amplify, EventBridge, S3)
- **Walberto Lara** ([@walbertoLara](https://github.com/walbertoLara)): intérprete de lenguaje natural con Amazon Bedrock (Nova Lite), glosario de ~300 modismos del campo morelense, notas de suelo y calendario de siembra
- **Derek Salgado** ([@salgadoderek5](https://github.com/salgadoderek5)): administración de la cuenta de AWS (SageMaker, roles y permisos IAM del equipo), investigación de los servicios de AWS y de las fuentes de datos, apoyo en la definición del problema; presentación en video