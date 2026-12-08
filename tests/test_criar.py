import json

from conftest import evento_api, mensagens_na_fila

from pedidos import criar

PEDIDO = {"descricao": "Teclado mecânico", "valor_centavos": 25990}


def test_cria_pedido_e_envia_para_fila(aws):
    resp = criar.handler(evento_api(PEDIDO, {"Idempotency-Key": "abc"}), None)

    assert resp["statusCode"] == 201
    pedido = json.loads(resp["body"])
    assert pedido["status"] == "PENDENTE"
    assert pedido["cliente_id"] == "usuario-1"
    assert pedido["valor_centavos"] == 25990

    msgs = mensagens_na_fila(aws)
    assert len(msgs) == 1
    assert json.loads(msgs[0]["Body"]) == {"pedido_id": pedido["pedido_id"]}


def test_mesma_chave_nao_cria_pedido_duplicado(aws):
    evento = evento_api(PEDIDO, {"Idempotency-Key": "abc"})
    primeira = criar.handler(evento, None)
    segunda = criar.handler(evento, None)

    assert primeira["statusCode"] == 201
    assert segunda["statusCode"] == 200
    assert json.loads(primeira["body"])["pedido_id"] == json.loads(segunda["body"])["pedido_id"]
    assert aws["tabela"].scan()["Count"] == 1


def test_mesma_chave_com_outro_conteudo_retorna_409(aws):
    criar.handler(evento_api(PEDIDO, {"Idempotency-Key": "abc"}), None)
    outro = {**PEDIDO, "valor_centavos": 1}
    resp = criar.handler(evento_api(outro, {"Idempotency-Key": "abc"}), None)

    assert resp["statusCode"] == 409


def test_mesma_chave_de_usuarios_diferentes_cria_pedidos_diferentes(aws):
    a = criar.handler(evento_api(PEDIDO, {"Idempotency-Key": "abc"}, usuario="ana"), None)
    b = criar.handler(evento_api(PEDIDO, {"Idempotency-Key": "abc"}, usuario="bia"), None)

    assert json.loads(a["body"])["pedido_id"] != json.loads(b["body"])["pedido_id"]
    assert aws["tabela"].scan()["Count"] == 2


def test_sem_idempotency_key_retorna_400(aws):
    resp = criar.handler(evento_api(PEDIDO), None)
    assert resp["statusCode"] == 400


def test_valor_invalido_retorna_400(aws):
    for valor in (0, -10, 10.5, "100", True, None):
        corpo = {**PEDIDO, "valor_centavos": valor}
        resp = criar.handler(evento_api(corpo, {"Idempotency-Key": "abc"}), None)
        assert resp["statusCode"] == 400, valor


def test_json_invalido_retorna_400(aws):
    resp = criar.handler(evento_api("{quebrado", {"Idempotency-Key": "abc"}), None)
    assert resp["statusCode"] == 400


def test_sem_usuario_retorna_401(aws):
    evento = evento_api(PEDIDO, {"Idempotency-Key": "abc"})
    evento["requestContext"] = {}
    assert criar.handler(evento, None)["statusCode"] == 401
