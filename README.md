# 🌽 AgroCopilot Morelos

### Aprendizaje automático aplicado a la toma de decisiones en la agricultura de temporal

**Hackathon AWS desde Cero 2026 — Código Facilito** · Reto 1: *Copilotos inteligentes* · Equipo **Addr-arpa** · Morelos, México

| Recurso | Enlace |
|---|---|
| 🌐 **Aplicación web (demo en línea)** | [Probar AgroCopilot](https://main.d275dv9992l57t.amplifyapp.com) |
| 🎥 **Video de demostración** | [Ver video](https://youtu.be/yw6urhdLmgU) |
| 🗂️ **Repositorio de datos e investigación** | [recopilacion-datos-hakaton](https://github.com/AAGM1/recopilacion-datos-hakaton) |

---

## Resumen para el jurado

- **Problema:** en Morelos el maíz, el sorgo y el frijol se siembran de temporal. Si la lluvia no alcanza, se pierde la inversión, y las decisiones (qué sembrar, si seguir invirtiendo a media temporada) se toman con intuición.
- **Solución:** un copiloto web donde el productor escribe como habla (*"acá por Tlaquiltenango pega bien recio la canícula, ¿qué aguanta más, el maíz o el sorgo?"*) y recibe un veredicto claro (**sí conviene / es riesgoso / no conviene**), una frase como *"le alcanza en 7 de cada 10 años"*, alternativas y avisos.
- **Cómo lo sabe:** un modelo de **regresión logística servido por un endpoint serverless de Amazon SageMaker**, entrenado con 70 años de lluvia de 80 estaciones de CONAGUA, más lluvia satelital del temporal en curso (CHIRPS v3), producción real (SIAP) y suelo (INEGI).
- **AWS:** SageMaker (Studio + endpoint serverless) · Lambda ×2 · API Gateway · Amplify · EventBridge · S3 · IAM · CloudShell · Bedrock (integrado en el código; ver [Estado de Bedrock](#estado-de-amazon-bedrock)).
- **Antes y durante el temporal:** consulta al 1 de enero, 1 de julio, 1 de agosto y 1 de septiembre. La lluvia del temporal en curso **se descarga sola cada día**.
- **Probado contra la realidad:** el modo simulación responde como si fuera una fecha de un año pasado, sin ver el futuro, y luego muestra lo que pasó.

> **Resultado real — Jojutla 2023, maíz:** al 1 de enero, con El Niño, el sistema dio **58 % → riesgoso** y sugirió frijol. Al 1 de julio, con solo 40 mm de lluvia en junio (lo normal son 193), bajó a **21 % → no conviene**. Ese año llovieron 461 mm contra 726 típicos: al maíz **no le alcanzó**.

---

## Arquitectura en AWS

```mermaid
flowchart LR
    U[Productor<br>navegador / celular] --> A[AWS Amplify<br>aplicación web]
    A -->|POST| G[Amazon API Gateway<br>HTTP API]
    G --> L[AWS Lambda<br>agrocopilot]
    L -->|probabilidad| S[Amazon SageMaker<br>endpoint serverless]
    L -.->|interpreta y redacta| B[Amazon Bedrock<br>Nova Lite]
    L -->|lluvia del temporal| M[(Amazon S3)]
    S --- M
    N[SageMaker Studio<br>datos y entrenamiento] --> M
    E[Amazon EventBridge<br>diario] --> LL[AWS Lambda<br>actualiza-lluvia]
    LL -->|descarga| C[(CHIRPS v3<br>CHC · UCSB)]
    LL -->|lluvia por municipio| M
```

*Línea punteada: integrado en el código, sin cuota disponible durante el hackathon.*

| Servicio | Cómo lo usamos |
|---|---|
| **Amazon SageMaker Studio** | Exploración de datos, construcción de datasets, entrenamiento y validación del modelo (`notebooks/entrenar_temporal.ipynb`). |
| **Amazon SageMaker (endpoint serverless)** | `agrocopilot-temporal` sirve la regresión logística (`sagemaker/inference.py`). Al ser serverless, no cobra mientras nadie consulta. |
| **AWS Lambda `agrocopilot`** | Orquesta cada consulta: interpreta el mensaje, pide la probabilidad al endpoint, incorpora la lluvia ya caída y arma la respuesta para el productor y el análisis técnico. Los datos pesados se precalculan (`lambda/datos.json`). |
| **AWS Lambda `agrocopilot-actualiza-lluvia`** | Descarga la lluvia mensual de CHIRPS v3, la muestrea en las estaciones de cada municipio, calcula la lluvia municipal (IDW) y la guarda en S3. Usa una capa con `rasterio`. |
| **Amazon EventBridge** | Ejecuta `actualiza-lluvia` todos los días. Si el mes aún no se publica, se reintenta al día siguiente sin duplicar datos. |
| **Amazon S3** | Artefacto del modelo, capa de Lambda y `lluvia/actual.json`, la lluvia del temporal en curso. |
| **Amazon API Gateway** | API HTTP pública con CORS para la aplicación web. |
| **AWS Amplify** | Alojamiento de la aplicación web (`web/index.html`). |
| **Amazon Bedrock (Nova Lite)** | Diseñado para interpretar lenguaje informal (glosario de ~300 modismos) y redactar la respuesta solo con las cifras del análisis. Integrado en el código; sin cuota disponible durante el hackathon. |
| **AWS IAM + CloudShell** | Un rol por función con permisos mínimos (en S3, el copiloto solo lee `lluvia/*` y la función de lluvia solo escribe ahí). Todo se despliega con un script: `lambda/desplegar.sh`. |

**Separación de responsabilidades:** SageMaker calcula las probabilidades y el modelo de lenguaje solo las comunica. Así, las cifras siempre salen del modelo estadístico, nunca de un texto generado.

**Tolerancia a fallas:**
- Si el endpoint de SageMaker no responde, la Lambda calcula con los mismos coeficientes.
- Si Bedrock no responde, un intérprete de respaldo entiende el mensaje y una plantilla redacta la respuesta.
- Si todavía no hay lluvia del temporal en curso, lo dice en vez de inventar.
- Cada respuesta indica de dónde salió la probabilidad (SageMaker o local) y quién redactó el texto (Bedrock o plantilla).

---

## Qué hace

**Responde en dos niveles**
- **Para el productor:** veredicto con color, una frase en palabras sencillas, qué hacer (alternativas, cuándo sembrar, riego de auxilio) y avisos.
- **Para el técnico (plegado):** probabilidades, requerimiento hídrico del cultivo (FAO), rendimiento y valor bruto (SIAP), estaciones usadas, calendario de siembra y fuentes.

**Seis cultivos:** maíz, sorgo, frijol, cacahuate, jitomate y tomate verde.

**Cuatro momentos del ciclo agrícola**

| Fecha de consulta | Qué considera |
|---|---|
| 1 de enero | Lluvia histórica y, si se elige, escenario de El Niño / La Niña |
| 1 de julio | Más la lluvia observada en junio |
| 1 de agosto | Más la lluvia de junio y julio |
| 1 de septiembre | Más la lluvia de junio, julio y agosto |

**Entiende cómo habla el productor (intérprete de respaldo, activo hoy)**
- Apodos de municipios ("Zaca", "Cuerna") y faltas de ortografía en nombres de municipios.
- Diminutivos y sinónimos de cultivos ("maicito", "frijolitos", "milpa", "elote").
- Comparación de dos cultivos en una pregunta ("¿el maíz o el sorgo?").
- Descripción de su propia tierra ("está medio arenoso", "se seca luego luego", "tierra negra").
- Contexto: si falta el municipio, lo pregunta y recuerda lo anterior.

Con Bedrock activo, el intérprete añade el glosario de ~300 modismos del campo morelense.

**Avisos**
- **Mes seco:** si un mes ya observado llovió menos de la mitad de lo normal, lo avisa, aunque el total vaya bien. Es un dato observado, no una predicción de pérdidas.
- **Suelo:** grupos de suelo, textura y presencia de suelos someros **en las tierras de temporal** del municipio (INEGI). Es contexto: no modifica la probabilidad (ver [Suelo](#investigación-de-suelo)).

---

## Casos reales (modo simulación, sin ver el futuro)

| Caso | Lo que dijo AgroCopilot | Lo que pasó |
|---|---|---|
| **Jojutla 2023, maíz** | 1 ene (con El Niño): 58 % → riesgoso. 1 jul (sin escenario ENSO; junio con 40 mm contra 193): **21 % → no conviene**. | 461 mm contra 726 típicos. **No** le alcanzó. |
| **Jojutla 2026, maíz** (lluvia satelital) | 1 jul (273 mm contra 192): 91 % → conviene. 1 ago (julio con la mitad de lo normal): → **riesgoso**. 1 sep: 34 %. | 554 mm contra 730. **No** le alcanzó. |
| **Puente de Ixtla 2018, maíz** | 1 ene: 71 % → riesgoso. 1 ago: 62 % → riesgoso, con aviso: *"julio llovió 36 mm contra 187 normales"*. | El total sí alcanzó (884 mm contra 747), pero el julio seco golpeó a quien sembró en junio. |

Estos casos ilustran el funcionamiento del sistema. No son, por sí solos, una validación estadística ni una demostración de pérdidas evitadas.

---

## Modelo y validación

**Qué estima:** `P(lluvia acumulada jun–sep ≥ requerimiento hídrico del cultivo)`. No predice rendimiento ni humedad del suelo: la lluvia suficiente es solo uno de los factores de la cosecha.

**Regresión logística** con:
- `log(requerimiento del cultivo / lluvia típica de la estación)`, calculada *leave-one-out* (sin su propio año);
- indicadores de El Niño y La Niña, y sus interacciones.

Sin pronóstico, El Niño entra con su frecuencia histórica (17 % de los veranos; La Niña, 14 %). En Morelos, **con El Niño la lluvia de jun–sep baja en promedio 13 %; con La Niña sube 7 %**.

**Durante el temporal** hay un modelo por fecha de consulta. Agrega la lluvia ya caída y su diferencia con lo normal, y estima si alcanza **lo que falta** con la lluvia típica de los meses restantes.

**Validación cruzada agrupada por año** (GroupKFold, 10 particiones): el modelo siempre se evalúa con años completos que nunca vio.

| Modelo | Brier ↓ | AUC ↑ |
|---|---|---|
| Regresión logística + ENSO | **0.0810** | **0.788** |
| Regresión logística sin ENSO | 0.0817 | 0.773 |
| Promedio histórico de la estación (línea base) | 0.0817 | 0.777 |

ENSO aporta una mejora modesta: 0.86 % menos Brier y +0.011 de AUC frente a la línea base. **AgroCopilot no "predice el clima"**: da una estimación de riesgo estable y comparable entre municipios y cultivos, la ajusta con El Niño / La Niña y la actualiza con la lluvia real durante el temporal.

**Veredicto (reglas de interpretación, no límites agronómicos)**

| Veredicto | Criterio |
|---|---|
| Conviene | Probabilidad de alcanzar el requerimiento recomendado ≥ 80 % |
| Riesgoso | Menos de 80 % para el recomendado, pero ≥ 80 % para el mínimo |
| No conviene | Menos de 80 % para el mínimo |

La interfaz lo expresa como "N de cada 10 años", redondeado hacia abajo para que siempre cuadre con el veredicto.

---

## Datos y fuentes

| Fuente | Uso |
|---|---|
| **CONAGUA – CLICOM** (80 estaciones, diarios 1955–2025) | Lluvia por estación, mes y año; inicio de lluvias; entrenamiento |
| **CHIRPS v3** (Climate Hazards Center, UCSB) | Lluvia del temporal en curso y de 2026 |
| **NOAA – ONI** | Fase de El Niño / La Niña de cada verano |
| **SIAP** | Rendimiento, superficie, siniestro y precio rural por municipio |
| **INEGI – Edafología Serie II** + **Uso de Suelo Serie VIII** | Suelo en las tierras de temporal |
| **FAO** | Requerimiento hídrico de referencia por cultivo |

- **3,265** temporadas estación-año; **2,917** con calidad suficiente (jun–sep completos, sin meses en 0 mm).
- **36 de 36 municipios.** Si un municipio tiene menos de 15 temporadas propias, se agregan estaciones vecinas (máx. 25 km). Lluvia municipal por IDW: `peso = temporadas / max(distancia_km, 3)²`.

**¿Por qué CHIRPS para la lluvia en vivo?** Lo comparamos contra 58 estaciones CLICOM (jun–sep 2022–2025, 194 temporadas):

| Fuente | r por temporada | Error medio | Sesgo |
|---|---|---|---|
| **CHIRPS v3** | **0.82** | **18 %** | +6 % |
| ERA5 (Open-Meteo) | 0.41 | 40 % | — |

La elección se basa en el desempeño en esta región y este periodo, y no implica que CHIRPS sea mejor que ERA5 en cualquier aplicación.

---

## Investigación de suelo

- **Delimitación agrícola:** cruzamos la edafología del INEGI con la agricultura de temporal de la Serie VIII. Así la descripción representa donde se siembra, no los cerros: en Morelos el leptosol ocupa 28 % del territorio, pero solo 11 % de las tierras de temporal.
- **Prueba como predictor:** relacionamos el % de suelo grueso o somero con el rendimiento y el siniestro del SIAP, con validación **fuera de muestra** por municipio y por año. **No mejoró la predicción**, así que el suelo **no modifica la probabilidad** y se muestra como contexto.
- **Indicador descriptivo:** `predominio_suelo_grueso_o_somero` se activa cuando el suelo grueso o somero (clases excluyentes) ocupa ≥ 50 % de las tierras de temporal. Es un criterio de predominancia, no un umbral de riesgo validado. En Jiutepec se usa el municipio completo porque tiene menos de 10 ha de temporal.
- **Fuentes descartadas:**
  - **SoilGrids:** su capacidad de campo casi no varía con la textura medida en laboratorio, así que invierte el agua disponible.
  - **INIFAP:** valores no interpretables con las unidades disponibles.

  Ambas se conservan en el repositorio de datos.

---

## Estado de Amazon Bedrock

- La integración con **Amazon Nova Lite** está implementada en el intérprete (`demo_local/interprete.py`) y en la Lambda.
- Durante el hackathon, la cuenta de despliegue tuvo la cuota diaria de tokens de Nova Lite en 0, y la cuenta del equipo rechazó la operación. Soporte de AWS rechazó el aumento por el historial de la cuenta.
- La integración **ya está activa** (`USAR_BEDROCK=1`): la Lambda intenta Bedrock en cada consulta y, si no responde, usa el respaldo. La web lo indica con la etiqueta "Texto: plantilla".
- La probabilidad no depende de Bedrock: siempre sale del modelo estadístico.

---

## Limitaciones

- Estima suficiencia de lluvia, no rendimiento. La lluvia acumulada no captura su reparto; el aviso de mes seco lo compensa solo con meses ya observados.
- Los requerimientos hídricos son de referencia (FAO) y pueden variar por variedad, etapa y condiciones locales.
- La lluvia satelital tiene incertidumbre, y el suelo es regional (1:250,000).
- Los resultados son municipales, no de parcela. El SIAP municipal puede no reflejar pérdidas individuales.
- Los veredictos son reglas orientativas. El impacto real requiere validación con productores en campo.

---

## Cómo reproducirlo

```bash
git clone https://github.com/AAGM1/agrocopilot.git && cd agrocopilot
pip install -r demo_local/requirements.txt
python lambda/construir_datos.py      # datos de la Lambda y coeficientes del modelo
bash lambda/desplegar.sh              # desde AWS CloudShell, us-east-1
```

`desplegar.sh`:
- crea el bucket, los roles y el endpoint serverless;
- crea o actualiza las dos Lambdas, la API y la capa con `rasterio`;
- programa EventBridge;
- prueba el copiloto y la descarga de lluvia.

La web se publica en Amplify con `web/index.html` apuntando a la API. El despliegue requiere permisos y cuotas suficientes, y puede generar cargos.

```text
data/         CSV procesados (lluvia, CHIRPS, estaciones por municipio, SIAP, cultivos, suelo)
notebooks/    entrenar_temporal.ipynb (SageMaker Studio)
sagemaker/    inference.py + modelo.json (endpoint)
lambda/       lambda_function.py, actualiza_lluvia.py, construir_datos.py, desplegar.sh, datos.json, estaciones.json
web/          index.html (Amplify)
demo_local/   app de escritorio, copiloto.py, interprete.py (Bedrock), temporal.py
```

---

## Equipo Addr-arpa

**Axel Guzmán** · [@AAGM1](https://github.com/AAGM1)
- Investigación, recopilación, limpieza y validación de información meteorológica, agrícola y edafológica; repositorio de datos.
- Diseño, entrenamiento y validación del modelo probabilístico y de los modelos durante el temporal.
- Comparación y selección de la fuente satelital (CHIRPS contra ERA5); investigación de suelo.
- Desarrollo de las funciones Lambda, la API y la aplicación web; despliegue de SageMaker, Lambda, API Gateway, Amplify, EventBridge y S3.

**Walberto Lara** · [@walbertoLara](https://github.com/walbertoLara)
- Desarrollo del intérprete de lenguaje natural e integración en código con Amazon Bedrock (Nova Lite).
- Glosario de ~300 expresiones y modismos regionales.
- Notas de suelo y calendarios de siembra.

**Derek Salgado** · [@salgadoderek5](https://github.com/salgadoderek5)
- Administración de la cuenta de AWS del equipo, y de sus roles y permisos IAM.
- Apoyo en la administración de recursos de SageMaker.
- Investigación de servicios de AWS y fuentes de información; participación en la definición del problema.
- Presentación del proyecto en video.

---

## Fuentes y referencias

| Institución | Recurso |
|---|---|
| CONAGUA | [Servicio Meteorológico Nacional](https://smn.conagua.gob.mx/) |
| CLICOM | [Base de datos climatológica](https://clicom-mex.cicese.mx/) |
| CHIRPS | [Climate Hazards Center](https://www.chc.ucsb.edu/data/chirps) |
| NOAA | [Climate Prediction Center](https://www.cpc.ncep.noaa.gov/) |
| SIAP | [Información agroalimentaria](https://nube.siap.gob.mx/) |
| INEGI | [Edafología](https://www.inegi.org.mx/temas/edafologia/) · [Uso de suelo y vegetación](https://www.inegi.org.mx/temas/usosuelo/) |
| ISRIC | [SoilGrids](https://soilgrids.org/) |
| INIFAP | [Información climática y edafológica](https://clima.inifap.gob.mx/) |
| FAO | [Crop evapotranspiration — Irrigation and Drainage Paper 56](https://www.fao.org/4/X0490e/X0490E00.htm) |

La información pertenece a sus respectivas instituciones.

---

**La tecnología no puede decidir cuándo va a llover, pero puede ayudar al productor a decidir mejor qué hacer con la información disponible.**
