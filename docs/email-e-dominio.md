# E-mail de "esqueci minha senha" e domínio próprio

Este guia tem duas partes, que podem ser feitas em qualquer ordem:

- **Parte A:** fazer o site enviar o e-mail de senha nova, usando uma conta do Gmail.
- **Parte B:** usar um endereço seu (por exemplo, `app.suaempresa.com.br`) no lugar do `.vercel.app`.

Ele parte do site já publicado, como explica [Publicar na Vercel](vercel.md).

**O plano gratuito da Vercel (Hobby) é só para uso não comercial.** Se o sistema for cobrado ou usado no trabalho de uma empresa, contrate um plano pago, com ou sem domínio próprio.

Os nomes dos botões podem mudar: o Google e a Vercel alteram as telas de vez em quando.

## Parte A: enviar e-mail pelo Gmail

Sem esta configuração nada quebra: a tela "Esqueci minha senha" orienta o cliente a falar com o administrador, e o administrador a usar um [código de recuperação](recuperar-acesso.md).

Vale criar uma conta do Gmail só para o sistema. As pessoas vão ver esse endereço como remetente, e você não precisa guardar na Vercel uma senha da sua conta pessoal.

### 1. Ligar a verificação em duas etapas

1. Entre na conta do Gmail que vai enviar os e-mails.
2. Abra [myaccount.google.com](https://myaccount.google.com) e procure **Segurança** (em algumas contas, **Segurança e login**).
3. Ative a **Verificação em duas etapas** e siga as instruções.

Sem ela o Google não deixa criar senha de app.

### 2. Criar a senha de app

Senha de app é uma senha separada, de 16 letras, só para um programa. A sua senha normal do Gmail **não** funciona aqui.

1. Abra [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords). O Google pode pedir a sua senha de novo.
2. Dê um nome, como `Estanque`, e clique em **Criar**.
3. Copie as 16 letras. Elas aparecem uma única vez.

Se o Google disser que a opção não está disponível, a [ajuda dele](https://support.google.com/accounts/answer/185833?hl=pt-BR) cita três causas: a verificação em duas etapas usa apenas chaves de segurança; a conta é de trabalho ou escola; ou a conta tem a Proteção Avançada.

**Trate essa senha como qualquer outra:** não a salve em arquivo do projeto, não a mande por mensagem e não a mostre em captura de tela.

### 3. Cadastrar as variáveis na Vercel

No projeto, abra **Settings → Environment Variables** e cadastre as seis, marcando o ambiente **Production**:

| Nome | Valor |
| --- | --- |
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USUARIO` | o endereço do Gmail, por exemplo `avisos.estanque@gmail.com` |
| `SMTP_SENHA` | as 16 letras da senha de app, **sem espaços** |
| `SMTP_REMETENTE` | `Estanque <avisos.estanque@gmail.com>`, com o mesmo endereço do usuário |
| `ESTANQUE_URL` | o endereço público do site, por exemplo `https://seu-projeto.vercel.app` |

Cuidados:

- `ESTANQUE_URL` precisa começar com `https://`. É ele que vai dentro do link do e-mail: se estiver errado, o link leva ao lugar errado.
- Use o endereço **de produção**, não o de uma publicação específica (aqueles com letras e números no meio).
- Para `SMTP_SENHA`, se a tela oferecer guardar como segredo (**Secret** ou **Sensitive**), escolha essa opção. Depois de salvo, o valor não aparece mais.
- `SMTP_PORT` é a única que pode ficar de fora (o padrão é 587). Faltando qualquer outra, o envio fica desligado.

### 4. Publicar de novo (redeploy)

As variáveis só valem para publicações novas. Abra **Deployments**, clique nos três pontinhos da publicação mais recente, escolha **Redeploy** e confirme.

### 5. Testar

1. Abra o site em uma janela anônima e clique em **Esqueci minha senha**.
2. Informe o e-mail de um usuário que já existe no Estanque (pode ser o seu, de administrador).
3. Abra o e-mail, clique no link e crie a senha nova.
4. Entre com ela.

### Se o e-mail não chegar

A tela mostra a mesma mensagem com ou sem conta, de propósito, para ninguém descobrir quem usa o sistema. Para saber o que houve:

1. Olhe a caixa de spam.
2. Entre como administrador e abra **Auditoria**:
   - **recuperação de senha pedida:** o Gmail aceitou o e-mail;
   - **falha no e-mail de recuperação:** o envio falhou. O nome do erro aparece ao lado. `SMTPAuthenticationError` é usuário ou senha de app errados; `TimeoutError` ou `gaierror` costuma ser `SMTP_HOST` ou `SMTP_PORT` errados;
   - **nenhuma linha nova:** não há usuário ativo com esse e-mail, a empresa está desativada ou o limite de pedidos foi atingido.
3. Se a tela disser que o envio não está configurado, falta alguma variável ou o redeploy.

**Mudou a senha da conta do Google?** As senhas de app deixam de valer. Crie outra, atualize `SMTP_SENHA` e publique de novo.

O Gmail limita a quantidade de envios por dia. Para poucos usuários isso não costuma atrapalhar; se o sistema crescer, considere um serviço próprio para e-mails automáticos (mudam só as variáveis `SMTP_*`).

## Parte B: ligar um domínio próprio

Você precisa ter um domínio. Se não tiver, registre um em uma empresa de registro (para `.com.br`, o [Registro.br](https://registro.br)). O registro e a renovação são pagos à parte, para essa empresa; confira o valor no site dela.

### 1. Escolher o endereço

- Um **subdomínio**, como `app.suaempresa.com.br`, é o mais simples e não mexe no site que a empresa já tenha em `suaempresa.com.br`.
- O **domínio principal**, `suaempresa.com.br`, serve se ele for só para o Estanque.

### 2. Adicionar na Vercel

1. Abra o projeto, depois **Settings** e **Domains**.
2. Clique em **Add Existing** (ou **Add Domain**), digite o endereço e confirme.
3. Se você adicionou o domínio principal, a Vercel sugere incluir também o `www`. Aceite e deixe um redirecionar para o outro.

### 3. Criar o registro no DNS

A Vercel mostra qual registro criar. Ele é criado no painel de quem cuida do DNS do domínio (normalmente a empresa onde ele foi registrado), na área de **DNS** ou **Zona DNS**.

- Para subdomínio, o registro é do tipo **CNAME**.
- Para o domínio principal, é do tipo **A**.

**Copie exatamente os valores que a Vercel mostrar para o seu projeto**; não use valores de outros guias. Se a Vercel pedir também um registro **TXT**, crie-o do mesmo jeito.

A Vercel também oferece trocar os *nameservers* do domínio. Não faça isso se o domínio já recebe e-mail ou tem outro site, a menos que saiba copiar todos os registros atuais antes: eles podem parar de funcionar.

### 4. Esperar e conferir

A mudança no DNS pode levar de alguns minutos a muitas horas. Quando a tela **Domains** mostrar o domínio como válido, o certificado (o cadeado do `https`) é criado pela própria Vercel. Abra `https://app.suaempresa.com.br/saude`: deve aparecer `{"estado":"ok"}`.

### 5. Atualizar o `ESTANQUE_URL`

**Não pule este passo.** Em **Settings → Environment Variables**, troque `ESTANQUE_URL` pelo endereço novo (com `https://`) e faça o **redeploy**. Sem isso, os links dos e-mails continuam apontando para o endereço antigo.

Quem usa a API também passa a poder usar o endereço novo. Cada pessoa precisa entrar de novo no site, porque o login vale por endereço.

## No seu computador

Para testar o envio rodando o sistema localmente, defina as mesmas variáveis no PowerShell antes de abrir o `iniciar.bat`, usando `ESTANQUE_URL=http://localhost:8000` (`http` só é aceito para o próprio computador). Não grave a senha em arquivo do projeto.

## Para quem mantém o código

- A conexão com o servidor de e-mail é sempre cifrada: STARTTLS na porta 587 (e nas demais), TLS direto na 465. Sem TLS ou com certificado inválido, nada é enviado.
- O link vale 30 minutos, funciona uma vez e só o mais recente vale. No banco fica apenas o hash do código. O código vai depois do `#`, por isso não aparece nos logs de acesso; a página precisa de JavaScript.
- Limites a cada 15 minutos: 3 pedidos por e-mail e 10 por IP. Como o limite por e-mail vale para qualquer visitante, alguém pode gastar de propósito a cota de outra pessoa e atrasar o pedido dela.
- **Limitação sobre o tempo de resposta:** o e-mail é enviado antes de a página responder (na Vercel, um envio "em segundo plano" poderia ser interrompido). Todo pedido dentro do limite demora ao menos 4 segundos, exista a conta ou não. Se o servidor de e-mail demorar mais que isso, a resposta para uma conta existente fica mais lenta, e quem medir o tempo pode deduzir que ela existe. Os limites de pedidos reduzem, mas não eliminam, esse tipo de sondagem. O piso é `TEMPO_RESPOSTA`, em `web/rotas/acesso.py`.
- Cada pedido desses ocupa uma linha de execução do servidor enquanto espera.
