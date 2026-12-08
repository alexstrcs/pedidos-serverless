"""POST /pedidos — cria um pedido e coloca a cobrança na fila.

Idempotência: o cliente manda um header Idempotency-Key. O pedido_id é
derivado dessa chave, e a gravação no DynamoDB usa uma escrita condicional
(attribute_not_exists). Se a mesma requisição chegar duas vezes (retry do
app, clique duplo, timeout de rede), o segundo PutItem falha na condição e
devolvemos o pedido que já existe, em vez de criar outro.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone

from botocore.exceptions import ClientError

from pedidos.comum import resposta, sqs, tabela, usuario_logado

logger = logging.getLogger()

# Namespace fixo para gerar UUIDs determinísticos (uuid5)
NAMESPACE_PEDIDOS = uuid.UUID("6f1c2e4a-8a7b-4d5e-9c3f-2b1a0d9e8f7c")


def _validar(corpo):
    if not isinstance(corpo, dict):
        return "O corpo deve ser um objeto JSON"
    descricao = corpo.get("descricao")
    if not isinstance(descricao, str) or not descricao.strip() or len(descricao) > 200:
        return "descricao deve ser um texto de 1 a 200 caracteres"
    valor = corpo.get("valor_centavos")
    if not isinstance(valor, int) or isinstance(valor, bool) or valor <= 0:
        return "valor_centavos deve ser um inteiro positivo"
    return None


def handler(event, context):
    cliente_id = usuario_logado(event)
    if not cliente_id:
        return resposta(401, {"erro": "Não autenticado"})

    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    chave = headers.get("idempotency-key")
    if not chave or len(chave) > 100:
        return resposta(400, {"erro": "Header Idempotency-Key é obrigatório (até 100 caracteres)"})

    try:
        corpo = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return resposta(400, {"erro": "JSON inválido"})

    erro = _validar(corpo)
    if erro:
        return resposta(400, {"erro": erro})

    pedido_id = str(uuid.uuid5(NAMESPACE_PEDIDOS, f"{cliente_id}:{chave}"))
    pedido = {
        "pedido_id": pedido_id,
        "cliente_id": cliente_id,
        "descricao": corpo["descricao"].strip(),
        "valor_centavos": corpo["valor_centavos"],
        "status": "PENDENTE",
        "criado_em": datetime.now(timezone.utc).isoformat(),
    }

    criado = True
    try:
        tabela().put_item(Item=pedido, ConditionExpression="attribute_not_exists(pedido_id)")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        criado = False
        pedido = tabela().get_item(Key={"pedido_id": pedido_id}, ConsistentRead=True)["Item"]
        mesmo_conteudo = (
            pedido["descricao"] == corpo["descricao"].strip()
            and pedido["valor_centavos"] == corpo["valor_centavos"]
        )
        if not mesmo_conteudo:
            return resposta(409, {"erro": "Idempotency-Key já usada com outro conteúdo"})
        logger.info("Requisição repetida, devolvendo pedido existente", extra={"pedido_id": pedido_id})

    # Se a gravação deu certo mas o envio para a fila falhou numa tentativa
    # anterior, o retry do cliente cai aqui e reenvia. Mensagem duplicada na
    # fila não é problema: o consumidor também é idempotente.
    if pedido["status"] == "PENDENTE":
        sqs().send_message(
            QueueUrl=os.environ["FILA_COBRANCA_URL"],
            MessageBody=json.dumps({"pedido_id": pedido_id}),
        )

    if criado:
        logger.info("Pedido criado", extra={"pedido_id": pedido_id})
    return resposta(201 if criado else 200, pedido)
