#!/bin/bash
# Despliega endpoint SageMaker + Lambda + API Gateway + lluvia automática (EventBridge -> Lambda -> S3).
# Correr en CloudShell desde la raíz del repo.
set -e
REGION=us-east-1
CUENTA=$(aws sts get-caller-identity --query Account --output text)
BUCKET=sagemaker-agrocopilot-$CUENTA
EP=agrocopilot-temporal
export AWS_DEFAULT_REGION=$REGION

echo "== 1. Bucket y paquete del modelo"
aws s3 mb s3://$BUCKET 2>/dev/null || true
rm -rf /tmp/pkg && mkdir -p /tmp/pkg/code
cp sagemaker/modelo.json /tmp/pkg/ && cp sagemaker/inference.py /tmp/pkg/code/
tar -czf /tmp/model.tar.gz -C /tmp/pkg modelo.json code/inference.py
aws s3 cp /tmp/model.tar.gz s3://$BUCKET/agrocopilot/endpoint/model.tar.gz

echo "== 2. Roles"
aws iam create-role --role-name agrocopilot-sagemaker --assume-role-policy-document \
  '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"sagemaker.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null 2>&1 || true
aws iam attach-role-policy --role-name agrocopilot-sagemaker --policy-arn arn:aws:iam::aws:policy/AmazonSageMakerFullAccess
aws iam create-role --role-name agrocopilot-lambda --assume-role-policy-document \
  '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null 2>&1 || true
aws iam attach-role-policy --role-name agrocopilot-lambda --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
aws iam put-role-policy --role-name agrocopilot-lambda --policy-name agrocopilot --policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"sagemaker:InvokeEndpoint\",\"Resource\":\"arn:aws:sagemaker:$REGION:$CUENTA:endpoint/$EP\"},{\"Effect\":\"Allow\",\"Action\":\"bedrock:InvokeModel\",\"Resource\":\"*\"},{\"Effect\":\"Allow\",\"Action\":\"s3:GetObject\",\"Resource\":\"arn:aws:s3:::$BUCKET/agrocopilot/lluvia/*\"}]}"
aws iam create-role --role-name agrocopilot-lluvia --assume-role-policy-document \
  '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null 2>&1 || true
aws iam attach-role-policy --role-name agrocopilot-lluvia --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
aws iam put-role-policy --role-name agrocopilot-lluvia --policy-name agrocopilot-lluvia --policy-document \
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":[\"s3:GetObject\",\"s3:PutObject\"],\"Resource\":\"arn:aws:s3:::$BUCKET/agrocopilot/lluvia/*\"},{\"Effect\":\"Allow\",\"Action\":\"s3:ListBucket\",\"Resource\":\"arn:aws:s3:::$BUCKET\"}]}"
echo "Esperando a que IAM propague los roles..." && sleep 15

echo "== 3. Endpoint serverless de SageMaker"
if aws sagemaker describe-endpoint --endpoint-name $EP >/dev/null 2>&1; then
  echo "El endpoint ya existe, lo dejo como está"
else
  aws sagemaker create-model --model-name $EP \
    --execution-role-arn arn:aws:iam::$CUENTA:role/agrocopilot-sagemaker \
    --primary-container "Image=683313688378.dkr.ecr.$REGION.amazonaws.com/sagemaker-scikit-learn:1.2-1-cpu-py3,ModelDataUrl=s3://$BUCKET/agrocopilot/endpoint/model.tar.gz,Environment={SAGEMAKER_PROGRAM=inference.py,SAGEMAKER_SUBMIT_DIRECTORY=/opt/ml/model/code}"
  aws sagemaker create-endpoint-config --endpoint-config-name $EP \
    --production-variants "VariantName=principal,ModelName=$EP,ServerlessConfig={MemorySizeInMB=2048,MaxConcurrency=2}"
  aws sagemaker create-endpoint --endpoint-name $EP --endpoint-config-name $EP
  echo "Creando endpoint (3-6 min)..." && aws sagemaker wait endpoint-in-service --endpoint-name $EP
fi

echo "== 4. Lambda"
rm -rf /tmp/lam && mkdir /tmp/lam
cp lambda/lambda_function.py lambda/datos.json demo_local/interprete.py /tmp/lam/
(cd /tmp/lam && zip -q /tmp/lambda.zip *)
VARS="Variables={AGRO_ENDPOINT=$EP,BEDROCK_REGION=$REGION,BEDROCK_MODEL=amazon.nova-lite-v1:0,USAR_BEDROCK=1,LLUVIA_BUCKET=$BUCKET}"
if aws lambda get-function --function-name agrocopilot >/dev/null 2>&1; then
  aws lambda update-function-code --function-name agrocopilot --zip-file fileb:///tmp/lambda.zip >/dev/null
  aws lambda wait function-updated --function-name agrocopilot
  aws lambda update-function-configuration --function-name agrocopilot --environment "$VARS" >/dev/null
else
  aws lambda create-function --function-name agrocopilot --runtime python3.12 --handler lambda_function.lambda_handler \
    --role arn:aws:iam::$CUENTA:role/agrocopilot-lambda --zip-file fileb:///tmp/lambda.zip \
    --timeout 30 --memory-size 512 --environment "$VARS" >/dev/null
fi
aws lambda wait function-active-v2 --function-name agrocopilot

echo "== 5. API Gateway (HTTP API)"
API=$(aws apigatewayv2 get-apis --query "Items[?Name=='agrocopilot'].ApiId" --output text)
if [ -z "$API" ]; then
  API=$(aws apigatewayv2 create-api --name agrocopilot --protocol-type HTTP \
    --target arn:aws:lambda:$REGION:$CUENTA:function:agrocopilot \
    --cors-configuration AllowOrigins="*",AllowMethods="POST,OPTIONS",AllowHeaders="content-type" \
    --query ApiId --output text)
  aws lambda add-permission --function-name agrocopilot --statement-id api --action lambda:InvokeFunction \
    --principal apigateway.amazonaws.com --source-arn "arn:aws:execute-api:$REGION:$CUENTA:$API/*" >/dev/null
fi
URL=https://$API.execute-api.$REGION.amazonaws.com
echo; echo "API lista: $URL"
echo "Prueba:"
curl -s -X POST $URL -H "content-type: application/json" -d '{"mensaje":"soy de cuautla, quiero sembrar maiz"}' | head -c 600; echo
curl -s -X POST $URL -H "content-type: application/json" -d '{"mensaje":"jojutla maiz","simular":2026,"corte":2}' | head -c 600; echo

echo "== 6. Capa con rasterio (solo la primera vez)"
CAPA=$(aws lambda list-layer-versions --layer-name agrocopilot-rasterio --query "LayerVersions[0].LayerVersionArn" --output text)
if [ "$CAPA" = "None" ] || [ -z "$CAPA" ]; then
  rm -rf /tmp/capa && mkdir -p /tmp/capa/python
  pip3 install --quiet --target /tmp/capa/python --implementation cp --python-version 3.12 --only-binary=:all: \
    --platform manylinux_2_28_x86_64 --platform manylinux2014_x86_64 rasterio numpy
  # rasterio necesita libexpat, que el runtime de Lambda no trae: se copia de CloudShell (mismo Amazon Linux 2023)
  mkdir -p /tmp/capa/lib && cp -L /usr/lib64/libexpat.so.1 /tmp/capa/lib/
  (cd /tmp/capa && zip -q -r /tmp/capa.zip python lib)
  aws s3 cp /tmp/capa.zip s3://$BUCKET/agrocopilot/capas/rasterio.zip
  CAPA=$(aws lambda publish-layer-version --layer-name agrocopilot-rasterio --compatible-runtimes python3.12 \
    --content S3Bucket=$BUCKET,S3Key=agrocopilot/capas/rasterio.zip --query LayerVersionArn --output text)
fi
echo "Capa: $CAPA"

echo "== 7. Lambda que descarga la lluvia del temporal (CHIRPS v3 -> S3)"
rm -rf /tmp/lluvia && mkdir /tmp/lluvia
cp lambda/actualiza_lluvia.py lambda/estaciones.json /tmp/lluvia/
(cd /tmp/lluvia && zip -q /tmp/lluvia.zip *)
LL=agrocopilot-actualiza-lluvia
if aws lambda get-function --function-name $LL >/dev/null 2>&1; then
  aws lambda update-function-code --function-name $LL --zip-file fileb:///tmp/lluvia.zip >/dev/null
  aws lambda wait function-updated --function-name $LL
  aws lambda update-function-configuration --function-name $LL --layers $CAPA \
    --environment "Variables={LLUVIA_BUCKET=$BUCKET}" >/dev/null
else
  aws lambda create-function --function-name $LL --runtime python3.12 --handler actualiza_lluvia.lambda_handler \
    --role arn:aws:iam::$CUENTA:role/agrocopilot-lluvia --zip-file fileb:///tmp/lluvia.zip --layers $CAPA \
    --timeout 300 --memory-size 1024 --environment "Variables={LLUVIA_BUCKET=$BUCKET}" >/dev/null
fi
aws lambda wait function-active-v2 --function-name $LL

echo "== 8. EventBridge: revisar todos los días si CHC publicó un mes nuevo"
REGLA=agrocopilot-lluvia-diaria
REGLA_ARN=$(aws events put-rule --name $REGLA --schedule-expression "cron(17 14 * * ? *)" --query RuleArn --output text)
aws lambda add-permission --function-name $LL --statement-id eventbridge --action lambda:InvokeFunction \
  --principal events.amazonaws.com --source-arn $REGLA_ARN >/dev/null 2>&1 || true
aws events put-targets --rule $REGLA --targets "Id=lluvia,Arn=arn:aws:lambda:$REGION:$CUENTA:function:$LL" >/dev/null

echo "Prueba de la descarga (temporal 2026):"
aws lambda invoke --function-name $LL --cli-read-timeout 310 --payload '{"anio":2026}' \
  --cli-binary-format raw-in-base64-out /tmp/lluvia_out.json >/dev/null && cat /tmp/lluvia_out.json; echo
aws s3 cp s3://$BUCKET/agrocopilot/lluvia/actual.json - | head -c 300; echo
