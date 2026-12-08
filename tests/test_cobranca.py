import json

import pytest
from conftest import evento_api, evento_sqs

from pedidos import cobranca, criar, gateway


def _criar_pedido(valor=25990, chave="k1"):
    resp = criar.handler(
        evento_api({"descricao": "Teclado", "valor_centavos": valor}, {"Idempotency-Key": chave}),
        None,
    )
    return json.loads(resp["body"])["pedido_id"]


@pytest.fixture
def chamadas_gateway(monkeypatch):
    chamadas = []
    original = gateway.cobrar

    def espiao(**kwargs):
        chamadas.append(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(gateway, "cobrar", espiao)
    return chamadas


def _status(aws, pedido_id):
    return aws["tabela"].get_item(Key={"pedido_id": pedido_id})["Item"]["status"]


def test_cobra_pedido_e_marca_como_cobrado(aws, chamadas_gateway):
    pedido_id = _criar_pedido()
    resp = cobranca.handler(evento_sqs(pedido_id), None)

    assert resp == {"batchItemFailures": []}
    assert _status(aws, pedido_id) == "COBRADO"
    assert len(chamadas_gateway) == 1
    assert chamadas_gateway[0]["idempotency_key"] == pedido_id
    assert chamadas_gateway[0]["api_key"] == "chave-teste"


def test_mensagem_duplicada_cobra_uma_unica_vez(aws, chamadas_gateway):
    pedido_id = _criar_pedido()
    cobranca.handler(evento_sqs(pedido_id, pedido_id), None)
    cobranca.handler(evento_sqs(pedido_id), None)

    assert len(chamadas_gateway) == 1
    assert _status(aws, pedido_id) == "COBRADO"


def test_gateway_deduplica_mesmo_se_chamado_de_novo():
    # Cenário: a Lambda cobrou, mas morreu antes de atualizar o DynamoDB.
    # No retry o gateway é chamado de novo e precisa devolver a mesma cobrança.
    primeira = gateway.cobrar(api_key="x", idempotency_key="pedido-1", valor_centavos=100)
    segunda = gateway.cobrar(api_key="x", idempotency_key="pedido-1", valor_centavos=100)
    assert primeira == segunda


def test_falha_reporta_so_a_mensagem_com_problema(aws):
    ok = _criar_pedido(valor=1000, chave="ok")
    recusado = _criar_pedido(valor=gateway.LIMITE_CENTAVOS + 1, chave="caro")

    resp = cobranca.handler(evento_sqs(ok, recusado), None)

    assert resp == {"batchItemFailures": [{"itemIdentifier": "msg-1"}]}
    assert _status(aws, ok) == "COBRADO"
    assert _status(aws, recusado) == "PENDENTE"


def test_pedido_inexistente_e_descartado_sem_erro(aws, chamadas_gateway):
    resp = cobranca.handler(evento_sqs("nao-existe"), None)

    assert resp == {"batchItemFailures": []}
    assert chamadas_gateway == []


def test_segredo_e_lido_uma_vez_e_fica_em_cache(aws, monkeypatch):
    from pedidos import comum

    chamadas = []
    cliente = comum.secrets()
    original = cliente.get_secret_value
    monkeypatch.setattr(cliente, "get_secret_value", lambda **kw: chamadas.append(kw) or original(**kw))

    cobranca.handler(evento_sqs(_criar_pedido(chave="a"), _criar_pedido(chave="b")), None)

    assert len(chamadas) == 1
