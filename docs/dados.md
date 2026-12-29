# Como preparar os dados para o Estanque

Envie dois arquivos, um com o **histórico** e outro com os **clientes atuais**. Cada linha representa uma conta de cliente. Se a conta contratou dez licenças, ela ocupa uma linha. Use o mesmo critério de contagem nos dois arquivos.

## Quando tirar a foto

A foto é a situação do cliente **antes dos 60 dias que serão observados**. Escolha uma data em que ele estava ativo. Reconstrua o plano, a receita, os acessos, os chamados e as demais informações disponíveis até o fim daquele dia.

Por exemplo, para uma foto de **31/01/2025**, conte os acessos dos últimos 30 dias entre 02/01 e 31/01. Observe os cancelamentos entre **01/02 e 01/04/2025**, inclusive. Se o cliente saiu em 15/02, marque `cancelou` com 1 e mantenha a receita de janeiro. Zerar a receita ou incluir chamados de fevereiro revelaria a saída ao modelo.

- **Histórico** — inclua tanto quem ficou quanto quem cancelou. Só use fotos com 60 dias completos de observação. Apenas `cancelou` e `tipo_cancelamento` descrevem o que aconteceu depois da foto.
- **Clientes atuais** — tire a foto de hoje das contas ativas. Deixe de fora as três colunas exclusivas do histórico.

Para obter previsões, o histórico precisa de **pelo menos 30 clientes que cancelaram e 30 que ficaram**. Se um dos grupos for menor, o Estanque entrega apenas o diagnóstico. Os 20 exemplos dos modelos servem para conferir o preenchimento.

## Verificar antes de analisar

Em **Importar dados**, escolha os arquivos e use **Verificar arquivos**. Pode ser um de cada vez ou os dois; a análise precisa dos dois. A tela mostra de uma vez:

- **Impede a análise:** o que precisa ser corrigido, com o arquivo, a linha como o Excel numera, a coluna, o valor encontrado e como corrigir.
- **Atenção:** o que não bloqueia, mas vale conferir.
- **O que há nos arquivos:** quantos clientes, quantos cancelaram, quantos faltam para os 30 + 30 e o que dá para entregar com o que há.

Erros iguais aparecem juntos, com o total e até 5 exemplos. O botão **Baixar planilha com os problemas marcados** devolve um `.xlsx` com as linhas do seu arquivo nas mesmas posições, as células com problema destacadas (vermelho impede, amarelo pede atenção) e comentadas, e uma aba **Resumo** com até 5.000 ocorrências. Você pode corrigir nela e enviar de volta. Ela leva só os valores da aba lida: fórmulas, formatação e outras abas do original não vão junto.

Os arquivos ficam no seu navegador enquanto você verifica e ajusta. O servidor os lê na memória e não os grava. Se trocar um arquivo, o resultado anterior some.

### Colunas com outros nomes

Só o nome igual ao do modelo é usado sozinho (maiúsculas e espaços nas pontas não contam). Para nomes parecidos, como `Mensalidade` ou `Usuários Ativos 30d`, o Estanque **sugere** a correspondência. Ela só vale depois que você confere a lista e escolhe **Usar estas colunas e verificar de novo**. Você pode trocar qualquer sugestão ou marcar que não tem a coluna.

### Alertas que não bloqueiam

| Alerta | Por que aparece |
| --- | --- |
| Mais usuários ativos que contratados | Os dois números podem contar coisas diferentes |
| Mais chamados abertos que criados em 90 dias | Pode ser chamado antigo, ou colunas trocadas |
| Receita mensal zero | Não soma receita em risco; em quem cancelou, zerar revela o resultado ao modelo |
| Valor mais de 50 vezes o do meio | Só em receita, licenças e logins, com 20 linhas ou mais |
| `nps` em branco em 90% ou mais | A satisfação quase não ajuda a explicar o risco |
| Coluna com o mesmo valor em todas as linhas (20 ou mais) | Não diferencia clientes |
| Tipo de cancelamento em quem ficou | `cancelou` ou o tipo está errado |
| Códigos em formatos diferentes nos dois arquivos | Inclui zeros iniciais que o Excel apagou |
| Cancelado no histórico e presente nos atuais | O cliente voltou ou a lista está desatualizada |
| Coluna sem uso ou com cara de dado pessoal | Nome, e-mail, CPF, CNPJ ou telefone, pelo cabeçalho ou pelo conteúdo; endereço, pelo cabeçalho |

## Formatos e limites

Baixe os modelos de [histórico](http://localhost:8000/modelos/historico.xlsx) e [clientes atuais](http://localhost:8000/modelos/atuais.xlsx) na instalação local ou use os links da página **Importar dados**. Substitua todas as linhas de exemplo.

- Excel `.xlsx`, sempre a primeira aba, até 100 colunas e 200 MB descompactados. Deixe o cabeçalho na primeira linha; um título acima dele é aceito, com aviso, se o cabeçalho estiver até a linha 20. Cole os valores das fórmulas para garantir que o resultado esteja disponível.
- CSV com cabeçalho, de preferência em UTF-8. Separe as colunas com ponto e vírgula se usar vírgula decimal, como em `399,90`. Também é aceita a forma `399.90`.
- Até 50.000 clientes por arquivo e 20 MB por envio no computador local. Na versão publicada na Vercel, 10.000 clientes e 4 MB. O envio soma os dois arquivos e os demais campos do formulário.
- `cliente_id` com até 64 caracteres.
- Use números não negativos. Em campos de contagem, informe zero quando não houve ocorrências.
- O modelo pede só o número, sem símbolos. Três formas são aceitas **com aviso**, e a análise só segue depois que você confirmar: `R$ 1.200,00` em `mrr`; `sim` e `não` onde o modelo usa 1 e 0; e um ponto seguido de três dígitos, como `1.200`, que é lido como 1,2. Porcentagem não é aceita.

## Dicionário das duas tabelas

Todas as colunas abaixo são obrigatórias. Colunas a mais são ignoradas, com aviso. Só o valor de `nps` pode ficar em branco. Os períodos de 30 e 90 dias terminam na data da foto.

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

## Arquivo de resultados

Na tela **Resultados**, o arquivo de quem cancelou segue o mesmo padrão: todos os problemas de uma vez, com linha, coluna e correção. Ali não há escolha de colunas: se o nome for diferente, a mensagem diz como renomear.

## O que deixar de fora

Use um código em vez de nome, e-mail, CPF, CNPJ ou telefone. Mantenha a tabela que liga o código ao cliente somente na sua empresa. Não envie endereços, dados bancários, cartões, senhas, textos de chamados, comentários de pesquisas ou outras colunas e abas com dados pessoais.

O Estanque não guarda as planilhas. O resultado salvo pode incluir códigos dos clientes atuais, receita, risco e ação sugerida. Para excluir o resultado, abra **Importar dados**, localize a análise e selecione **Apagar**.
