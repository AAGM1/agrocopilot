# Estado del proyecto (12 dic, noche)

## Listo
- Dataset con 80 estaciones CONAGUA y los 36 municipios cubiertos (propias + vecinas con IDW). Ver data/municipio_estaciones.csv
- Modelo de regresión logística entrenado en SageMaker (notebooks/entrenar_temporal.ipynb)
- Endpoint serverless "agrocopilot-temporal" (us-west-2) respondiendo
- notebooks/probar_modelo.py: prueba local del modelo nuevo por municipio

## Bloqueado
- Bedrock: la cuenta del equipo da "Operation not allowed" en todos los modelos (incluso Nova). Ya se preguntó a la mentora.
- Plan B: cuenta personal de Axel, en verificación (cuotas de Bedrock en 0 hasta que termine).

## Siguiente
1. Reentrenar con el dataset nuevo (solo estaciones con 15+ temporadas) y redesplegar el endpoint
2. Lambda: IDW por municipio + llamada al endpoint + Bedrock (Nova Lite)
3. API Gateway + web en Amplify
4. README final y video (máx. 5 min). Entrega: 14 dic 23:59
