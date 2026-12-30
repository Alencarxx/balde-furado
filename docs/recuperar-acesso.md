# Recuperar o acesso

O que fazer quando alguém esquece a senha.

| Quem esqueceu | Como resolver |
| --- | --- |
| Cliente | **Esqueci minha senha** (se o e-mail estiver ligado) ou falar com o administrador, que envia um link ou cria uma senha provisória |
| Administrador | Código de recuperação, link por e-mail, código por SMS ou o terminal |

**Prepare antes de precisar:** gere os códigos de recuperação e ligue o e-mail. Deixe o SMS por último: quem convencer a operadora a passar o seu número para outro chip (a "troca de chip") recebe os seus códigos.

## 1. Códigos de recuperação (comece por aqui)

Funcionam sem nenhum serviço de fora e não custam nada. Só o administrador tem.

1. Entre como administrador e abra **Configurações → Códigos de recuperação**.
2. Digite a senha atual e clique em **Gerar códigos**.
3. Guarde os 10 códigos em um gerenciador de senhas ou imprima e tranque o papel. **Eles aparecem uma única vez.**

Para usar: na tela de entrar, clique em **Esqueci minha senha** e depois em **Use um código de recuperação**. Informe o e-mail, um dos códigos e a senha nova.

Cada código funciona uma vez. Gerar códigos novos invalida todos os anteriores. Se acha que alguém viu a sua lista, gere outra.

## 2. E-mail pelo Gmail

Com ele, cliente e administrador recebem um link para criar a senha nova.

Vale criar uma conta do Gmail só para o sistema.

1. Na conta que vai enviar, abra [myaccount.google.com](https://myaccount.google.com), procure **Segurança** e ligue a **Verificação em duas etapas**.
2. Abra [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), dê o nome `Estanque` e clique em **Criar**. Copie as 16 letras. É a **senha de app**: a senha normal do Gmail não funciona.
3. Na Vercel, abra o projeto, depois **Settings → Environment Variables**, e cadastre, no ambiente **Production**:

| Nome | Valor |
| --- | --- |
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USUARIO` | o endereço do Gmail |
| `SMTP_SENHA` | as 16 letras, **sem espaços** (guarde como **Sensitive**) |
| `SMTP_REMETENTE` | `Estanque <o-mesmo-endereco@gmail.com>` |
| `ESTANQUE_URL` | o endereço do site, como `https://seu-projeto.vercel.app` |

4. **Publique de novo (redeploy):** em **Deployments**, nos três pontinhos da publicação mais recente, escolha **Redeploy**. Sem isso as variáveis não valem.
5. Entre como administrador, abra **E-mail e SMS** no menu e clique em **Enviar e-mail de teste**. Ele vai para o seu próprio e-mail.

A mesma página mostra o **nome** das variáveis que faltam e explica a falha quando o teste não sai. Mais detalhes, e como usar um domínio próprio, em [E-mail e domínio](email-e-dominio.md).

Depois de ligado, a página da empresa ganha o botão **Enviar link de nova senha** ao lado de cada usuário ativo. O link vale 30 minutos.

## 3. SMS pela Twilio (opcional, só para o administrador)

### Antes de criar a conta, saiba

Conferido na documentação da Twilio em dezembro de 2026. As regras mudam: confirme nos links.

- **A conta de teste não serve.** Ela só envia [textos prontos da Twilio](https://www.twilio.com/docs/usage/trials), e o código precisa ir em um texto do Estanque. É preciso **ativar a conta paga** (**Upgrade**, no painel dela).
- **Cada SMS é cobrado**, e o número de telefone comprado também. Os valores mudam: veja a [página de preços para o Brasil](https://www.twilio.com/en-us/sms/pricing/br).
- **Para o Brasil** ([regras](https://www.twilio.com/en-us/guidelines/br/sms)):
  - dá para enviar de um número de outro país (dos Estados Unidos, por exemplo), mas o remetente que aparece no celular pode ser outro;
  - número brasileiro comum só pode ser usado para conversa entre pessoas, não para mensagens de um sistema;
  - mostrar um nome como remetente exige um registro opcional que leva cerca de 10 semanas e vale só para TIM, Claro e Vivo;
  - a entrega não é garantida: teste com o seu celular.

### Passo a passo

1. Crie a conta em [twilio.com](https://www.twilio.com) e ative a conta paga.
2. No painel, copie o **Account SID** (começa com `AC`) e o **Auth Token**.
3. Compre um número com SMS (**Phone Numbers → Buy a number**).
4. Libere o Brasil em **Messaging → Settings → Geo permissions**.
5. Na Vercel, em **Settings → Environment Variables** (ambiente **Production**):

| Nome | Valor |
| --- | --- |
| `TWILIO_ACCOUNT_SID` | o Account SID |
| `TWILIO_AUTH_TOKEN` | o Auth Token (guarde como **Sensitive**) |
| `TWILIO_REMETENTE` | o número comprado, como `+15551234567` (ou o código `MG…` de um Messaging Service) |

6. Faça o **redeploy**.
7. No Estanque, abra **Configurações → Celular para recuperar a senha**, informe o número com DDD, a senha atual, e digite o código que chegar.

Sem as três variáveis, nada de SMS aparece no site.

Para usar: **Esqueci minha senha → receba um código por SMS**. O código tem 6 números, vale 10 minutos e aceita 5 tentativas. Há limites para não gerar gasto: 3 pedidos por conta e 5 por endereço de internet a cada hora, e 20 SMS por dia no site inteiro.

## 4. Pelo terminal (último recurso)

Serve quando não há código, e-mail nem SMS. Precisa de um computador com a pasta do projeto, já preparado como em [Publicar na Vercel](vercel.md), passo 5.

- **Site na Vercel:** em **Storage**, abra o banco no Neon, clique em **Connect**, copie o endereço que começa com `postgresql://` e abra `criar-admin-vercel.bat`. Depois copie outra coisa, para o endereço sair da área de transferência.
- **Sistema no seu computador:** abra `criar-admin.bat`.

Informe um nome e o **mesmo e-mail** do administrador. O programa avisa que a conta já existe e pergunta se deve definir uma senha nova. Responda `s` e digite a senha duas vezes. As sessões abertas são encerradas, e o nome da conta não muda. Contas de cliente nunca são alteradas por aqui.

Se acha que alguém entrou na sua conta, gere códigos novos e confira o celular em **Configurações**: o terminal não apaga nenhum dos dois.

## Para quem mantém o código

- Códigos de recuperação: 16 letras sorteadas (cerca de 78 bits); no banco fica só o resumo SHA-256.
- Código por SMS: no banco fica um HMAC feito com o `TWILIO_AUTH_TOKEN`. Trocar o token invalida os códigos pendentes.
- Trocar a senha por qualquer caminho encerra as sessões e cancela links e códigos por SMS pendentes. Os códigos de recuperação continuam valendo.
- O envio de SMS está todo em `web/sms.py`; para mudar de provedor, reescreva esse arquivo.
- Os limites são compartilhados por quem tentar: alguém que saiba o e-mail do administrador pode gastar os pedidos da hora (ou do dia) e atrasar a recuperação por SMS. Os códigos de recuperação não dependem disso.
- A resposta é a mesma exista a conta ou não, e o pedido dura ao menos 4 segundos. Se a Twilio demorar mais que isso, o tempo pode revelar que a conta existe.
