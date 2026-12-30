# Roteiro do piloto

A proposta: **60 dias de uso, sem custo, em troca de retorno sincero**. A página de convite é <https://estanque-ten.vercel.app/piloto> (vale depois que esta versão for publicada). O produto está em fase inicial e ainda não tem clientes: diga isso, sem prometer resultado.

## Quem procurar

SaaS B2B brasileiro com cobrança recorrente, registro de uso do produto e pelo menos 12 meses de histórico. Para haver previsão, o histórico precisa de ao menos **30 clientes que cancelaram e 30 que ficaram**, um por linha; em geral isso pede algumas centenas de contas ou alguns anos de histórico.

A pessoa certa cuida dos clientes: líder de Customer Success, de atendimento ou de receita; em empresa pequena, quem fundou.

## Convite

Troque o que está entre colchetes. Escreva um a um, sem disparo em massa.

### LinkedIn, no pedido de conexão

> Oi, [nome]! Estou testando uma ferramenta que mostra quem pode cancelar numa empresa de assinatura. Procuro a primeira empresa para um piloto grátis de 60 dias. Posso te mandar os detalhes?

### LinkedIn ou WhatsApp

> Oi, [nome]! Você cuida dos clientes na [empresa], certo? Estou criando o Estanque: com os dados de uso, suporte e pagamento, ele monta a lista de quem atender antes que peça o cancelamento. É um produto em fase inicial, ainda sem clientes, e procuro a primeira empresa para usar por 60 dias, sem custo, em troca de retorno sincero. Dá para ver como é: https://estanque-ten.vercel.app/piloto
> Se não fizer sentido, sem problema.

### E-mail

> **Assunto:** Piloto gratuito de 60 dias: quem pode cancelar na [empresa]?
>
> Olá, [nome],
>
> Muitas empresas de assinatura só percebem que vão perder um cliente quando o pedido de cancelamento chega. Estou desenvolvendo o Estanque para mostrar antes quem vale a pena atender, com o motivo e uma sugestão do que fazer.
>
> O produto está em fase inicial e ainda não tem clientes. Procuro a primeira empresa para usá-lo por 60 dias, sem custo, em troca de um retorno sincero. Vocês precisariam exportar o histórico (com os cancelamentos) e a lista de clientes atuais, com um código no lugar do nome. Dados reais, só depois de um acordo de tratamento de dados.
>
> Os detalhes e uma demonstração com dados fictícios estão aqui: https://estanque-ten.vercel.app/piloto
>
> Podemos conversar 20 minutos?
>
> [sua assinatura]

## Onde procurar

Em ordem do que costuma dar resposta mais rápido:

1. **Quem você já conhece:** colegas e ex-colegas que trabalham em empresas de software, ou que conheçam alguém. Peça a apresentação, não só o contato.
2. **Software de nicho com muitas contas pequenas**, como gestão de clínicas, escolas, academias, oficinas, condomínios e escritórios de contabilidade. É onde há mais chance de juntar os 30 cancelamentos.
3. **LinkedIn:** busque por cargos como “Customer Success”, “CS” e “Head de Receita” em empresas de software do Brasil, e comente publicações sobre churn antes de convidar.
4. **Comunidades de Customer Success e de SaaS** (grupos, fóruns e encontros). Leia as regras antes de divulgar.
5. **Associações e polos de tecnologia**, como ACATE, Porto Digital e os programas de startups do Sebrae da sua região.

Antes de avançar, pergunte: *“Vocês conseguem reconstituir como estavam o uso, o suporte e a cobrança de um cliente 60 dias antes de ele sair?”*. Sem isso, só dá para começar a guardar as fotos agora.

## Página e interessados

- Quem preenche o formulário aparece em **Interessados no piloto**, na área do administrador, com situação (novo, em conversa, encerrado) e exclusão. O início mostra quantos são novos.
- O aviso por e-mail aos administradores só sai com as variáveis `SMTP_*` e `ESTANQUE_URL` (veja [email-e-dominio.md](email-e-dominio.md)). Ele leva só o link, sem os dados do contato. Sem e-mail configurado, olhe a lista de tempos em tempos.
- Não há e-mail automático para quem preencheu: responda você.
- **Pedido de exclusão** chega pelo mesmo formulário, na mensagem. Confira se o e-mail é o mesmo e exclua os dois registros. Cópias de segurança do banco ainda guardam o que foi apagado até vencerem.
- Os registros com mais de 12 meses são apagados quando a lista é aberta ou chega um contato novo.
- Limites: 3 envios por hora por endereço de rede e 50 por dia no site inteiro.
- Ao mudar o texto do consentimento na página, mude `TERMO` em `web/piloto.py`.

## Entrevista

1. Quantos clientes cancelaram nos últimos 3 meses? Como você sabe esse número?
2. Conte o último cancelamento importante. Quando perceberam o risco?
3. O que já tentaram para reduzir? Funcionou?
4. Quem cuida disso, e com quais ferramentas?
5. Quanto isso custa por mês? Já pagaram para resolver?
6. Quais dados de uso, suporte e cobrança vocês conseguem exportar?

Pergunte sobre o que aconteceu, não se a pessoa "usaria" a ferramenta.

## Dados

- Peça as colunas dos modelos de CSV do app.
- Troque o ID real por um código. A tabela de correspondência fica com a empresa.
- Não peça nome, e-mail, telefone ou CPF. Dado com código ainda pode ser dado pessoal pela LGPD.
- Antes de receber: acordo por escrito com finalidade, prazo, exclusão e confidencialidade, revisado por advogado.
- A foto deve ser anterior ao cancelamento. Dados de depois da saída fazem o modelo parecer melhor do que é.

## Resultado

1. Registrar a situação inicial: churn de clientes e de receita dos últimos 6 meses.
2. Sortear os clientes em risco em dois grupos: um recebe contato, o outro segue o atendimento normal.
3. Após 60 dias, comparar cancelamentos e receita mantida. Com poucos clientes, tratar como indício, não prova.

## Publicar o caso

Só com autorização por escrito. Estrutura: situação, furos encontrados, ação, resultado com período e número de clientes, limitações e depoimento.
