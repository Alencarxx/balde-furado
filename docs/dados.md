# Como preparar os dados para o Estanque

Envie dois arquivos, um com o **histórico** e outro com os **clientes atuais**. Cada linha representa uma conta de cliente. Se a conta contratou dez licenças, ela ocupa uma linha. Use o mesmo critério de contagem nos dois arquivos.

## Quando tirar a foto

A foto é a situação do cliente **antes dos 60 dias que serão observados**. Escolha uma data em que ele estava ativo. Reconstrua o plano, a receita, os acessos, os chamados e as demais informações disponíveis até o fim daquele dia.

Por exemplo, para uma foto de **31/01/2025**, conte os acessos dos últimos 30 dias entre 02/01 e 31/01. Observe os cancelamentos entre **01/02 e 01/04/2025**, inclusive. Se o cliente saiu em 15/02, marque `cancelou` com 1 e mantenha a receita de janeiro. Zerar a receita ou incluir chamados de fevereiro revelaria a saída ao modelo.

- **Histórico** — inclua tanto quem ficou quanto quem cancelou. Só use fotos com 60 dias completos de observação. Apenas `cancelou` e `tipo_cancelamento` descrevem o que aconteceu depois da foto.
- **Clientes atuais** — tire a foto de hoje das contas ativas. Deixe de fora as três colunas exclusivas do histórico.

Para obter previsões, o histórico precisa de **pelo menos 30 clientes que cancelaram e 30 que ficaram**. Se um dos grupos for menor, o Estanque entrega apenas o diagnóstico. Os 20 exemplos dos modelos servem para conferir o preenchimento.

## Formatos e limites

Baixe os modelos de [histórico](http://localhost:8000/modelos/historico.xlsx) e [clientes atuais](http://localhost:8000/modelos/atuais.xlsx) na instalação local ou use os links da página **Importar dados**. Substitua todas as linhas de exemplo.

- Excel `.xlsx` com o cabeçalho na primeira linha da primeira aba, até 100 colunas e 200 MB descompactados. Cole os valores das fórmulas para garantir que o resultado esteja disponível.
- CSV com cabeçalho, de preferência em UTF-8. Separe as colunas com ponto e vírgula se usar vírgula decimal, como em `399,90`. Também é aceita a forma `399.90`.
- Até 50.000 clientes por arquivo e 20 MB por envio no computador local. Na versão publicada na Vercel, 10.000 clientes e 4 MB. O envio soma os dois arquivos e os demais campos do formulário.
- `cliente_id` com até 64 caracteres.
- Use números não negativos, sem símbolos de moeda ou de porcentagem. Em campos de contagem, informe zero quando não houve ocorrências.

## Dicionário das duas tabelas

Todas as colunas abaixo são obrigatórias. Só o valor de `nps` pode ficar em branco. Os períodos de 30 e 90 dias terminam na data da foto.

| Coluna | Como preencher | Exemplo |
| --- | --- | --- |
| `cliente_id` | Código único, sem repetir na mesma tabela. Formate como texto para preservar os zeros iniciais. | C0001 |
| `meses_de_casa` | Meses de contrato desde a entrada do cliente | 12 |
| `mrr` | Receita recorrente mensal da conta em reais | 399,90 |
| `usuarios_contratados` | Total de licenças contratadas | 10 |
| `usuarios_ativos_30d` | Usuários distintos que usaram o produto nos últimos 30 dias | 7 |
| `logins_30d` | Total de acessos nos últimos 30 dias, incluindo os repetidos | 80 |
| `logins_30d_anteriores` | Total de acessos nos 30 dias imediatamente anteriores a esse período | 95 |
| `funcionalidades_usadas` | Quantidade de funcionalidades distintas usadas até a foto | 4 |
| `onboarding_concluido` | Implantação concluída até a foto (1 para sim, 0 para não) | 1 |
| `chamados_90d` | Chamados criados nos últimos 90 dias | 3 |
| `chamados_abertos` | Total de chamados ainda em aberto na data da foto | 1 |
| `faturas_atrasadas_90d` | Faturas que tiveram atraso nos últimos 90 dias | 0 |
| `nps` | Última nota individual de recomendação de 0 a 10. Sem resposta, deixe em branco. | 8 |

## Colunas exclusivas do histórico

| Coluna | Obrigatória? | Como preencher | Exemplo |
| --- | --- | --- | --- |
| `cancelou` | Sim | 1 se cancelou nos 60 dias seguintes à foto, 0 se ficou | 1 |
| `data_foto` | Não | Data da foto em dia/mês/ano ou ano-mês-dia. Preencha todas as linhas ou remova a coluna inteira. | 31/01/2025 |
| `tipo_cancelamento` | Não | `voluntario` para uma decisão do cliente ou `involuntario` para uma falha de pagamento. Deixe em branco se ficou ou se o motivo for desconhecido. | voluntario |

## O que deixar de fora

Use um código em vez de nome, e-mail, CPF, CNPJ ou telefone. Mantenha a tabela que liga o código ao cliente somente na sua empresa. Não envie endereços, dados bancários, cartões, senhas, textos de chamados, comentários de pesquisas ou outras colunas e abas com dados pessoais.

O Estanque não guarda as planilhas. O resultado salvo pode incluir códigos dos clientes atuais, receita, risco e ação sugerida. Para excluir o resultado, abra **Importar dados**, localize a análise e selecione **Apagar**.
