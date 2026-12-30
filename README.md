# Estanque

**IA que prevê perdas de clientes com base em dados.**

Mostra a empresas de software por assinatura quais clientes podem cancelar nos próximos 60 dias, por qual "furo" e quanta receita está em risco.

## Rodar (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\demo-streamlit.bat
```

Testes: `.\.venv\Scripts\python -m pytest`

## Versão web (login, administração, importação e API)

1. `criar-admin.bat`: cria a sua conta de administrador (uma vez).
2. `iniciar.bat`: abre o sistema em http://localhost:8000.

O banco fica em `dados/estanque.db`, fora do Git. Faça cópia dele: é onde estão usuários e análises.

Em servidor: HTTPS com `ESTANQUE_HTTPS=1`, proxy que preserve o `Host` e repasse o IP do visitante (`--forwarded-allow-ips` do uvicorn), e backup do banco.

## Demonstração na internet

No Streamlit Community Cloud, o arquivo principal é `app.py`. Lá só aparecem dados fictícios: o envio de arquivos existe apenas quando o app é aberto por `demo-streamlit.bat`, que atende somente este computador. O app não tem login; não libere arquivos em um servidor.

## Publicar a versão web na Vercel

Siga o [passo a passo](docs/vercel.md), que usa um banco Postgres. O plano gratuito (Hobby) é só para uso pessoal ou não comercial.

## Documentos

- [Dados que o cliente envia](docs/dados.md)
- [API](docs/api.md)
- [Publicar na Vercel](docs/vercel.md)
- [Recuperar o acesso](docs/recuperar-acesso.md)
- [Plano revisado](docs/plano.md)
- [Casos reais publicados](docs/casos.md)
- [Roteiro do piloto](docs/piloto.md)
- [Backlog](docs/backlog.md)
- [Marca: escolhida e alternativas](docs/marca/comparacao.html) (abra no navegador)

Dados de clientes ficam fora do Git: `.gitignore` bloqueia a pasta `dados/` e arquivos CSV, Excel e Parquet.

## Acompanhamento e resultados

- **Verificar arquivos:** antes de analisar, mostra todos os problemas de uma vez (linha, coluna e como corrigir), sugere a correspondência de colunas, devolve a planilha com as células marcadas e diz o que já dá para entregar. Veja [docs/dados.md](docs/dados.md).
- **Clientes em risco:** motivo com os números do cliente (queda de acessos, faturas atrasadas, licenças sem uso), ação sugerida e marcação de “contatado” ou “resolvido”.
- **Página do cliente:** responsável, prazo e linha do tempo dos contatos. Abra pelo código, em qualquer lista.
- **Relatório para a diretoria:** botão no painel, para imprimir ou salvar em PDF.
- **Resultados:** 60 dias depois, envie quem cancelou para conferir o acerto e ver a evolução.
- **Esqueci minha senha:** link por e-mail para todos; códigos de recuperação e SMS (opcional) para o administrador. Veja [docs/recuperar-acesso.md](docs/recuperar-acesso.md).

## Conta, rotina e outras entradas

- **Esta semana:** quem vale a pena contatar agora, pela receita em risco, com os prazos vencidos em destaque e o filtro “só os meus”.
- **Atualizar clientes:** envie só os clientes atuais, usando o modelo da última análise. Depois de 90 dias, reenvie o histórico.
- **Simular cliente:** preencha um formulário e veja o risco estimado. Nada é salvo.
- **Colar células:** dá para colar do Excel ou do Google Planilhas na tela de importar.
- **Configurações:** nome, e-mail, senha, tema e sessões. O menu pode ser recolhido.

- **Página do cliente:** motivo com números, responsável, prazo e histórico de contatos.
- **Primeiro acesso:** o painel mostra o passo a passo até o primeiro resultado.

## Administração, ajuda, suporte e acesso

- **Área do administrador:** faixa “Administração” e cor própria em todas as telas, e uma página inicial (`/admin/inicio`) com empresas, usuários, chamados, recuperação de acesso e auditoria.
- **Central de ajuda** (`/ajuda`): manual do usuário, manual do administrador (só para ele), busca e artigos próprios em texto simples. Os manuais ficam em `web/artigos/`; ao mudar uma tela, atualize o artigo dela.
- **Suporte** (`/suporte`): chamados por empresa, com fila, notas internas, situação e prioridade para o administrador. Com o e-mail ligado, há aviso de novidade, sem o texto do chamado.
- **Convite para o piloto** (`/piloto`, sem login): a proposta de 60 dias e o formulário de interesse; os contatos aparecem em **Interessados no piloto**, na administração. Veja [docs/piloto.md](docs/piloto.md).
- **Mostrar a senha:** botão em todos os campos de senha.
- **E-mail e SMS** (menu do administrador): o que está ligado, teste de envio e link de nova senha por usuário.
- **Recuperar o acesso:** códigos de recuperação, SMS pela Twilio (conta paga; desligado sem configuração) e o terminal. Veja [docs/recuperar-acesso.md](docs/recuperar-acesso.md).

