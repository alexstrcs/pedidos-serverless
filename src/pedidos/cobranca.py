"""Consumidor da fila de cobrança (SQS -> Lambda).

O SQS padrão entrega cada mensagem *pelo menos uma vez*: a mesma mensagem
pode chegar duas vezes. Por isso o processamento é idempotente em duas camadas:

1. O gateway recebe pedido_id como chave de idempotência, então chamá-lo de
   novo para o mesmo pedido não gera uma segunda cobrança.
2. A mudança PENDENTE -> COBRADO no DynamoDB é condicional. Só quem fizer a
   transição publica a confirmação.

Falhas são reportadas por mensagem (ReportBatchItemFailures): só as que
falharam voltam para a fila, e não o lote inteiro. Depois de 3 tentativas
(maxReceiveCount) a mensagem vai para a DLQ.
"""

import json
import logging
import os
from datetime import datetime, timezone

from botocore.exceptions import ClientError

from pedidos import gateway
from pedidos.comum import chave_gateway, sns, tabela

logger = logging.getLogger()


def handler(event, context):
    falhas = []
    for registro in event["Records"]:
        try:
            pedido_id = json.loads(registro["body"])["pedido_id"]
            processar(pedido_id)
        except Exception:
            logger.exception("Falha ao processar cobrança", extra={"message_id": registro["messageId"]})
            falhas.append({"itemIdentifier": registro["messageId"]})
    return {"batchItemFailures": falhas}


def processar(pedido_id):
    pedido = tabela().get_item(Key={"pedido_id": pedido_id}, ConsistentRead=True).get("Item")
    if not pedido:
        logger.warning("Pedido não encontrado, descartando mensagem", extra={"pedido_id": pedido_id})
        return
    if pedido["status"] != "PENDENTE":
        logger.info("Pedido já processado, ignorando duplicata", extra={"pedido_id": pedido_id})
        return

    cobranca_id = gateway.cobrar(
        api_key=chave_gateway(),
        idempotency_key=pedido_id,
        valor_centavos=int(pedido["valor_centavos"]),
    )

    try:
        tabela().update_item(
            Key={"pedido_id": pedido_id},
            UpdateExpression="SET #status = :cobrado, cobranca_id = :cob, cobrado_em = :agora",
            ConditionExpression="#status = :pendente",
            # "status" é palavra reservada no DynamoDB, por isso o #status
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":cobrado": "COBRADO",
                ":pendente": "PENDENTE",
                ":cob": cobranca_id,
                ":agora": datetime.now(timezone.utc).isoformat(),
            },
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            logger.info("Outra execução já marcou o pedido como cobrado", extra={"pedido_id": pedido_id})
            return
        raise

    sns().publish(
        TopicArn=os.environ["TOPICO_CONFIRMACAO_ARN"],
        Subject="Pedido confirmado",
        Message=f"Seu pedido {pedido_id} ({pedido['descricao']}) foi cobrado com sucesso.",
    )
    logger.info("Pedido cobrado", extra={"pedido_id": pedido_id, "cobranca_id": cobranca_id})
