# Encerramento técnico — M20 RH e Controle de Ponto

## Escopo e decisão de encerramento

Este relatório consolida os Commits 222–226: domínio puro de colaboradores,
escalas, marcações imutáveis, apuração urbana, banco de horas e fechamento mensal;
persistência PostgreSQL tenant-bound; adaptadores AFD/iDClass/Push; serviços
transacionais; APIs e cockpit responsivo. O Commit 225 foi homologado pelo
usuário com 2.548 testes globais e 97,14% de cobertura no RH.

O Commit 226 acrescenta conformidade documental executável e auditoria global.
Não altera schema, regras de domínio, rotas, permissões ou envelopes de eventos.
**Decisão em 28/11/2026: encerramento técnico aprovado pelos gates desta entrega,
no escopo dos Commits 222–226.**
O encerramento técnico deste slice não é homologação de equipamento ou de toda
a obrigação legal de ponto. Folha, férias, benefícios, AEJ e regimes especiais
permanecem fora do slice; os gates de piloto estão detalhados abaixo.

## Matriz de evidências

| Gate | Evidência reproduzível | Critério |
| --- | --- | --- |
| Operação | [Runbook de RH](hr-runbook.md) | Rotina, integração REP, regras implementadas, contingência e recuperação |
| Conformidade | [Testes do runbook](../tests/unit/test_hr_runbook_compliance.py) | Rotas/RBAC/erros/ocorrências comparados ao código e exemplos executados pelo calculador público |
| Domínio puro | [Testes de domínio](../tests/unit/modules/hr/domain/) | Invariantes, tolerância, hora noturna, imutabilidade e SoD |
| Fronteiras | [Testes arquiteturais](../tests/unit/test_architecture_boundaries.py) | Domínio sem frameworks e aplicação sem adaptadores |
| Repositórios | [Integração PostgreSQL](../tests/integration/test_hr_repository.py) | Tenant, concorrência, deduplicação e restrições de imutabilidade |
| Aplicação | [Serviços e atomicidade](../tests/integration/test_hr_application.py) | AFD/Control iD, fontes alteradas, banco, SoD e rollback Audit/Outbox |
| HTTP | [APIs protegidas](../tests/integration/test_hr_api.py) | RBAC, anti-enumeração, limites, replay, ETag e no-store |
| Web | [Chromium real](../tests/integration/test_hr_browser.py) | Desktop/mobile, ausência de Web Storage, SoD e fechamento independente |
| Schema | [Migrações de RH](../tests/integration/test_hr_schema.py) | Ciclo 0063 → 0062 → 0063, FKs e preservação da fundação |
| ORM global | [Comparação completa](../tests/integration/test_triple_track_schema.py) | `compare_metadata`, tipos e defaults de todos os schemas, sem drift |

## Auditoria de schema e transações

Migration 0063 é a head deste encerramento, sem nova migration no Commit 226.
O ciclo `0063 → 0062 → 0063` remove/recria as quatro tabelas de suporte da
apuração e preserva colaboradores, escalas, marcações e espelhos da fundação.
O teste reforçado conserva também um colaborador e suas batidas sintéticas
durante ambas as revisões, conferindo os fatos persistidos.

A reversão descarta os dados das tabelas removidas: deve ocorrer apenas na base
isolada de auditoria. A comparação global ORM/PostgreSQL usa `include_schemas`,
`compare_type` e `compare_server_default`; não se limita ao schema `hr` ou ao
`alembic check` padrão. Os testes específicos verificam triggers e imutabilidade.
Os mapeamentos da composição da API são carregados explicitamente antes da
comparação, inclusive quando o teste de reversão é executado isoladamente.

A unidade de trabalho continua sendo a autoridade transacional: fechamento,
banco de horas, Audit e Outbox `TimePeriodClosed` têm commit ou rollback juntos.
O ator vem da identidade autenticada. Preparador e autores de ajustes não podem
fechar a competência; nova versão das fontes exige reapuração. Banco físico e
duração noturna equivalente permanecem distintos.

## Reprodução da auditoria

Base dedicada desta entrega: `erp_audit_226`. Não execute downgrade na base
operacional. Os comandos abaixo usam somente essa base e os serviços locais já
homologados; preserve as credenciais seguras existentes e os volumes Docker.

```powershell
$env:POSTGRES_DB = 'erp_audit_226'
if ($env:POSTGRES_DB -ne 'erp_audit_226') { throw 'Base de auditoria incorreta' }
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/integration/test_hr_schema.py::test_migration_0063_is_reversible_and_preserves_the_attendance_foundation tests/integration/test_triple_track_schema.py::test_migration_head_matches_erp_orm_across_schemas -q
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy erp tests migrations
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib --cov=erp --cov-branch --cov-report=json:test-results/commit-226-global-coverage.json --cov-report=xml:test-results/commit-226-global-coverage.xml --junitxml=test-results/commit-226-global-junit.xml -q
```

A base precisa existir previamente. Execute a suíte de migrações em sequência;
não a execute em paralelo com aplicações ou consumidores ligados à mesma base.
O `finally` dos testes restaura o head. O restante da auditoria é leitura ou
operações com dados sintéticos. Capturas Chromium são recriadas em
`test-results/hr-cockpit-desktop.png` e `test-results/hr-cockpit-mobile.png`.

## Resultados do Commit 226

Execução concluída em **28/11/2026**, na base isolada **`erp_audit_226`**.
Os resultados abaixo pertencem a esta execução, após as alterações do Commit 226.

| Verificação | Resultado |
| --- | --- |
| Suíte global | **2.565 testes aprovados**, incluindo integrações PostgreSQL/mensageria e Chromium desktop/mobile; zero falhas, erros ou testes ignorados no JUnit |
| Tempo da suíte | **754,79 segundos** (12min34s, relatório do Pytest) |
| Conformidade do runbook | **17 testes aprovados**, com quatro exemplos executáveis de apuração |
| Gate focado documental/schema | **19 testes aprovados**: conformidade, reversão 0063 e comparação global |
| Cobertura Python global | **92,13%** combinando linhas e branches; **94,47%** de linhas e **81,74%** de branches separadamente |
| Cobertura Python do RH | **97,14%** combinada; 1.439/1.465 linhas e 328/354 branches cobertos |
| Domínio puro de RH | **100% de linhas e branches**: 266/266 linhas e 92/92 branches |
| Mypy global | **1.020 arquivos**, zero erros em `erp tests migrations` |
| Ruff lint global | `ruff check .` aprovado |
| Formatação do Commit 226 | `ruff format --check` aprovado nos dois arquivos Python alterados |
| Migration | **0063 (head)**; ciclo **0063 → 0062 → 0063** aprovado com preservação das batidas-base |
| ORM/PostgreSQL | **139 tabelas em 16 schemas**, oito tabelas de RH; `compare_metadata` completo sem drift |
| CLI Alembic | `alembic current` confirma head; `alembic check` não detecta novas operações |

Artefatos desta execução, gerados ao executar o comando da seção de reprodução:

- `test-results/commit-226-global-junit.xml` — contagem e resultado de cada teste.
- `test-results/commit-226-global-coverage.json` — contadores de linhas e branches.
- `test-results/commit-226-global-coverage.xml` — relatório de cobertura para CI.
- `test-results/hr-cockpit-desktop.png` e `test-results/hr-cockpit-mobile.png`
  — capturas sintéticas recriadas pelo Chromium.

O único aviso é a depreciação preexistente de `anyio.abc.BlockingPortal` no
`TestClient` do Starlette. Não houve alteração de dependências ou formatação em
massa neste fechamento. Os anexos preexistentes permaneceram fora do commit.

Os gates técnicos do M20 previstos nos Commits 222–226 estão concluídos. O
piloto com equipamento real continua condicionado aos dois gates abaixo, sem
reclassificá-los como aprovados a partir dos testes simulados.

## Prontidão e pendências

| Gate | Estado | Responsável e aceite |
| --- | --- | --- |
| HR-PILOT-001 — Equipamento real | PENDENTE | Integração/RH: testar modelo, firmware, AFD de origem, de/para, NSRs, horários, replay e interrupção/retomada |
| HR-PILOT-002 — Assinatura P7S | PENDENTE | Integração/Segurança: implementar verificação criptográfica e evidenciar cadeia e casos válidos/inválidos; estado atual `NOT_PERFORMED` |
| HR-EVOLUTION-001 — AEJ | FORA DO SLICE | RH/Produto: exportação legal e homologação próprias |
| HR-EVOLUTION-002 — Folha, férias, benefícios e regimes especiais | FORA DO SLICE | RH/Produto: contratos e regras posteriores |

Control iD é validado por transporte simulado; o fluxo de navegador usa Chromium
real, APIs reais e PostgreSQL real com dados sintéticos. Mocks não aprovam os
gates HR-PILOT-001 e HR-PILOT-002. Esses limites permanecem explícitos no
[runbook](hr-runbook.md), mesmo após o encerramento técnico do módulo.
