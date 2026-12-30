# API do Estanque

Use `http://localhost:8000/api/v1` na instalação local e `https://SEU-PROJETO.vercel.app/api/v1` no [site publicado](vercel.md). O [esquema OpenAPI](http://localhost:8000/api/openapi.json) contém os campos, os limites e exemplos de valores.

## Autenticação

Peça uma chave ao administrador da sua empresa. Em todos os pedidos, envie o cabeçalho `Authorization: Bearer est_SUA_CHAVE`. Substitua a chave fictícia dos exemplos pela sua. Guarde a chave em um gerenciador de segredos e use HTTPS fora do ambiente local.

A chave dá acesso às análises da empresa, inclusive às criadas na página de importação. Uma sessão do navegador não substitui a chave.

## Criar com curl

Envie um objeto JSON com duas listas, `historico` e `atuais`, cada uma com pelo menos 1 cliente. O [dicionário de dados](dados.md) descreve a foto de cada cliente e os campos obrigatórios.

| Limite | Instalação local | Na Vercel |
| --- | --- | --- |
| Clientes em cada lista | 50.000 | 10.000 |
| Tamanho de cada pedido | 20 MB | 4 MB |
| Caracteres em `cliente_id` | 64 | 64 |

Os dois primeiros limites valem ao mesmo tempo. Na Vercel, o de tamanho costuma chegar antes: um cliente ocupa de 270 a 340 bytes de JSON compacto, conforme o tamanho do código, então cabem de 12 a 15 mil clientes somando as duas listas.

Use texto de até 64 caracteres para `cliente_id`, números JSON para as medidas e `null` quando faltar a nota de `nps`. A API recusa campos extras, números entre aspas, `NaN` e infinitos. Se informar `data_foto`, preencha a data de todos os clientes do histórico.

O exemplo abaixo pode ser executado em Bash. Ele cria uma análise pequena para testar a integração.

```bash
curl -i http://localhost:8000/api/v1/analises \
  -H 'Authorization: Bearer est_SUA_CHAVE' \
  -H 'Content-Type: application/json' \
  --data-binary '{
    "historico": [{
      "cliente_id": "H0001", "meses_de_casa": 12, "mrr": 399.90,
      "usuarios_contratados": 10, "usuarios_ativos_30d": 7,
      "logins_30d": 80, "logins_30d_anteriores": 95,
      "funcionalidades_usadas": 4, "onboarding_concluido": 1,
      "chamados_90d": 3, "chamados_abertos": 1,
      "faturas_atrasadas_90d": 0, "nps": 8,
      "cancelou": 1, "data_foto": "31/01/2025", "tipo_cancelamento": "voluntario"
    }],
    "atuais": [{
      "cliente_id": "C0001", "meses_de_casa": 6, "mrr": 250,
      "usuarios_contratados": 5, "usuarios_ativos_30d": 4,
      "logins_30d": 60, "logins_30d_anteriores": 72,
      "funcionalidades_usadas": 3, "onboarding_concluido": 1,
      "chamados_90d": 1, "chamados_abertos": 0,
      "faturas_atrasadas_90d": 0, "nps": null
    }]
  }'
```

A resposta é **201**. Guarde o `id` devolvido para consultar o relatório. Com menos de 30 cancelamentos ou de 30 clientes que ficaram, a criação ainda tem sucesso e o relatório contém apenas o diagnóstico.

```json
{
  "id": 1,
  "relatorio": {
    "historico": {
      "clientes": 1, "cancelamentos": 1, "taxa": 1.0, "mrr_perdido": 399.9,
      "proporcao_involuntaria": 0.0,
      "por_tempo_de_casa": [
        {"faixa": "7 a 12", "clientes": 1, "cancelaram": 1.0, "taxa": 1.0, "mrr_perdido": 399.9}
      ]
    },
    "atuais": {"clientes": 1, "mrr": 250.0},
    "previsao": null,
    "aviso": "São necessários pelo menos 30 clientes que cancelaram e 30 que ficaram. O arquivo tem 1 e 0. Por isso o relatório traz só o diagnóstico, sem previsão."
  }
}
```

Quando há previsão, `relatorio.previsao` contém `mrr_em_risco`, `furos`, `clientes` e `qualidade`. Cada cliente tem código, risco de cancelamento em 60 dias, receita mensal, receita em risco, principal motivo estimado e ação sugerida. Taxas e riscos vão de 0 a 1. Valores monetários estão em reais. Leia `aviso` antes de usar a previsão.

Cada cliente pode trazer `fatos`: até três dados dele que ajudam a explicar o risco, o do furo principal primeiro. Cada item é uma lista com o tipo seguido dos números, por exemplo `[["acessos", 95, 38], ["faturas", 3], ["licencas", 4, 20]]`. São dados, não a causa confirmada. A lista pode vir vazia. Análises antigas não têm o campo, e na Vercel os clientes de menor receita em risco podem ficar sem ele quando o relatório é grande demais para uma resposta.

| Tipo | Números | Significado |
| --- | --- | --- |
| `acessos` | antes, agora | Os acessos caíram entre os 30 dias anteriores e os últimos 30 |
| `licencas` | em uso, contratadas | Há licenças sem uso |
| `sem_acesso` | nenhum | Sem acesso nos últimos 60 dias |
| `por_licenca` | acessos, contratadas | Acessos nos últimos 30 dias para o número de licenças |
| `funcionalidades` | quantas | Funcionalidades usadas |
| `implantacao` | nenhum | Implantação não concluída |
| `chamados_abertos` | quantos | Chamados em aberto |
| `chamados_90d` | quantos | Chamados nos últimos 90 dias |
| `faturas` | quantas | Faturas atrasadas nos últimos 90 dias |
| `nota` | nota | Nota de satisfação baixa ou mediana (abaixo de 9) |
| `sem_nota` | nenhum | O cliente não tem nota de satisfação |

## Listar, consultar e apagar com curl

Troque o número 1 pelo identificador recebido. O último comando apaga a análise da empresa, inclusive no painel.

```bash
curl -i -H 'Authorization: Bearer est_SUA_CHAVE' http://localhost:8000/api/v1/analises
curl -i -H 'Authorization: Bearer est_SUA_CHAVE' http://localhost:8000/api/v1/analises/1
curl -i -X DELETE -H 'Authorization: Bearer est_SUA_CHAVE' http://localhost:8000/api/v1/analises/1
```

| Método e rota | Resposta |
| --- | --- |
| `GET /analises` | **200** com até 50 análises, da mais recente à mais antiga. Exemplo `[{"id":1,"origem":"api","criada_em":"2026-05-12 14:30:00"}]`. A origem pode ser `api` ou `arquivo`. Data e hora em UTC. |
| `GET /analises/{id}` | **200** com `id`, `origem`, `criada_em` e o objeto `relatorio` da análise. |
| `DELETE /analises/{id}` | **204** sem corpo. Um novo pedido com o mesmo identificador recebe 404 enquanto ele não existir. |

## Criar e consultar com Python

Este exemplo usa a biblioteca padrão do Python e omite as duas colunas opcionais do histórico.

```python
import json
from urllib.request import Request, urlopen

url = "http://localhost:8000/api/v1/analises"
headers = {"Authorization": "Bearer est_SUA_CHAVE", "Content-Type": "application/json"}
cliente = {
    "meses_de_casa": 12, "mrr": 399.90,
    "usuarios_contratados": 10, "usuarios_ativos_30d": 7,
    "logins_30d": 80, "logins_30d_anteriores": 95,
    "funcionalidades_usadas": 4, "onboarding_concluido": 1,
    "chamados_90d": 3, "chamados_abertos": 1,
    "faturas_atrasadas_90d": 0, "nps": None,
}
dados = {
    "historico": [dict(cliente, cliente_id="H0001", cancelou=0)],
    "atuais": [dict(cliente, cliente_id="C0001")],
}
corpo = json.dumps(dados, allow_nan=False).encode("utf-8")
with urlopen(Request(url, data=corpo, headers=headers), timeout=60) as resposta:
    analise = json.load(resposta)

with urlopen(Request(f"{url}/{analise['id']}", headers=headers), timeout=60) as resposta:
    print(json.load(resposta)["relatorio"])
```

## Erros

O campo `detail` contém a mensagem. Por exemplo, uma análise inexistente devolve `{"detail":"Análise não encontrada."}`.

Quando os dados são recusados (422), a resposta traz também `total_problemas` e a lista `problemas`, com até 200 itens. O `detail` continua como antes e resume o primeiro.

```json
{
  "detail": "Coluna 'mrr' tem valores negativos.",
  "problemas": [
    {"arquivo": "atuais", "linha": 1, "coluna": "mrr", "valor": "-5",
     "erro": "Número negativo", "correcao": "Use zero ou um número positivo."}
  ],
  "total_problemas": 1
}
```

| Campo | Conteúdo |
| --- | --- |
| `arquivo` | `historico`, `atuais` ou `null` quando o problema é do pedido inteiro |
| `linha` | Posição do cliente na lista, começando em 1, ou `null` |
| `coluna` | Nome do campo, ou `null` |
| `valor` | Só é repetido quando é um número fora da regra (negativo, grande demais, nota ou 0/1 inválido). Nos outros casos é `null`, para não devolver dados pessoais |
| `erro`, `correcao` | O que está errado e como corrigir |

Os erros de formato do JSON (tipo, campo faltando ou a mais) são conferidos primeiro. As regras dos valores, as mesmas da importação de arquivos, só são avaliadas quando o formato passa.

| Código | Como agir |
| --- | --- |
| 401 | Confira o cabeçalho Bearer, a validade da chave e se a empresa está ativa. |
| 404 | Confira o identificador. Uma análise de outra empresa também retorna 404. |
| 411 | Informe `Content-Length` no envio. Os exemplos calculam o tamanho automaticamente. |
| 413 | Reduza o corpo para até 20 MB (4 MB na Vercel). Muito acima disso, a própria Vercel recusa o envio antes de ele chegar ao Estanque, com outra mensagem. |
| 422 | Corrija o que a mensagem e a lista `problemas` indicam. Em `atuais.0.nps`, o índice 0 indica o primeiro cliente atual. Um código longo demais devolve `atuais.0.cliente_id — use até 64 caracteres.` |
