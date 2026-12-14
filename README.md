# 🌽 AgroCopilot Morelos

**Copiloto para campesinos de temporal (sin riego) en Morelos.** El productor escribe como habla —*"soy de Cuautla, quiero sembrar maíz, ¿me conviene?"*— y AgroCopilot le responde qué tan probable es que la lluvia de junio a septiembre le alcance a su cultivo, y si no, qué alternativas le convienen más.

Hackathon **AWS desde Cero 2026 (Código Facilito)** · Reto 1: *Copilotos inteligentes* · Equipo **Addr-arpa**

- 🌐 **Demo en línea:** https://main.d275dv9992l57t.amplifyapp.com
- 🎥 **Video:** _(enlace)_

---

## El problema

En Morelos la mayor parte del maíz, sorgo y frijol se siembra **de temporal**: si la lluvia no alcanza, se pierde la inversión. La decisión de qué sembrar se toma **antes** de que empiecen las lluvias, casi siempre con intuición. AgroCopilot convierte 70 años de registros de lluvia en una respuesta sencilla, en el lenguaje del campesino.

## Qué hace

- Entiende preguntas con modismos de Morelos ("Zaca", "Cuerna", "milpa", "¿sí rifa?"), abreviaturas de WhatsApp y faltas de ortografía.
- Calcula, para su municipio, la **probabilidad de que la lluvia jun–sep alcance** a 6 cultivos (maíz, sorgo, frijol, cacahuate, jitomate y tomate verde).
- Da un **veredicto** (conviene / riesgoso / no conviene) y **alternativas** con rendimiento y valor bruto según el SIAP.
- Permite elegir un **pronóstico de El Niño / La Niña**.
- Agrega el **inicio típico de lluvias**, la **ventana de siembra** y una **nota del suelo** de las tierras de temporal del municipio (INEGI).
- **Consulta durante el temporal** (1 de julio, 1 de agosto, 1 de septiembre): con la lluvia que ya cayó, recalcula si alcanza lo que falta. La lluvia del temporal en curso se descarga sola cada día (satélite CHIRPS v3).
- **Modo simulación:** responde como si fuera una fecha de un año pasado (2010–2026), usando solo datos anteriores, y luego compara con lo que pasó de verdad.

## Arquitectura

```mermaid
flowchart LR
    U[Campesino<br>navegador / celular] --> A[AWS Amplify<br>web estática]
    A -->|POST| G[Amazon API Gateway<br>HTTP API]
    G --> L[AWS Lambda<br>Python 3.12]
    L -->|interpreta y redacta| B[Amazon Bedrock<br>Nova Lite]
    L -->|probabilidad| S[Endpoint serverless<br>Amazon SageMaker]
    S --- M[(Amazon S3<br>modelo + datos)]
    N[SageMaker Studio<br>entrenamiento] --> M
    E[Amazon EventBridge<br>diario] --> LL[AWS Lambda<br>actualiza-lluvia]
    LL -->|CHIRPS v3| M
    L -->|lluvia del temporal| M
```

| Servicio | Para qué se usa |
|---|---|
| **Amazon SageMaker** | Studio para explorar datos y entrenar; **endpoint serverless** (`agrocopilot-temporal`) que sirve la regresión logística |
| **Amazon Bedrock (Nova Lite)** | Extrae municipio, cultivo y riego de lenguaje informal (glosario de ~300 modismos) y redacta la respuesta final en máximo 4 líneas, sin inventar cifras |
| **AWS Lambda** | Orquesta: lluvia típica del municipio → endpoint → Bedrock, con respaldos si algún servicio falla |
| **Amazon API Gateway** | API HTTP pública con CORS |
| **AWS Amplify** | Hospeda la web |
| **Amazon EventBridge + Lambda `actualiza-lluvia`** | Cada día revisa si CHC publicó un mes nuevo de CHIRPS v3 (jun–sep), lo muestrea en las estaciones y guarda la lluvia por municipio en S3 |
| **Amazon S3** | Artefactos del modelo, datos y lluvia del temporal en curso |
| **IAM / CloudShell** | Roles con mínimo privilegio y despliegue con un solo script (`lambda/desplegar.sh`) |

**Tolerante a fallas:** si el endpoint está frío o falla, la Lambda calcula con los mismos coeficientes; si Bedrock no responde, interpreta con búsqueda aproximada y contesta con una plantilla. La web indica en cada respuesta de dónde salió la probabilidad (SageMaker o local) y quién redactó el texto (Bedrock o plantilla).

## Datos

| Fuente | Uso |
|---|---|
| **CONAGUA – CLICOM** (80 estaciones de Morelos, diarios 1955–2025) | Lluvia jun–sep por estación y año; inicio de lluvias |
| **NOAA – ONI** | Fase de El Niño / La Niña de cada verano |
| **SIAP** (temporal, primavera-verano) | Rendimiento, precio rural y qué se siembra en cada municipio |
| **CHIRPS v3** (CHC, UCSB) | Lluvia mensual del temporal en curso y de 2026 (sin estaciones aún). Validado contra 58 estaciones 2022–2025: r temporada 0.82, sesgo +6 % |
| **INEGI – Edafología 1:250,000 + Uso de Suelo Serie VIII** | Suelo en las tierras de temporal de cada municipio (informativo, no cambia la probabilidad) |
| **FAO** | Agua que necesita cada cultivo (se usa el punto medio del rango para buen rendimiento y el mínimo) |

- **3,265** temporadas estación-año, **2,917** con calidad suficiente (jun–sep completos, sin meses en 0 mm).
- Los **36 municipios** están cubiertos. Si un municipio tiene menos de 15 temporadas propias, se agregan estaciones vecinas (máx. 25 km). La lluvia típica se calcula con **IDW**: peso = temporadas / max(distancia, 3 km)².
- El pipeline completo y reproducible está en [recopilacion-datos-hakaton](https://github.com/AAGM1/recopilacion-datos-hakaton).

### ¿Por qué no usamos datos satelitales/reanálisis (ERA5)?
Antes de decidir, comparamos ERA5 (vía Open-Meteo) contra la estación CONAGUA de Zacatepec, 2015–2025. En temperatura coincide bien (r ≈ 0.85), pero en lluvia no: r = 0.35 en lluvia diaria y, en el total de junio–septiembre, r = 0.46 con un error medio de 20 % y de hasta 55 % en un año. Como el veredicto depende de unos cuantos cientos de milímetros, todo AgroCopilot usa estaciones reales y, donde no hay estación, las vecinas más cercanas.

## Modelo

**Regresión logística** que estima P(lluvia jun–sep ≥ agua que necesita el cultivo).

- Variables: `log(agua_cultivo / lluvia_típica_estación)`, fase de El Niño, fase de La Niña y sus interacciones.
- Se entrena con estaciones con 15 temporadas o más. La lluvia típica de cada fila se calcula *leave-one-out* (sin su propio año).
- El Niño entra **como probabilidad**: sin pronóstico se usa su frecuencia histórica (El Niño 17 %, La Niña 14 % de los veranos).
- Hallazgo: en Morelos, **con El Niño la lluvia de jun–sep baja en promedio 13 %; con La Niña sube 7 %**.

### Validación honesta
Validación cruzada **agrupada por año** (GroupKFold, 10 particiones): el modelo siempre se evalúa con años completos que nunca vio.

| Modelo | Brier ↓ | AUC ↑ |
|---|---|---|
| Logística + fase de El Niño | **0.0810** | **0.788** |
| Logística sin El Niño | 0.0817 | 0.773 |
| Promedio histórico de la estación (línea base) | 0.0817 | 0.777 |

La mejora con El Niño es modesta y supone conocer la fase del verano; sin pronóstico, el modelo equivale al promedio histórico. **AgroCopilot no "predice el clima"**: da una estimación de riesgo estable, comparable entre municipios y cultivos, y la ajusta si hay pronóstico de El Niño.

**Veredicto:** *conviene* si la probabilidad de buen rendimiento es de 80 % o más; *riesgoso* si no, pero la de juntar el mínimo es de 80 % o más; *no conviene* en otro caso.

**Ejemplo (simulación 2023, Jojutla, El Niño):** al 1 de enero el copiloto daba al maíz 58 % de buen rendimiento → **RIESGOSO**, y recomendaba frijol. En realidad llovieron 461 mm contra 726 típicos: al maíz no le alcanzó.

## Estructura del repositorio

```
data/            CSV procesados (lluvia, estaciones por municipio, SIAP, cultivos, suelo)
notebooks/       entrenar_temporal.ipynb (SageMaker: entrenamiento y validación)
sagemaker/       inference.py + modelo.json (código del endpoint)
lambda/          lambda_function.py, construir_datos.py, desplegar.sh, datos.json
web/             index.html (Amplify)
demo_local/      app de escritorio (customtkinter) + interprete.py (Bedrock)
```

## Cómo reproducirlo

```bash
# 1. Regenerar datos de la Lambda y coeficientes del modelo
pip install -r demo_local/requirements.txt
python lambda/construir_datos.py

# 2. Desplegar en AWS (desde CloudShell, us-east-1)
bash lambda/desplegar.sh
```

El script crea el bucket, los roles, el endpoint serverless, la Lambda y la API, y prueba el resultado. La web se sube a Amplify con `web/index.html` apuntando a la URL de la API.

## Estado de Amazon Bedrock

El código de Bedrock está integrado y probado en local (`demo_local/interprete.py`). Durante el hackathon, la cuota diaria de tokens de Nova Lite de nuestras cuentas nuevas estaba en 0 (caso de soporte AWS abierto). La Lambda intenta Bedrock y, si no responde, usa el respaldo; se activa con la variable `USAR_BEDROCK=1`, sin cambiar código.

## Limitaciones

- Considera solo la cantidad de lluvia jun–sep, no su distribución (canícula, excesos).
- La necesidad de agua es la de la FAO, no la de variedades locales.
- La nota de suelo es regional (1:250,000), no de la parcela. Probamos el suelo como predictor contra el SIAP (validación fuera de muestra por municipio y por año) y no mejoró la predicción, así que se muestra como información y no modifica la probabilidad. SoilGrids e INIFAP se evaluaron y se descartaron; el detalle está en el repositorio de datos.

## Equipo Addr-arpa

- **Axel Guzmán** ([@AAGM1](https://github.com/AAGM1)): datos, modelo, infraestructura en AWS
- **Walberto Lara** ([@walbertoLara](https://github.com/walbertoLara)): intérprete con Bedrock, glosario de modismos, suelo y calendario
- **salgadoderek5**: _(rol)_
