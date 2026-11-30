# ADR 0211 — M21: consultas protegidas e ingestão contínua independente

Status: implementação do Commit 239, continuidade das ADRs 0209 e 0210.
Owner: M21 Analytics; RH/Folha continua M20. Autoridades transacionais não mudam.

## Decisão

O API process consulta apenas o banco analítico para valores de negócio. A consulta
de autorização/empresa permanece no contrato público M1. BI desligado, configuração
inválida ou indisponibilidade analítica não impedem startup/readiness da operação.
`ANALYTICS_ENABLED` é opt-in; conexão analítica tem pool e credenciais próprios.
Nenhuma estação acessa PostgreSQL ou recebe parâmetros de infraestrutura.

Os GETs `/api/v1/analytics/metrics`, `/cockpit`, `/catalog`, `/snapshots` e
`/snapshots/{id}` exigem Bearer, company_id e período. Códigos/dimensões são
allowlisted, RBAC/escopo/MFA precedem lookup e também respostas condicionais 304.
Default deny: dashboard.read não libera financeiro, RH ou margem. Filial isolada
não autoriza agregado da empresa. Nenhuma API pública aceita fatos ou altera o OLTP.

Dinheiro/percentuais são strings Decimal exatas; null significa lacuna/razão indefinida
com issues explícitas. Cada resposta identifica o cutoff efetivo da evidência,
moeda/fuso/período. ETag forte deriva de toda a representação filtrada, não apenas
de uma versão compartilhada entre usuários/canais. Cache-Control: no-store em todos
os desfechos. If-None-Match nunca contorna autorização. Sem mutações públicas,
If-Match não é requisito de GET; concorrência de snapshots permanece no worker.

## Ingestão e transações

Eventos corporativos já emitidos em Outbox chegam pelo RabbitMQ às filas próprias
M21 por domínio. O worker grava Inbox no banco analítico: identidade/hash por tenant,
correlation_id, cursores monotônicos por domínio/agregado/versão/timestamp e invalidação
dos jobs configurados na mesma transação. ACK ocorre depois do commit. Conteúdo de
evento não é usado como valor financeiro: evento é notificação para reler o owner.
Retries e DLQ usam a topologia corporativa; logs contêm apenas códigos/escopo, nunca
payload de folha, credencial ou conta. Versões antigas não regredem cursor/snapshot.

`analytics_admin.refresh_job` é fila durável tenant-bound. Claim com FOR UPDATE SKIP
LOCKED, atualização de estado + evidência + snapshot versionado + audit é atômica
no PostgreSQL analítico. Crash ou falha de fonte/audit deixa o job pendente para retry;
nenhum snapshot anterior é reescrito. Bootstrap e refresh periódico recuperam eventos
anteriores à inscrição, notificações perdidas e fontes sem evento. Não há dual-write
distribuído nem dependência síncrona dos fluxos de operação com o BI.

Migration **0070 somente na cadeia analítica** adiciona Inbox/cursor/jobs com RLS;
o head operacional continua **0069**. Reversão 0070 ↔ 0069 e comparação completa de
metadata são exercitadas em bancos descartáveis, além do ciclo histórico 0069 ↔ 0068.

## Adaptadores de fontes

M21 depende apenas de `AnalyticalSourcePort`. Traduções dos modelos dos owners ficam
explicitamente no composition root `erp/apps/analytics_sources.py`, fora dos bounded
contexts: é a ACL do READ MODEL aprovado (Etapa 4 §9), não licença para imports
cross-domain dentro de módulos. A transação de captura usa REPEATABLE READ + READ ONLY,
timeout de statement e limite de linhas; nenhuma tabela de owner é escrita.
Falha/captura acima do limite aborta o refresh inteiro, sem publicar zero parcial.

Cobertura atual é declarada conservadoramente:

- Produção: coorte por vencimento, boas da última operação e refugo em UOM da OP.
  Não soma produto intermediário como produto acabado.
- Financeiro: parcelas aprovadas/agendadas ainda não pagas, somente na posição atual.
  Extratos fechados na data exata, com universo de contas explicitamente informado
  por empresa. Não inventa histórico de posições a partir de saldo atual.
- RH: competências/colaboradores esperados, espelho fechado e resumo READY; segundos
  não divisíveis por 60 geram incompletude, sem truncamento de minutos autorizados.
- Folha: holerites de lotes fechados; somente BRL, sem FX. Encargos patronais completos
  ainda não possuem export do owner: None, nunca FGTS tomado como total de encargos.
- Comercial: a persistência atual não possui vínculo fiscal-pedido/atribuição de custos
  completo nem registro completo de devoluções. O adaptador padrão sinaliza receita
  e coorte incompletas. Não trata pedido pago, nota de transferência ou total fiscal
  isolado como receita comercial certificada. Adapters que forneçam os contratos puros
  completos já podem alimentar os 16 KPIs, sem modificar o motor.
- Recebíveis: fonte ausente explícita; não cria outro módulo nem presume faturamento.

O fechamento técnico do M21 não certifica a completude desses owners. Lacunas acima
aparecem no cockpit e no relatório operacional até existirem contratos autoritativos.

## UI e validação

`/ui/analytics/cockpit` é shell público sem dados embarcados. Token fica só em memória,
é limpo após login/falha/logout/pagehide; requests usam credentials:omit e no-store.
Troca de empresa/período aborta requests, invalida geração e remove números/histórico.
Conteúdo remoto entra por textContent, nunca HTML. Gráfico usa conversão numérica
exclusivamente em geometria SVG; valores financeiros exibidos continuam strings exatas.
Testes exercitam APIs, RBAC/MFA, isolamento, Inbox/replays/out-of-order, rollback,
SKIP LOCKED, Outbox → RabbitMQ → Inbox → snapshot e Chromium desktop/mobile.
