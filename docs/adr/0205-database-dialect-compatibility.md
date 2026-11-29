# ADR 0205 — PostgreSQL principal e compatibilidade controlada SQL Server / Firebird

Status: decisão autorizada pelo responsável do projeto; implementação do Commit 233.

## Contexto

As Etapas 1, 2 e 8 e o README de governança estabelecem PostgreSQL OLTP, schemas por
domínio, valores Decimal, auditoria e Outbox na mesma transação. A Etapa 1 excluía
Firebird da nova arquitetura. A nova decisão do responsável permite SQL Server e
Firebird **como camada de compatibilidade controlada**, preservando PostgreSQL como
fonte transacional. Este adendo não converte os 66 passos de Alembic em migrations
portáteis nem substitui os bancos por uma flag.

## Decisão

1. `DATABASE_DIALECT=postgresql` seleciona o primário. `Database`, application services,
   workers e Alembic usam a mesma `ConnectionFactory`. Outro dialeto no primário é
   rejeitado antes de abrir conexão ou executar migration.
2. `COMPATIBILITY_DATABASE_*` seleciona o adapter externo `mssql` ou `firebird`.
   É desabilitado por padrão, possui credenciais separadas e não é fallback do OLTP.
3. `DialectProfile` declara schemas, JSONB, timezone e limites de identificadores.
   O Firebird recebe **nome físico explícito e não qualificado**. Não remover schema
   de um nome lógico, pois isso confundiria entidades de bounded contexts diferentes.
4. A primeira interface externa oferece somente leitura paginada de tabelas/views
   presentes na allowlist do servidor. Cada mapeamento declara colunas, tipos, chave
   de ordenação e coluna de `company_id` como texto UUID canônico do ERP. Filtro de
   empresa é adicionado pelo adapter e conferido novamente no resultado.
5. A autorização corporativa deve preceder a chamada pelo application service dono
   da integração. Não há endpoint genérico de SQL, credenciais, reflection ou DDL.
   Fontes legadas sem tenant exigem view/de-para auditado; não inferir empresa pela URL.
6. Operações de escrita externa ou uso de um backend alternativo como primário exigem
   novo slice, adapter e homologação. Não há transação distribuída entre os motores.

## Drivers e normalização

| Papel | Dialeto SQLAlchemy | Dependências |
| --- | --- | --- |
| Primário assíncrono | postgresql+asyncpg | baseline existente |
| Compatibilidade SQL Server | mssql+pyodbc | extra compat-mssql; ODBC 17/18 nativo |
| Compatibilidade Firebird | firebird+firebird | extra compat-firebird; fbclient nativo |

Os drivers síncronos externos executam em thread na entrada `read_async`, com pool
compartilhado inicializado sob lock. Eles não são conectados pelo startup padrão.
Os extras Python são fixados e registrados no uv.lock; clientes nativos não são
instalados nem reconfigurados por este commit.

PostgreSQL inicia conexões em UTC. SQL Server normaliza idioma, DATEFORMAT ymd,
DATEFIRST, XACT_ABORT e timeout; TLS é obrigatório, com validação do certificado.
ApplicationIntent=ReadOnly é preferência de roteamento, **não autorização**:
o administrador precisa fornecer usuário com SELECT somente nas views autorizadas.
Firebird usa TPB nativo READ ONLY / READ COMMITTED, com timeout de lock.

Valores monetários/quantidades mantêm Decimal exato; floats, overflow e arredondamento
implícito são rejeitados. Data civil permanece `date`, sem deslocamento de fuso.
Timestamp com offset é convertido para UTC. Timestamp legado sem offset exige o
timezone da fonte explicitamente configurado; horários ambíguos ou inexistentes de
transição de DST são bloqueados. O limite numérico comum é NUMERIC(18, escala declarada).

## Erros e concorrência

Um tradutor central interpreta SQLSTATE, números nativos ODBC e códigos GDS.
Os repositórios mantêm seus contratos de exceção de domínio e reutilizam a classificação
central em vez de reconhecer somente asyncpg. Unique, FK, CHECK, NOT NULL, versão,
serialização, deadlock, lock timeout e indisponibilidade ficam distinguíveis.
O código SQL Server 547 permanece integridade genérica: sem diagnóstico inequívoco,
não adivinhar FK versus CHECK e nunca tratá-lo como duplicidade.

`StaleDataError` indica VERSION_CONFLICT; CAS por versão continua nas implementações
dos repositórios. Falhas transitórias são sinalizadas como retryable, mas **nenhuma
transação é repetida automaticamente**. Repetir somente o caso de uso completo e
idempotente. Commit/rollback continuam no transaction boundary da aplicação.
As mensagens normalizadas não carregam SQL, senha ou dados da linha original.

## Limites e consequências

- PostgreSQL: migrations, JSONB, `ON CONFLICT`, advisory locks, Outbox/Inbox, triggers
  append-only e `FOR UPDATE SKIP LOCKED` mantêm sua implementação homologada.
- SQL Server: não recebe migrations do ERP; locking, MERGE/OUTPUT, rowversion e
  armazenamento JSON não equivalem automaticamente ao PostgreSQL. Seletores paginados
  exigem ordenação; perfil inicial considera SQL Server 2012+ e cliente ODBC homologado.
- Firebird: perfil de leitura comum Firebird 3+; 31 caracteres por identificador,
  sem schemas nativos, sem JSONB e sem presumir timezone nativo. O driver atual tem
  alvo Firebird 3+. **Firebird 2.5 não está homologado**: requer bridge/driver legado
  separado e testes no engine/ODS efetivo. Não sugerir troca destrutiva do arquivo FDB.
- O empacotamento/compilação dos dialetos e a normalização são testados sem bancos
  externos. PostgreSQL é testado com engine real. A homologação de SQL Server e
  Firebird reais fica para a fase de configuração, com fontes e credenciais aprovadas.

## Evidência e fontes

Ver `docs/database-compatibility-runbook.md` para configuração futura, diagnóstico e gates.
Não há alteração de schema; Alembic permanece em 0066.

Fontes primárias consultadas em 29/11/2026:

- [SQLAlchemy — Microsoft SQL Server / pyodbc](https://docs.sqlalchemy.org/en/20/dialects/mssql.html)
- [SQLAlchemy — tipos Numeric e DateTime](https://docs.sqlalchemy.org/en/20/core/type_basics.html)
- [sqlalchemy-firebird — driver e versões suportadas](https://github.com/fdcastel/sqlalchemy-firebird)
- [firebird-driver — TPB e transações READ ONLY](https://firebird-driver.readthedocs.io/usage-guide/transactions/)
- [Firebird — códigos SQLCODE/GDS](https://www.firebirdsql.org/file/documentation/chunk/en/refdocs/fblangref30/fblangref30-appx02-sqlcodes.html)
