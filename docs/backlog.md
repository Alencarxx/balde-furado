# Backlog do Estanque

Critério de prioridade: quanto o item ajuda o cliente a **confiar no resultado** e a **perder menos receita**.

Situação: **Pronto** (implementado e testado), **Próximo**, **Depois**.

## 1. Entrada de dados (Pronto, falta validar com cliente)

| # | Item | O cliente ganha | Pronto quando |
|---|---|---|---|
| E1 | Verificar arquivos antes de analisar | Vê todos os problemas de uma vez, não um por tentativa | Lista aba, linha, coluna, valor, o que está errado e como corrigir |
| E2 | Reconhecer os nomes de colunas do cliente | Não precisa renomear a planilha | Sugere a correspondência e deixa o cliente ajustar |
| E3 | Planilha com os erros marcados | Corrige direto no Excel | Baixa a própria planilha com células destacadas e comentadas |
| E4 | Alertas de qualidade | Descobre dado suspeito que passaria sem erro | Avisa, por exemplo, mais usuários ativos que contratados |
| E5 | Prontidão dos dados | Sabe o que falta para ter previsão | Mostra quantos cancelamentos há e quantos faltam, e o efeito de cada lacuna |
| E6 | Mesmas mensagens nas outras entradas | Erros claros em qualquer caminho | API e arquivo de resultados listam os problemas do mesmo jeito |

## 2. Marca (Pronto, falta aprovação)

| # | Item | Pronto quando |
|---|---|---|
| M1 | Nova logo, ícone e cores | Aparece no login, no menu, na aba do navegador, no relatório e na demonstração |

## Conta, menu e novas entradas (Pronto, falta validar com cliente)

| # | Item | O usuário ganha |
|---|---|---|
| C1 | Área de configurações: nome, e-mail, senha e sessões | Controla a própria conta |
| C2 | Tema claro, escuro ou do computador | Usa como preferir |
| C3 | Administrador vê e atualiza os dados dos usuários | Resolve problemas de acesso sem ver senha |
| C4 | Menu que recolhe e expande | Mais espaço para as tabelas |
| N1 | Colar células do Excel ou do Google Planilhas | Envia sem salvar arquivo |
| N2 | Atualizar só os clientes atuais, sem reenviar o histórico | Rotina mensal bem mais curta |
| N3 | Simular um cliente por formulário | Testa uma conta e vê o que muda o risco |
| A3 | Lista "quem atender esta semana" | Começa o dia pelo que vale mais |

## Acompanhamento e primeiro acesso (Pronto, falta validar com cliente)

| # | Item | O cliente ganha |
|---|---|---|
| A1 | Motivo com números do cliente ("acessos caíram 60%") | Sabe o que dizer na ligação |
| A2 | Responsável, prazo e histórico de contatos por cliente | O time não esquece nem duplica contato |
| T3 | Passo a passo na primeira entrada | Chega ao primeiro resultado sem ajuda |

## Administração, ajuda, suporte e acesso (Pronto, falta validar com cliente)

| # | Item | Quem usa ganha |
|---|---|---|
| H1 | Área do administrador identificada, com página inicial | Não confunde a administração com a tela do cliente |
| H2 | Central de ajuda com dois manuais, busca e artigos próprios | Resolve a dúvida sem pedir ajuda |
| H3 | Suporte por chamados, com fila, notas internas e aviso por e-mail | Pede ajuda dentro do sistema e acompanha a resposta |
| R1 | Botão para mostrar a senha | Erra menos ao digitar |
| R2 | E-mail: status, teste e link de nova senha por usuário | O administrador confere o envio e ajuda quem perdeu a senha |
| R3 | Códigos de recuperação, SMS e terminal para o administrador | Não fica trancado para fora |

Falta testar o envio real de e-mail e de SMS no site publicado. O SMS exige conta paga na Twilio e fica desligado sem configuração.

## Convite para o piloto (Pronto, falta publicar)

| # | Item | Quem ganha |
|---|---|---|
| P1 | Página pública `/piloto`, com a proposta de 60 dias e o formulário de interesse | A empresa entende o piloto sem precisar de uma reunião |
| P2 | Interessados no piloto na administração, com situação, exclusão e aviso por e-mail | Nenhum contato se perde |

Textos de convite e onde procurar: [piloto.md](piloto.md).

## 3. Agir sobre o risco

Prontos, falta validar com cliente:

| # | Item | O cliente ganha |
|---|---|---|

Próximos:

| # | Item | O cliente ganha |
|---|---|---|
| A4 | Receita preservada: contatados que ficaram, comparados com os não contatados | Prova o retorno, com o aviso de que comparação sem sorteio não demonstra causa |
| A5 | Resumo semanal por e-mail | Volta ao sistema sem precisar lembrar |

## 4. Menos trabalho para alimentar (Depois)

| # | Item | O cliente ganha |
|---|---|---|
| T1 | Integrações com cobrança, CRM e suporte | Para de montar planilha |
| T2 | Histórico montado a partir de envios mensais | Não precisa reconstruir o passado à mão |

## 5. Confiança e segurança (Depois, etapa própria)

| # | Item |
|---|---|
| S1 | Trocar a senha do banco exposta durante os testes |
| S2 | Revisar login, permissões entre empresas e API |
| S3 | Verificação em duas etapas para o administrador |
| S4 | Termo de tratamento de dados (LGPD) e exclusão a pedido |
| S5 | Hospedagem que permita uso comercial |
| S6 | No texto de consentimento de `/piloto`, dizer quem é o responsável pelos dados e um canal de contato (falta definir a empresa) |

S1, S4 e S5 precisam estar resolvidos antes de receber dados reais de um piloto.

## O que só um piloto responde

Nenhum item acima prova que o Estanque traz valor. Isso pede pelo menos uma empresa de software por assinatura usando dados reais por 60 dias ou mais, para medir se as previsões acertam e se o time age sobre elas. Recomenda-se procurar essa empresa em paralelo, e revisar este backlog com o que ela disser.
