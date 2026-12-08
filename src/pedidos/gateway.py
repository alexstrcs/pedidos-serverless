"""Gateway de pagamento FICTÍCIO.

Simula o comportamento de gateways reais (Stripe, Adyen, Pagar.me...):
aceitam uma chave de idempotência e, se a mesma chave chegar de novo,
devolvem a cobrança original em vez de cobrar outra vez.

Para simular uma falha (e ver a mensagem cair na DLQ), crie um pedido com
valor_centavos acima de LIMITE_CENTAVOS.
"""

import uuid

LIMITE_CENTAVOS = 1_000_000  # R$ 10.000,00

# Em um gateway real isso fica no servidor deles, não na memória da Lambda.
_cobrancas = {}


class PagamentoRecusado(Exception):
    pass


def cobrar(api_key, idempotency_key, valor_centavos):
    if not api_key:
        raise ValueError("api_key ausente")
    if idempotency_key in _cobrancas:
        return _cobrancas[idempotency_key]
    if valor_centavos > LIMITE_CENTAVOS:
        raise PagamentoRecusado(f"Valor acima do limite: {valor_centavos}")
    cobranca_id = f"cob_{uuid.uuid4().hex[:12]}"
    _cobrancas[idempotency_key] = cobranca_id
    return cobranca_id
