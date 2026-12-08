# Pedidos Serverless

API de pedidos 100% serverless na AWS, feita como projeto de estudo para a certificação **AWS Certified Developer – Associate (DVA-C02)**.

O foco é um problema real: **cobrar cada pedido uma única vez**, mesmo com retries, cliques duplos e mensagens duplicadas, que são comuns em sistemas distribuídos.

## Arquitetura

```mermaid
flowchart LR
    U[Cliente] -->|JWT do Cognito| AG[API Gateway]
    AG -->|POST /pedidos| C[Lambda criar]
    AG -->|GET /pedidos/id| Q[Lambda consultar]
    C -->|PutItem condicional| D[(DynamoDB)]
    Q --> D
    C --> F[SQS cobrança]
    F --> P[Lambda cobrança]
    F -.->|3 falhas| DLQ[SQS DLQ]
    P -->|UpdateItem condicional| D
    P --> S[Secrets Manager]
    P --> G[Gateway de pagamento fictício]
    P --> T[SNS confirmação]
    DLQ -.-> A[Alarme CloudWatch] -.-> TA[SNS alertas]
```

**Fluxo**

1. `POST /pedidos` com o header `Idempotency-Key`. O `pedido_id` é derivado do usuário + chave, e a gravação é condicional (`attribute_not_exists`). A mesma requisição repetida devolve o mesmo pedido.
2. O pedido vai para a fila de cobrança.
3. A Lambda de cobrança lê o pedido, cobra no gateway passando o `pedido_id` como chave de idempotência e muda o status `PENDENTE → COBRADO` com escrita condicional. Só quem faz a transição publica a confirmação no SNS.
4. Falhas são reportadas por mensagem (`ReportBatchItemFailures`). Depois de 3 tentativas, a mensagem vai para a DLQ e dispara um alarme.

## O que o projeto cobre da prova

| Domínio da prova | Onde aparece no projeto |
|---|---|
| **1. Desenvolvimento com serviços AWS** | |
| Lambda: handler, clientes fora do handler, variáveis de ambiente | [`src/pedidos/comum.py`](src/pedidos/comum.py) |
| DynamoDB: chave de partição, `ConditionExpression`, `ConsistentRead`, palavra reservada (`#status`) | [`criar.py`](src/pedidos/criar.py), [`cobranca.py`](src/pedidos/cobranca.py) |
| SQS: visibility timeout ≥ 6× timeout da Lambda, DLQ, `maxReceiveCount`, entrega *at-least-once* | [`template.yaml`](template.yaml) |
| Lambda + SQS: event source mapping, `BatchSize`, falhas parciais em lote | [`cobranca.py`](src/pedidos/cobranca.py) |
| SNS: tópicos, assinatura por e-mail, publish | [`template.yaml`](template.yaml) |
| API Gateway: REST API, stages, throttling | [`template.yaml`](template.yaml) |
| **2. Segurança** | |
| Cognito User Pool + authorizer no API Gateway, claims do JWT | [`template.yaml`](template.yaml), `usuario_logado()` |
| IAM com menor privilégio (só as ações usadas, por função) | `Policies` no [`template.yaml`](template.yaml) |
| Secrets Manager com cache e TTL | `chave_gateway()` em [`comum.py`](src/pedidos/comum.py) |
| Criptografia em repouso (DynamoDB SSE, SQS SSE) | [`template.yaml`](template.yaml) |
| **3. Deploy** | |
| SAM: `Transform`, `Globals`, policy templates, `sam build`/`deploy` | [`template.yaml`](template.yaml), [`samconfig.toml`](samconfig.toml) |
| CI/CD com GitHub Actions + OIDC (sem access key fixa) | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| **4. Troubleshooting e otimização** | |
| Logs estruturados em JSON no CloudWatch | `LoggingConfig` no template |
| X-Ray (`Tracing: Active`) na API e nas Lambdas | [`template.yaml`](template.yaml) |
| Alarme do CloudWatch na DLQ | `AlarmeDLQ` |
| arm64 (Graviton) e ajuste de memória | `Globals` |

## Rodando os testes localmente

Os testes usam o [moto](https://github.com/getmoto/moto) para simular a AWS. Não precisa de conta nem gera custo.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -v
```

## Deploy na sua conta

**Antes de tudo:** crie um alerta de orçamento em *Billing → Budgets* (por exemplo, US$ 5).

Pré-requisitos: [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) configurado e [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).

```bash
sam validate --lint
sam build
sam deploy --parameter-overrides EmailNotificacoes=seu@email.com
```

Confirme a assinatura no e-mail que o SNS enviar.

### Testando a API

```bash
# Saídas do stack
API=$(aws cloudformation describe-stacks --stack-name pedidos-serverless --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
POOL=$(aws cloudformation describe-stacks --stack-name pedidos-serverless --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
CLIENT=$(aws cloudformation describe-stacks --stack-name pedidos-serverless --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue" --output text)

# Cria e confirma um usuário
aws cognito-idp sign-up --client-id $CLIENT --username voce@exemplo.com --password 'SenhaForte#123'
aws cognito-idp admin-confirm-sign-up --user-pool-id $POOL --username voce@exemplo.com

# Faz login e pega o ID token
TOKEN=$(aws cognito-idp initiate-auth --client-id $CLIENT --auth-flow USER_PASSWORD_AUTH \
  --auth-parameters USERNAME=voce@exemplo.com,PASSWORD='SenhaForte#123' \
  --query AuthenticationResult.IdToken --output text)

# Cria um pedido. Rode duas vezes: o segundo devolve o mesmo pedido (200 em vez de 201)
curl -s -X POST "$API/pedidos" \
  -H "Authorization: $TOKEN" -H "Idempotency-Key: pedido-001" -H "Content-Type: application/json" \
  -d '{"descricao": "Teclado mecânico", "valor_centavos": 25990}'

# Consulta (troque pelo pedido_id retornado). Em alguns segundos o status vira COBRADO
curl -s "$API/pedidos/<pedido_id>" -H "Authorization: $TOKEN"

# Força uma falha: valor acima de R$ 10.000 é recusado pelo gateway fictício e cai na DLQ
curl -s -X POST "$API/pedidos" \
  -H "Authorization: $TOKEN" -H "Idempotency-Key: pedido-caro" -H "Content-Type: application/json" \
  -d '{"descricao": "Carro", "valor_centavos": 5000000}'
```

Depois, abra o **X-Ray → Trace Map** para ver a requisição passando pelos serviços, e o **CloudWatch Logs** para ver os logs em JSON.

### Apagando tudo

```bash
sam delete
```

### Custos

Com uso de estudo, quase tudo fica no free tier (Lambda, API Gateway, DynamoDB on-demand, SQS, SNS, Cognito). A exceção é o **Secrets Manager, que custa cerca de US$ 0,40 por segredo por mês**. Se quiser custo zero, veja o desafio 1.

### Deploy pelo GitHub Actions

O job de deploy só roda se o repositório tiver a variável `AWS_ROLE_ARN`, que é uma role IAM com trust para o OIDC do GitHub. Veja [a documentação](https://docs.github.com/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-amazon-web-services). Sem ela, o pipeline só roda os testes.

## Desafios para estudar

Cada um puxa um tópico que cai na prova:

1. **Parameter Store:** troque o Secrets Manager por um parâmetro `SecureString` do SSM. Compare custo, rotação e limites.
2. **DynamoDB Streams:** hoje, se o `publish` no SNS falhar depois do `UpdateItem`, a confirmação se perde. Mova o envio da confirmação para uma Lambda disparada pelo stream quando o status virar `COBRADO`.
3. **GSI:** crie um índice por `cliente_id` e um endpoint `GET /pedidos` que lista os pedidos do usuário, com paginação (`LastEvaluatedKey`).
4. **Deploy canário:** use `AutoPublishAlias` + `DeploymentPreference: Canary10Percent5Minutes` com um alarme de rollback (CodeDeploy).
5. **X-Ray SDK:** adicione o `aws-xray-sdk` e crie um subsegmento para a chamada do gateway, com annotation do `pedido_id`.
6. **Step Functions:** reescreva a cobrança como uma state machine (cobrar → atualizar → notificar), com `Retry` e `Catch`.
7. **TTL:** adicione expiração automática para pedidos `PENDENTE` antigos.
8. **Lambda Layer:** mova o `comum.py` para uma layer compartilhada.
9. **Usage plans:** crie API keys e um usage plan com cota diária.
10. **SQS FIFO:** pense se uma fila FIFO com `MessageDeduplicationId` resolveria a duplicação sozinha, e por que a idempotência no consumidor continua necessária.
