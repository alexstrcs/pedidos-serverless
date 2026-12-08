"""GET /pedidos/{pedido_id} — consulta um pedido do usuário logado."""

from pedidos.comum import resposta, tabela, usuario_logado


def handler(event, context):
    cliente_id = usuario_logado(event)
    if not cliente_id:
        return resposta(401, {"erro": "Não autenticado"})

    pedido_id = (event.get("pathParameters") or {}).get("pedido_id")
    if not pedido_id:
        return resposta(400, {"erro": "pedido_id é obrigatório"})

    pedido = tabela().get_item(Key={"pedido_id": pedido_id}).get("Item")

    # Pedido de outro usuário responde 404, não 403, para não revelar
    # que aquele ID existe.
    if not pedido or pedido["cliente_id"] != cliente_id:
        return resposta(404, {"erro": "Pedido não encontrado"})

    return resposta(200, pedido)
