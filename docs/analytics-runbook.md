# M21 — Visão Executiva e ingestão contínua

## Escopo operacional

O slice entrega 16 definições de KPI (ADR 0210), leituras REST tenant-bound, snapshots
imutáveis, cockpit `/ui/analytics/cockpit` e ingestão assíncrona independente.
O M21 não é autoridade comercial, fiscal, física, financeira ou de folha. Falha do BI
não bloqueia a operação. RH/Folha permanece M20; M21 continua Analytics/BI.
Arquitetura: ADRs 0209, 0210 e [0211](adr/0211-m21-api-ingestion-and-source-coverage.md).
Persistência inicial: [runbook do Commit 238](analytics-persistence-runbook.md).

## Implantação no servidor

1. Provisionar `erp_analytics` em PostgreSQL separado do banco OLTP, com credencial
   de migrations e credencial de runtime distintas. Nunca copiar `.env` do servidor
   para uma estação. Configurar `ANALYTICS_POSTGRES_HOST`, `PORT`, `DB`, `USER` e
   `PASSWORD` no ambiente do serviço central/worker (prefixo completo em cada chave).
2. Aplicar **somente no banco analítico**:

   ```powershell
   .\.venv\Scripts\python.exe -m alembic -n analytics upgrade head
   ```

   Head analítico: **0070**. Head OLTP: **0069**, sem novo DDL operacional neste lote.
   A cadeia analítica tem version table própria. Não executar downgrade no operador.
3. Para o runtime usar role **NOSUPERUSER NOBYPASSRLS**, sem DDL/TRUNCATE. Além dos
   grants da 0069: SELECT/INSERT no Inbox e SELECT/INSERT/UPDATE em cursor/jobs,
   com USAGE em `analytics_admin`. RLS habilitado e forçado em todas as sete tabelas.
   O serviço configura `erp.analytics_company` LOCAL por transação; o pool não retém
   o tenant. A role de migrations não deve executar API/worker.
4. Definir `ANALYTICS_ENABLED=true` no **processo da API** e reiniciar o serviço
   conforme o perfil central já homologado. Banco analítico não configurado responde
   `ANALYTICS_UNAVAILABLE` apenas nas consultas BI. Readiness operacional não depende dele.
5. O worker usa parâmetros PostgreSQL/RabbitMQ do servidor para ler os owners e consumir
   eventos. Para a fonte operacional usar credencial de leitura com SELECT apenas nos
   read models envolvidos. A captura executa REPEATABLE READ + READ ONLY, timeout de
   5 segundos por statement e limite de 10.000 linhas por coleção; não escreve no OLTP.
6. Iniciar um worker por empresa/escopo governado. Exemplo (substituir UUIDs sintéticos
   por empresa, ator de sistema e contas bancárias aprovadas da implantação):

   ```powershell
   .\.venv\Scripts\python.exe -m erp.apps.analytics_worker --company 11111111-1111-4111-8111-111111111111 --actor 22222222-2222-4222-8222-222222222222 --start 2026-11-01 --end 2026-11-30 --uom EA --interval 60 --bank-account 33333333-3333-4333-8333-333333333333
   ```

   `--once` executa bootstrap/consumo/refresh uma vez. Sem a flag, o processo recebe
   notificações continuamente e faz refresh completo periódico. A configuração de
   período é explícita: atualizar a janela na virada da competência/data de corte.
   Não seleciona automaticamente períodos futuros. Use supervisor do serviço para
   reinício. Contas bancárias devem ser da empresa do processo; sem universo explícito,
   a posição é lacuna. UOM padrão **EA** (unidade do catálogo industrial); não há FX
   ou conversão implícita de unidades. Intervalo permitido: 5 a 86.400 segundos.

Estações abrem o cockpit do servidor. Não precisam de drivers SQL, credenciais de
banco, RabbitMQ ou chaves do keyring. Token é mantido exclusivamente em memória.

## Operação diária e filtros

Conectar com identidade autorizada, informar empresa, intervalo e UOM. Consultar os
indicadores e conferir **Dados conhecidos até**. Atualizar consulta lê o banco BI;
não dispara transação operacional nem cria fatos. Período/canal alterado limpa os
resultados e aborta requisições anteriores. Filtro de canal retorna só KPIs comerciais.
Não atribui caixa, produção ou folha da empresa a um marketplace.

Os painéis distinguem AVAILABLE/Confirmado, INCOMPLETE/Dados insuficientes e
UNDEFINED/Sem base de comparação. Zero confirmado é diferente de dado ausente.
Dinheiro é exibido a partir de string Decimal exata; proporções do SVG não realizam
contabilidade. Snapshots anteriores mantêm valores, cutoff, fonte e versão originais.
Verificar período/unidade e versão ao comparar leituras. Não somar snapshots sucessivos.
No visualizador, o campo Revisão do snapshot permite abrir qualquer revisão preservada
até a última carregada no histórico, sem alterar os registros.

## Contratos REST

Todos os GETs exigem Bearer, `company_id`, `start`, `end`; opcionais: `as_of` consciente
de timezone, moeda alpha-3, timezone IANA, `metric` repetível com códigos distintos e
`channel`. Dados fora de cobertura retornam `ANALYTICS_NOT_FOUND`; não há fallback ao
OLTP. O cutoff retornado é o efetivo da evidência selecionada, nunca o horário presumido.

| Método e rota | Resultado |
|---|---|
| GET `/api/v1/analytics/metrics` | KPIs solicitados; `uom` explícita, padrão EA |
| GET `/api/v1/analytics/cockpit` | Mesmo contrato de metrics para a interface |
| GET `/api/v1/analytics/catalog` | Códigos, áreas, unidades e versões autorizados |
| GET `/api/v1/analytics/snapshots` | Última versão por projeção, período, moeda/fuso/cutoff e paginação |
| GET `/api/v1/analytics/snapshots/{id}` | Snapshot por ID e `version` opcional; mantém histórico |

Paginação: `page` >= 1 e `page_size` de 1 a 100; IDs UUID, enums e datas validados.
Valores monetários/percentuais são strings; null sempre traz `issues`. O API não expõe
fatos brutos, nomes/CPF, salários individuais, XML, dados bancários ou payloads de eventos.
ETag forte acompanha métricas/snapshots e identifica a representação filtrada. Se usar
If-None-Match, a autorização acontece antes do 304. Cache-Control: no-store em sucesso,
304, erro de validação, acesso negado e falha. Não existem mutações públicas no slice;
If-Match não é exigido nos GETs. O worker usa compare-and-swap da versão da projeção.

## RBAC e MFA

| Permissão | Escopo |
|---|---|
| `analytics.dashboard.read` | Acesso base; não concede campos de outras áreas |
| `analytics.commercial.read` | Receita/ticket/cancelamentos/devoluções |
| `analytics.margin.read` | Contribuição e margem; MFA nível 3 e leitura comercial |
| `analytics.manufacturing.read` | Cumprimento de OPs e refugo |
| `analytics.finance.read` | Obrigações, recebíveis e caixa; MFA nível 3 |
| `analytics.hr.read` | Folha/horas; MFA nível 3 |

Peso da folha sobre receita exige também commercial.read. Escopo de empresa/grupo
autorizado no M1 é obrigatório; acesso só à filial não libera agregado da empresa.
O cockpit oculta grupos/campos sem concessão; o backend rejeita a consulta explícita
sem permissão. O catálogo não permite contornar as mesmas regras. Permissões futuras
de definição/metas/budget/alerta não concedem escrita nas transações dos owners.

## Ingestão, idempotência e recuperação

Fluxo: **Outbox → RabbitMQ → Inbox M21 → fila durável → captura read-only → evidência
e snapshot + audit atômicos → consulta**. Não há publicação antes do commit do owner.
Bindings duráveis do worker: `sales.#`, `sales_b2b.#`, `fiscal.#`, `finance.#`, `treasury.#`,
`bank_reconciliation.#`, `production.#`, `hr.#`, `payroll.#`, cada qual com retry e DLQ
corporativos. O worker não modifica envelopes existentes. Eventos não são usados como
valores financeiros; notificam a releitura do owner por contratos normalizados.

- Inbox: deduplica `(company_id, message_id)` com hash canônico; reuso do ID com outro
  conteúdo é conflito. Grava correlation_id e resultado ACCEPTED/STALE, sem payload.
- Cursor: versão crescente por tenant/domínio/agregado e timestamp não regressivo.
  Eventos fora de ordem não substituem estado novo. Relógio futuro acima de cinco
  minutos é rejeitado; corrigir origem/NTP, não editar a mensagem da DLQ.
- Queue: `refresh_job` guarda versão solicitada/concluída. Claim via FOR UPDATE SKIP
  LOCKED; concorrentes não processam o mesmo job ao mesmo tempo. Nova solicitação
  durante um refresh fica pendente para a execução seguinte.
- Falha de captura, timeout, discrepância de escopo ou audit provoca rollback do refresh
  inteiro. Inbox/solicitação já confirmados persistem, e o job continua pendente.
  Retomar o worker; o snapshot anterior permanece disponível com seu cutoff original.
- ACK só após commit do Inbox. Falha transitória usa retries corporativos; erro de
  contrato vai para DLQ. Diagnosticar por correlation_id/código, corrigir o produtor e
  usar replay governado; nunca editar payload para forçar aceitação.
- Bootstrap/refresh periódico é caminho de recuperação inclusive quando o evento chegou
  antes da inscrição do job ou a fonte não emite notificação. Não apagar Inbox/cursores
  para “resolver” replay. Não regravar snapshot antigo; criar nova versão.

Logs estruturados: `analytics.configuration_unavailable`, `analytics.transport_unavailable`,
`analytics.refresh_failed`, `analytics.worker_failed`. Não registrar salários, contas,
payload completo, senhas ou tokens. Em indisponibilidade, conferir endpoint BI, configuração
do processo, permissões/schema 0070, pendências da fila e DLQ. Não reiniciar o OLTP para
corrigir o BI nem fazer prune/reset de volumes. Backup analítico inclui evidências,
snapshots, audit, Inbox/cursores/jobs e version table; restauração exige ensaio isolado.

## Cobertura e lacunas de fontes

O motor suporta todos os 16 KPIs, mas uma razão só é confirmada quando os owners fornecem
a base completa. O adaptador padrão mantém lacunas necessárias identificadas na ADR 0211:

- `REVENUE_INCOMPLETE` / `ORDERS_INCOMPLETE`: vínculo fiscal-pedido, custos e registro
  completo de devoluções ausentes. Não usar “pedido pago” ou total isolado de NF como
  substituto da receita comercial certificada. Fornecer export do owner conforme os
  contratos puros; não lançar correção no banco BI.
- `RECEIVABLES_UNAVAILABLE`: fonte de recebíveis ausente; não criar faturamento hipotético.
- `EMPLOYER_CHARGES_UNAVAILABLE` / `PAYROLL_INCOMPLETE`: encargos completos/cobertura da
  competência não certificados. FGTS isolado não é o total patronal.
- `ATTENDANCE_INCOMPLETE`: espelhos/competências esperadas sem fechamento/resumo READY
  ou segundos não representáveis em minutos inteiros. Sem arredondamento especulativo.
- `BANK_POSITION_UNAVAILABLE` / `BANK_POSITION_INCOMPLETE`: universo de contas/extratos
  ausente ou fechamento fora da data exata. Não transportar saldo antigo para outro dia.
- `PAYABLES_INCOMPLETE`: posição histórica não reconstruível ou fonte alterada após o
  cutoff. Provisões VOIDED não são obrigações abertas; não duplicar remessa como dívida.
- `PRODUCTION_INCOMPLETE`: fonte incompleta ou refugo de matéria-prima sem equivalência
  certificada com a unidade do produto final. Só boas da última operação; nunca somar
  produto intermediário nem misturar KG/G/EA no denominador.
- ZERO_DENOMINATOR / NEGATIVE_DENOMINATOR: razão indefinida; não substituir por 0% ou 100%.

Novos adapters de `AnalyticalSourcePort` podem fornecer exportações completas para os
contratos já existentes. Devem preservar empresa/moeda/cutoff, deduplicação e completude
declarada. Esses gaps de ownership permanecem visíveis; fechamento técnico do M21 não
certifica a qualidade de fontes que ainda não possuem export autoritativo.

## Validação e evidências

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_analytics_closure
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_analytics_closure.py
.\.venv\Scripts\python.exe -m ruff check erp tests migrations scripts
.\.venv\Scripts\python.exe -m alembic heads
.\.venv\Scripts\python.exe -m alembic -n analytics heads
```

O runner usa bancos e vhost descartáveis próprios. As fixtures analíticas também criam
seus próprios bancos; a reversão 0070 ↔ 0069 e 0069 ↔ 0068 nunca alcança o operador.
Inclui teste de escrita proibida na transação de fonte, rollback injetado, Inbox concorrente,
RLS/ORM sem drift, leitura protegida e Chromium desktop/mobile. Screenshots sintéticos:
`test-results/commit-239-browser/analytics-desktop.png` e `analytics-mobile.png` na mesma pasta.
Relatórios global/focado em `test-results/commit-239-*.log`, `*.xml` e `*-coverage.json`.
O [relatório de fechamento](analytics-closure.md) consolida os resultados observados.
