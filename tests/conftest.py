import json

import boto3
import pytest
from moto import mock_aws

from pedidos import comum, gateway


@pytest.fixture(autouse=True)
def credenciais_falsas(monkeypatch):
    # Garante que nenhum teste fale com uma conta AWS de verdade
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def aws(monkeypatch):
    with mock_aws():
        dynamodb = boto3.resource("dynamodb")
        tabela = dynamodb.create_table(
            TableName="pedidos",
            KeySchema=[{"AttributeName": "pedido_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pedido_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        sqs = boto3.client("sqs")
        fila_url = sqs.create_queue(QueueName="cobranca")["QueueUrl"]
        sns = boto3.client("sns")
        topico_arn = sns.create_topic(Name="confirmacao")["TopicArn"]
        secrets = boto3.client("secretsmanager")
        secrets.create_secret(Name="gateway", SecretString=json.dumps({"api_key": "chave-teste"}))

        monkeypatch.setenv("TABELA_PEDIDOS", "pedidos")
        monkeypatch.setenv("FILA_COBRANCA_URL", fila_url)
        monkeypatch.setenv("TOPICO_CONFIRMACAO_ARN", topico_arn)
        monkeypatch.setenv("SEGREDO_GATEWAY_ID", "gateway")

        comum.limpar_caches()
        gateway._cobrancas.clear()

        yield {"tabela": tabela, "sqs": sqs, "fila_url": fila_url}

        comum.limpar_caches()


def evento_api(body=None, headers=None, path=None, usuario="usuario-1"):
    return {
        "headers": headers or {},
        "body": json.dumps(body) if isinstance(body, dict) else body,
        "pathParameters": path,
        "requestContext": {"authorizer": {"claims": {"sub": usuario}}},
    }


def evento_sqs(*pedido_ids):
    return {
        "Records": [
            {"messageId": f"msg-{i}", "body": json.dumps({"pedido_id": pid})}
            for i, pid in enumerate(pedido_ids)
        ]
    }


def mensagens_na_fila(aws):
    resp = aws["sqs"].receive_message(QueueUrl=aws["fila_url"], MaxNumberOfMessages=10)
    return resp.get("Messages", [])
