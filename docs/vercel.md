# Publicar o Estanque na Vercel

Este passo a passo coloca no ar a versão web, com login, importação e API. A demonstração do Streamlit continua igual, no Streamlit Community Cloud.

## Antes de começar

**O plano gratuito da Vercel (Hobby) é só para uso pessoal ou não comercial.** Os [termos da Vercel](https://vercel.com/legal/terms) dizem: “You shall only use the Services under a Hobby plan for your personal or non-commercial use.” Se for cobrar pelo sistema ou usá-lo no trabalho de uma empresa, contrate um plano pago.

Você vai precisar de:

- o código mais novo no GitHub, no ramo que a Vercel vai publicar (normalmente `main`);
- uma conta na [Vercel](https://vercel.com), de preferência entrando com o GitHub;
- este computador, com a pasta do projeto e o Python instalado (só para o passo 5).

Na Vercel os limites são menores que no seu computador: **10.000 clientes por tabela e 4 MB por envio**, somando os dois arquivos.

Os nomes dos botões estão em inglês, como aparecem no site. A Vercel muda as telas de vez em quando.

## 1. Importar o repositório

1. No painel da Vercel, clique em **Add New…** e depois em **Project**.
2. Escolha o repositório do Estanque e clique em **Import**.
3. Não mude nada nas opções de construção: os arquivos do projeto já dizem o que fazer.
4. Clique em **Deploy**.

É normal o site ainda dar erro depois desta primeira publicação: falta o banco.

Para conferir o ramo publicado: **Settings → Environments → Production → Branch Tracking**.

## 2. Criar o banco Postgres (Neon)

1. Dentro do projeto, abra **Storage**, escolha criar um banco e selecione **Neon** (Postgres). Aceite os termos, se pedir.
2. Na região, escolha **São Paulo** (`aws-sa-east-1`), a mesma do site. A região não pode ser trocada depois.
3. Escolha o plano gratuito. Se aparecer a opção **Auth**, pode desligar: o Estanque tem o próprio login.
4. Ao conectar o banco ao projeto (**Connect to Project**):
   - marque só o ambiente **Production**, para que publicações de teste não mexam nos dados verdadeiros (elas vão dar erro, por não terem banco);
   - deixe o campo de prefixo (**Connection Name** ou parecido) vazio, para a variável se chamar `DATABASE_URL`.

## 3. Conferir as variáveis

Abra **Settings → Environment Variables**.

1. Deve existir `DATABASE_URL` (o Neon cria sozinho, junto com outras que o Estanque não usa).
2. Marque **Enable access to System Environment Variables**. **Não pule este item:** é assim que o Estanque sabe que está na Vercel. Sem ele, os limites e a proteção contra tentativas de senha ficam errados.

Não precisa criar mais nenhuma variável para o sistema funcionar. Só o “Esqueci minha senha” exige outras, explicadas em [email-e-dominio.md](email-e-dominio.md).

## 4. Publicar de novo

As variáveis só valem para publicações novas. Abra **Deployments**, clique nos três pontinhos da publicação mais recente, escolha **Redeploy** e confirme.

## 5. Criar o primeiro administrador (no seu computador)

O endereço do banco contém a senha dele. **Não salve esse endereço em arquivo** e não o escreva dentro de um comando, que fica no histórico.

1. Na aba **Storage**, abra o banco, entre no Neon (**Open in Neon**), clique em **Connect** e copie o endereço que começa com `postgresql://`.
2. Abra o PowerShell na pasta do projeto e prepare o Python (só na primeira vez):

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-web.txt
```

3. Cole o bloco inteiro abaixo e aperte Enter. Quando ele pedir o endereço, cole com o **botão direito do mouse** (nada aparece na tela) e aperte Enter.

```powershell
& {
    $endereco = Read-Host "Cole o endereço do banco" -AsSecureString
    $env:DATABASE_URL = [System.Net.NetworkCredential]::new("", $endereco).Password
    try {
        if ($env:DATABASE_URL -notlike "postgres*") { throw "Isso não parece o endereço do banco. Cole o bloco de novo." }
        .\.venv\Scripts\python -m web.criar_admin
    }
    finally { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue }
}
```

4. Informe seu nome, e-mail e uma senha de pelo menos 12 caracteres (duas vezes). No fim deve aparecer **Administrador criado**. Depois de entrar no site, gere os [códigos de recuperação](recuperar-acesso.md).
5. Copie qualquer outra coisa, para tirar o endereço da área de transferência. Se o histórico dela estiver ligado (tecla Windows + V), apague o item.

## 6. Verificar

Troque `SEU-PROJETO` pelo endereço que a Vercel mostra.

1. `https://SEU-PROJETO.vercel.app/saude` deve mostrar `{"estado":"ok"}`.
2. Em `https://SEU-PROJETO.vercel.app/api/openapi.json`, procure (Ctrl+F) por `10.000 clientes`. Se aparecer `50.000`, volte ao passo 3 e publique de novo.
3. Em `https://SEU-PROJETO.vercel.app/entrar`, entre como administrador e crie uma empresa de teste e um usuário.
4. Em uma janela anônima, entre com esse usuário, troque a senha provisória, baixe os modelos de planilha, importe os dois e abra o painel. Use dados inventados.
5. Desative a empresa de teste.
6. Confira se a demonstração do Streamlit continua abrindo.

Se uma página der erro, abra **Logs** no projeto. A mensagem “Configure DATABASE_URL” indica que o passo 2, 3 ou 4 ficou incompleto.

## Voltar atrás

Se uma publicação nova estragar o site:

1. Na página inicial do projeto, no quadro **Production Deployment**, clique em **Instant Rollback**.
2. Clique em **Continue** e depois em **Confirm Rollback**.

No plano Hobby só dá para voltar para a publicação imediatamente anterior ([documentação](https://vercel.com/docs/deployments/instant-rollback)).

Duas observações:

- depois de voltar, **as publicações novas deixam de ir ao ar sozinhas**. Quando o problema estiver corrigido, desfaça pelo botão **Manage** do mesmo quadro;
- voltar o site **não volta o banco**: o que foi cadastrado ou apagado continua como está.

## Para quem mantém o código

- `pyproject.toml`: a Vercel instala o que está nele, na versão 3.14 do Python. O Streamlit Community Cloud prefere o `requirements.txt`. Um pacote novo da versão web precisa entrar no `pyproject.toml` e no `requirements-web.txt`.
- Não crie `uv.lock`, `Pipfile` nem `environment.yml` na raiz: o Streamlit passaria a usar esse arquivo no lugar do `requirements.txt`.
- `vercel.json` escolhe a região de São Paulo; `.vercelignore` deixa testes, documentos e dados fora do envio.
