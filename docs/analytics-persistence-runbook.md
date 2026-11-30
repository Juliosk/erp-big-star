# M21 — Persistência analítica e agregação (Commit 238)

## Topologia e migrations 0069

O M21 é read-only em relação à operação. Possui banco PostgreSQL **fisicamente
separado**, `erp_analytics`, credenciais e pool próprios; não instala tabelas no OLTP.
`AnalyticsBase` não herda nem registra tabelas em `erp.platform.database.Base`.
Não há FK física para a empresa ou para documentos de outros bancos/domínios.

Há duas cadeias Alembic deliberadamente independentes, com tabelas `alembic_version`
em bancos distintos:

- Padrão: `alembic upgrade head` aplica o marcador operacional **0069**, sem DDL BI.
- Analítica: `alembic -n analytics upgrade head` aplica a baseline vazia 0068 e a
  migration analítica **0069** (quatro tabelas). Nunca aponte essa cadeia ao OLTP.
- Ambos os ciclos `0069 → 0068 → 0069` são testados em bancos descartáveis próprios.
  Downgrade analítico apaga evidência: só executar em teste isolado ou recuperação
  formal com backup. Não é procedimento de atualização do ambiente operacional.

Configuração **somente no servidor**, explícita e sem fallback para credenciais OLTP:
`ANALYTICS_POSTGRES_HOST`, `ANALYTICS_POSTGRES_PORT`, `ANALYTICS_POSTGRES_DB`,
`ANALYTICS_POSTGRES_USER`, `ANALYTICS_POSTGRES_PASSWORD` (secret externo).
A senha não aparece em logs; parâmetros SQL são ocultos. UTC nas conexões.
O nome do banco deve diferir do banco operacional e dos bancos de sistema, mesmo
se forem usados aliases de host. Nenhuma estação recebe esses parâmetros.

O administrador provisiona o banco e as roles fora da migration. A role de runtime
deve ser **NOSUPERUSER NOBYPASSRLS**, sem DDL/TRUNCATE, com CONNECT/USAGE nos schemas
e apenas SELECT/INSERT nas evidências/audit e SELECT/INSERT/UPDATE na projection.
A role de migrations é separada e não é usada pela aplicação. FORCE ROW LEVEL
SECURITY não restringe superusuários ou roles BYPASSRLS: esses privilégios são
incompatíveis com o runtime. Nenhum GRANT global ou criação de role de produção
é executado automaticamente por este commit.

## Estruturas e fronteira transacional

- `fact.evidence_snapshot`: evidência normalizada imutável, manifesto de completude,
  janela/cutoff/moeda, hash SHA-256, actor e versão de formato. Snapshot limitado a
  16 MiB; não é data lake de payloads arbitrários. Valores Decimal são strings
  tipadas em JSONB, nunca float. A PK é `(company_id, id)`.
- `semantic.projection`: ponteiro para a última versão, atualizado por compare-and-swap.
- `semantic.kpi_snapshot`: resultados imutáveis com PK `(company_id, projection_id,
  version)`, referência composta à evidência e à projeção, índices temporais.
- `analytics_admin.audit_log`: trilha append-only por empresa/ator/recurso/hash,
  sem copiar salários, CPF ou credenciais para logs.
- `dim` fica reservado; dimensões SCD2 e fatos granulares de ETL são lotes futuros.

Todas as tabelas possuem RLS habilitado e forçado, com USING/WITH CHECK por
`erp.analytics_company`. A transação configura o tenant via `set_config(..., true)`;
o pool não reutiliza essa configuração após commit/rollback. O repositório filtra
`company_id` explicitamente e impede troca de tenant na mesma sessão. FKs compostas
protegem referências entre tenants mesmo quando o SQL vem de outra integração.
Triggers bloqueiam UPDATE/DELETE/TRUNCATE de evidências, snapshots e audit.

O chamador abre a transação através de `AnalyticsDatabase.transaction(company_id)`.
Repositórios só fazem flush, sem commit/rollback. Evidência+audit e nova versão de
projeção+snapshot+audit são atômicos. Conflito retorna `ANALYTICS_CONFLICT` ou
`VERSION_CONFLICT`; o chamador reverte a transação inteira, sem retry cego.
Replay da mesma identidade/hash de evidência é no-op (um audit); hash diferente é
conflito. Correções usam outra identidade de evidência e nova versão de projeção.

## Leitura e semântica dos 16 KPIs

`AnalyticalEvidence` recebe apenas os contratos puros do Commit 237, normalizados
pelos owners; não consulta nem escreve infraestrutura dos outros módulos.
`AnalyticsReadService` injeta transação e autorização assíncrona obrigatórias.
O composition root deve passar `AnalyticsAuthorization.require_report` vinculado ao
SecurityContext autenticado. Consultas e projeções autorizam antes de retornar ou
persistir resultados. Leitura de financeiro/RH/margem continua exigindo MFA 3.
Repos são internos: não expor a evidência bruta em rota/DTO público.

Os motores existentes calculam as 16 definições da ADR 0210; variantes por canal
geram várias linhas por definição, sem duplicar totais. Consulta sem canal inclui
todos os domínios; filtro de canal retorna apenas os seis KPIs comerciais desse
canal, sem atribuir caixa/folha/produção da empresa ao marketplace.
Filtros de período devem estar dentro da cobertura, com o mesmo cutoff/moeda/fuso.
Posições de títulos/banco só são completas na data exata da evidência; uma posição
posterior não reconstitui saldo histórico. Para período parcial de competência,
folha/horas retornam lacunas explícitas, sem rateio. Recebíveis e encargos ausentes
continuam INCOMPLETE; fonte vazia só equivale a zero se explicitamente completa.
Somente posições e contratos autorizados podem alimentar a evidência: venda ou
NF-e não vira recebível/saldo recebido. Não existe estimativa especulativa de M13.

`calculate` não persiste; `project` cria snapshot com expected_version=0 ou avança
uma versão exata; `get` permite histórico; `list` usa janela, moeda, cutoff e
paginação determinística limitada a 100. Nenhum endpoint/UI/consumer novo neste lote.
O pipeline de ingestão Outbox/Inbox pós-commit permanece para o lote seguinte;
aqui os contratos já normalizados são a porta de alimentação controlada do read model.

## Homologação isolada

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_analytics_persistence
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_analytics_persistence.py
.\.venv\Scripts\python.exe -m ruff check erp tests migrations scripts
.\.venv\Scripts\python.exe -m alembic heads
.\.venv\Scripts\python.exe -m alembic -n analytics heads
```

Cada fixture analítica cria e remove apenas seu banco aleatório descartável; testes
de RLS usam role temporária sem bypass e a removem ao terminar. O runner global
também isola o banco OLTP e vhost RabbitMQ. Conformidade inclui comparação completa
ORM/PostgreSQL em ambos os bancos, round-trip Decimal/gaps, rollback de audit,
concorrência real, tenant-bound FKs e RLS, e reversibilidade das duas cadeias.

## Evidências do Commit 238 — 30/11/2026

- Suíte global: **3.629 aprovados**, zero falhas/erros/skips, em 982,03 segundos.
  Uma advertência preexistente de depreciação Starlette/AnyIO.
- **127 testes M21** na suíte global. Cobertura M21: **100% linhas e branches**
  (747/747 statements e 210/210 branches), incluindo domínio, aplicação e infraestrutura.
- Cobertura global combinada: **92,43%**; linhas **94,40%** (38.643/40.935);
  branches **83,81%** (7.863/9.382). Os relatórios distinguem essas três medidas.
- Mypy: zero inconsistências em **1.232 arquivos**. Ruff check aprovado;
  os 19 arquivos Python novos também passaram no format --check.
- Heads das duas cadeias: **0069**. Os ciclos reversíveis e a comparação completa
  ORM/PostgreSQL de ambos os bancos passaram, sem drift. As quatro tabelas analíticas
  possuem RLS habilitado/forçado; isolamento foi exercitado com role sem bypass.
- Concorrência real: quatro escritores disputaram a mesma versão; um avançou,
  três receberam VERSION_CONFLICT, sem duplicar snapshot ou audit. Falhas injetadas
  no audit comprovaram rollback de estado/evidência/projeção.
- O teste operacional também passou por execução direta do pytest, criando seu próprio
  banco descartável. Nenhum teste novo depende de autorização para fazer downgrade
  da base do operador; cada alvo destrutivo é criado e removido pela própria validação.
- A suíte utilizou bancos e vhost descartáveis próprios, com cleanup concluído.
  Nenhuma migration foi aplicada à base operacional do usuário.

Artefatos locais ignorados pelo Git: `test-results/commit-238-global.log`,
`test-results/commit-238-global.xml`, `test-results/commit-238-global-coverage.json`,
`test-results/commit-238-focused.log`, `test-results/commit-238-focused.xml`,
`test-results/commit-238-focused-coverage.json` e
`test-results/commit-238-operational-isolation.log`.

Este fechamento entrega persistência e agregação de contratos normalizados. Não
declara ingestão contínua de fontes operacionais, consumers, APIs ou telas de BI
homologados; esses componentes continuam nos próximos lotes do M21.
