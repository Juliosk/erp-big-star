# Abstração de dialeto — operação e homologação

Commit 233 / ADR 0205. PostgreSQL é o primário e SQL Server / Firebird são fontes
de compatibilidade controladas. Este commit entrega código e testes antes da
configuração dos bancos: não muda `.env`, usuários, permissões, arquivos FDB ou dados.

## Seleção no servidor

`DATABASE_DIALECT=postgresql` permanece o valor operacional. São reconhecidos
`postgresql`, `mssql` e `firebird`; SQLite, aliases implícitos e nomes desconhecidos
são rejeitados. Configurar mssql/firebird como primário falha de forma explícita.
Não há failover de PostgreSQL para outro motor.

O exemplo de ambiente contém:

```text
DATABASE_DIALECT=postgresql
COMPATIBILITY_DATABASE_ENABLED=false
COMPATIBILITY_DATABASE_DIALECT=mssql
COMPATIBILITY_DATABASE_HOST=
COMPATIBILITY_DATABASE_NAME=
COMPATIBILITY_DATABASE_USER=
COMPATIBILITY_DATABASE_PASSWORD=
COMPATIBILITY_DATABASE_TIMEOUT=5
COMPATIBILITY_DATABASE_TIMEZONE=UTC
```

Antes de habilitar, identificar o engine, versão, ODS quando Firebird, codificação,
timezone real da fonte e de/para de empresa. Definir allowlist de tabelas/views e
colunas. O campo company_id precisa representar explicitamente o UUID canônico do
ERP; uma coluna de empresa numérica legada não é convertida automaticamente.
O application service deve validar RBAC e escopo antes de chamar o adapter.

Porta opcional: `COMPATIBILITY_DATABASE_PORT` (1433 SQL Server; 3050 Firebird).
SQL Server usa `COMPATIBILITY_MSSQL_DRIVER`, ODBC Driver 17 ou 18 for SQL Server.
Firebird aceita `COMPATIBILITY_FIREBIRD_CLIENT_LIBRARY`, caminho do cliente nativo.
Credenciais permanecem no ambiente/secret store, nunca no código, URL de navegador
ou log. A URL SQLAlchemy usa `URL.create` e deve ser exibida com `hide_password=True`.

## Instalação futura dos extras

```text
uv sync --extra compat-mssql --frozen
uv sync --extra compat-firebird --frozen
```

Para validar os dois adapters na mesma instalação de testes, usar
`uv sync --extra compat-mssql --extra compat-firebird --frozen`.

Extras opcionais: pyodbc 5.5.0, sqlalchemy-firebird 2.2.0 e firebird-driver 2.1.2.
O backend principal não importa esses drivers. ODBC/fbclient compatíveis precisam ser
instalados pelo administrador. A construção de engine não prova conexão com servidor.
Firebird 2.5 exige bridge legado específico: o driver selecionado é para Firebird 3+.

## Sessões e leitura controlada

O primário e Alembic compartilham a ConnectionFactory e sessões PostgreSQL em UTC.
Os repositórios não passam a decidir o dialeto ou controlar transações internamente.
O adapter externo exige `CompatibilityTable` com campos tipados, chave de ordenação,
nome físico e coluna de tenant. Somente a allowlist do servidor é aceita.
Paginação: 1–100 linhas, offset não negativo, ordenação explícita e filtro obrigatório
de empresa. Linhas com identidade de empresa inválida/estranha são rejeitadas.
Resultados são imutáveis; não há API de SQL livre, reflection ou execução de DDL.

Firebird não tem schemas: mapear, por exemplo, `SALES_CUSTOMER_VIEW` explicitamente.
Não transformar `sales.customer` em `customer` por remoção automática do prefixo.
Os identificadores do perfil comum Firebird têm até 31 caracteres.

SQL Server usa Encrypt=yes e TrustServerCertificate=no. Exigir certificado válido.
ApplicationIntent=ReadOnly não concede nem restringe permissões: fornecer login
com SELECT apenas nas views autorizadas. Não usar uma conta administrativa.
Firebird configura TPB READ ONLY / READ COMMITTED no driver, com timeout de lock.
O timeout de SQL Server cobre conexão/consulta e lock; no Firebird este campo
configura lock timeout, não um limite geral de execução de toda consulta.

As leituras externas são síncronas na infraestrutura; `read_async` utiliza thread
para não bloquear o event loop. Cancelar a coroutine não garante cancelamento de
uma consulta já em execução no cliente nativo. Finalizar leituras antes de dispose.

## Decimal, calendário e timezone

- Decimal: aceitar Decimal, inteiro ou texto decimal exato; rejeitar float/bool,
  valores não finitos, overflow e perda de casas. Nunca arredondar silenciosamente.
- Data civil: exigir `date`, sem inferir calendário a partir de timestamp/texto.
- Timestamp com offset: converter para UTC mantendo o instante.
- Timestamp sem offset: usar o timezone explícito da fonte; bloquear horários
  inexistentes ou ambíguos de DST. Não adivinhar pelo timezone do Windows/servidor.
- Datas/horas são normalizadas na fronteira de infraestrutura, sem alterar os VOs
  puros nem migrar tipos ORM existentes. O perfil comum declara NUMERIC(18, escala).

## Catálogo de falhas

| Categoria normalizada | Conduta |
| --- | --- |
| UNIQUE_CONSTRAINT | Corrigir duplicidade; não repetir sem alterar a causa |
| FOREIGN_KEY_CONSTRAINT / CHECK_CONSTRAINT / NOT_NULL_CONSTRAINT | Rever integridade e mapeamento |
| INTEGRITY_CONSTRAINT | Diagnóstico genérico, como SQL Server 547; não inferir unique |
| VERSION_CONFLICT | Recarregar e conferir versão; nunca sobrescrever automaticamente |
| SERIALIZATION_CONFLICT / DEADLOCK / LOCK_TIMEOUT | Reavaliar repetição do caso de uso idempotente completo |
| DATABASE_UNAVAILABLE | Conferir serviço, rede, TLS e cliente nativo |
| DATABASE_ERROR | Investigar o diagnóstico restrito; nenhuma inferência de duplicidade |

O tradutor lê SQLSTATE/código nativo e não texto de negócio. Distingue os códigos
23505, 2601/2627 e GDS 335544349/335544665 para unicidade. Conflitos de serialização,
deadlock e locks são transitórios; o adapter **não aplica retry automático** nem
commit/rollback a operações dos repositórios. As exceções específicas dos domínios
continuam sendo mapeadas pelos respectivos owners, com Error Contract preservado.

## Testes e recuperação

```text
python -m pytest --import-mode=importlib tests/unit/platform/database -q
python -m scripts.check_database_compatibility
python -m mypy erp tests migrations
python -m ruff check erp tests migrations
uv lock --check
```

O runner global reaproveita a infraestrutura segura existente: bancos exclusivos
`erp_payroll_232_<uuid>`, vhost RabbitMQ descartável e isolamento por teste destrutivo
de migration. Ele grava evidências do Commit 233 sem sobrescrever os relatórios 232.
Não usar factory reset, prune de volumes ou apagar bases operacionais.

A primeira homologação real de fonte externa deve testar conexão, permissões de
somente leitura, filtros tenant, Unicode, Decimal, calendário/timezone, paginação e
limites, códigos de erro reais e encerramento de sessão. Escrita externa, migrations
multi-engine, execução bancária e transação distribuída estão fora desta entrega.
Em falha, desabilitar a compatibilidade e manter PostgreSQL operacional; nenhuma
compensação de dados é necessária porque este adapter externo não faz escrita.

## Resultado da validação — 29/11/2026

| Gate | Resultado |
| --- | --- |
| Suíte global, incluindo integração e Chromium | **3.198 aprovados**, zero falhas e zero skips |
| Cobertura global com branches | **92,21%** |
| Suíte focada de dialetos + PostgreSQL real | **116 aprovados** |
| Cobertura focada da infraestrutura de banco | **97,73%** com branches |
| Mypy, incluindo o novo runner | **zero erros em 1.147 arquivos** |
| Ruff | **aprovado** |
| uv.lock | **verificado**, extras fixados e instalados no ambiente de teste |
| Alembic / ORM | **0066**, sem drift; ciclo reversível validado em base descartável |
| Domínio e application services | **nenhum arquivo alterado** |
| Bases operacionais / configuração de bancos externos | **preservadas** |

Evidências locais: `test-results/commit-233-global.xml`,
`commit-233-global-coverage.json`, `commit-233-focused.xml` e
`commit-233-dialect-coverage.json`. A execução global foi integral e única na revisão
final do código; a suíte focada mede a nova infraestrutura separadamente.
Há apenas o aviso de depreciação preexistente do Starlette/AnyIO.

SQL Server e Firebird: foram validados configuração, construção de engine, compilação
real dos dialetos, TPB/normalização e cenários de diagnóstico. Não houve conexão a
servidores desses dois motores. Essa homologação, assim como os clientes nativos e
permissões de leitura reais, pertence à próxima etapa de configuração autorizada.
