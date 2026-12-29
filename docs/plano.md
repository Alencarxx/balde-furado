# Plano revisado (SaaS por assinatura)

Revisão do planejamento de 20/11/2023.

## Definições

- **Cliente:** a empresa assinante, não cada usuário dela.
- **Cancelou (Y = 1):** cancelou ou não renovou nos 60 dias seguintes à foto dos dados. Y = 0: continuou.
- **Dados de entrada:** só o que era conhecido na data da foto.
- **Voluntário x involuntário:** separar quem decidiu sair de quem saiu por falha de pagamento.

O prazo de 60 dias é um ponto de partida. Contratos anuais pedem uma janela ligada à renovação.

## Correções no plano original

| Original | Revisão |
|---|---|
| Y = 1 é cliente ativo | Y = 1 é cancelamento, que é o que queremos encontrar |
| Precisão = proporção de predições corretas | Isso é acurácia. Precisão = dos apontados como risco, quantos cancelaram |
| Recall dos clientes retidos | Recall dos cancelamentos: dos que cancelaram, quantos foram apontados |
| Maximizar a precisão | Olhar o acerto no topo da lista, que é quem a equipe consegue contatar |
| Divisão aleatória em treino e teste | Treinar no passado e testar em meses posteriores |
| Redes neurais, mídias sociais e aprendizado dinâmico | Fora do MVP |
| O modelo identifica os motivos | O modelo aponta sinais; o motivo se confirma em entrevista |

## Etapas

1. **Validar o problema:** conversar com 10 empresas SaaS. Avançar se pelo menos 3 aceitarem compartilhar dados.
2. **Diagnóstico:** com dados de uma empresa, medir churn de clientes e de receita, voluntário e involuntário, por tempo de casa e plano.
3. **Modelo:** avançar só se superar uma regra simples, como "uso caiu pela metade ou há fatura atrasada".
4. **Piloto:** agir sobre parte dos clientes em risco e comparar com um grupo sorteado que segue o atendimento normal.
5. **Produto:** integrações, publicação e automação, depois de um piloto com resultado.

## Limites da versão atual

- O teste em meses posteriores exige a coluna `data_foto` e histórico suficiente; sem isso, usa validação cruzada.
- O diagnóstico separa falha de pagamento (coluna opcional `tipo_cancelamento`), mas a previsão ainda junta os dois tipos.
- Exige ao menos 30 cancelamentos no histórico, o que é o mínimo para rodar, não garantia de confiança. Com menos que isso, o app mostra só o diagnóstico.
- A demonstração usa dados fictícios. Seus números não provam que o modelo funciona em empresas reais.
