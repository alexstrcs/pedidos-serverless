"""Clientes AWS e utilitários compartilhados entre as funções.

Os clientes são criados fora do handler (e reaproveitados entre invocações
no mesmo ambiente de execução). Isso evita recriar conexões a cada chamada
e reduz a latência depois do cold start.
"""

import decimal
import functools
import json
import os
import time

import boto3


@functools.cache
def tabela():
    return boto3.resource("dynamodb").Table(os.environ["TABELA_PEDIDOS"])


@functools.cache
def sqs():
    return boto3.client("sqs")


@functools.cache
def sns():
    return boto3.client("sns")


@functools.cache
def secrets():
    return boto3.client("secretsmanager")


# Cache do segredo: evita chamar o Secrets Manager em toda invocação
# (custo + latência + limite de requisições), mas renova de tempos em tempos
# para pegar uma rotação da chave.
_TTL_SEGREDO = 300
_cache_segredo = {"valor": None, "expira": 0.0}


def chave_gateway():
    agora = time.monotonic()
    if _cache_segredo["valor"] is None or agora >= _cache_segredo["expira"]:
        resp = secrets().get_secret_value(SecretId=os.environ["SEGREDO_GATEWAY_ID"])
        _cache_segredo["valor"] = json.loads(resp["SecretString"])["api_key"]
        _cache_segredo["expira"] = agora + _TTL_SEGREDO
    return _cache_segredo["valor"]


def limpar_caches():
    """Usado pelos testes para começar cada caso do zero."""
    for f in (tabela, sqs, sns, secrets):
        f.cache_clear()
    _cache_segredo.update(valor=None, expira=0.0)


def _json_default(valor):
    # O DynamoDB devolve números como Decimal. Valores monetários ficam em
    # centavos (inteiros) justamente para não ter problema de ponto flutuante.
    if isinstance(valor, decimal.Decimal):
        return int(valor)
    raise TypeError(f"Tipo não serializável: {type(valor)}")


def resposta(status, corpo):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(corpo, default=_json_default, ensure_ascii=False),
    }


def usuario_logado(event):
    """ID do usuário vindo do token do Cognito (validado pelo API Gateway).

    Nunca confie em um cliente_id mandado no corpo da requisição.
    """
    try:
        return event["requestContext"]["authorizer"]["claims"]["sub"]
    except (KeyError, TypeError):
        return None
