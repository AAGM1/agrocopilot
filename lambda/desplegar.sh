#!/bin/bash
# Despliega endpoint SageMaker + Lambda + API Gateway. Correr en CloudShell desde la raíz del repo.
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
  "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Effect\":\"Allow\",\"Action\":\"sagemaker:InvokeEndpoint\",\"Resource\":\"arn:aws:sagemaker:$REGION:$CUENTA:endpoint/$EP\"},{\"Effect\":\"Allow\",\"Action\":\"bedrock:InvokeModel\",\"Resource\":\"*\"}]}"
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
VARS="Variables={AGRO_ENDPOINT=$EP,BEDROCK_REGION=$REGION,BEDROCK_MODEL=amazon.nova-lite-v1:0,USAR_BEDROCK=1}"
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
