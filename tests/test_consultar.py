import json

from conftest import evento_api

from pedidos import consultar, criar


def _criar_pedido(usuario="usuario-1"):
    resp = criar.handler(
        evento_api({"descricao": "Mouse", "valor_centavos": 9990}, {"Idempotency-Key": "k1"}, usuario=usuario),
        None,
    )
    return json.loads(resp["body"])["pedido_id"]


def test_consulta_pedido_do_proprio_usuario(aws):
    pedido_id = _criar_pedido()
    resp = consultar.handler(evento_api(path={"pedido_id": pedido_id}), None)

    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["descricao"] == "Mouse"


def test_pedido_de_outro_usuario_retorna_404(aws):
    pedido_id = _criar_pedido(usuario="ana")
    resp = consultar.handler(evento_api(path={"pedido_id": pedido_id}, usuario="bia"), None)

    assert resp["statusCode"] == 404


def test_pedido_inexistente_retorna_404(aws):
    resp = consultar.handler(evento_api(path={"pedido_id": "nao-existe"}), None)
    assert resp["statusCode"] == 404
