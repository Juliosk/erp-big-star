# M21 — Fechamento técnico do slice executivo (Commit 239)

## Entrega

Domínio determinístico com 16 KPIs, read model PostgreSQL separado do OLTP, sete tabelas
tenant-bound com RLS, snapshots/audit imutáveis, Inbox e refresh durável, APIs protegidas
e cockpit responsivo. Referências: ADRs 0209–0211 e `analytics-runbook.md`.

Head operacional **0069**; head analítico **0070**. Não foi aplicada migration na base
operacional do usuário. O código não cria dependência síncrona de negócio com o BI.

## Evidências

Validação concluída em **30/11/2026**, usando exclusivamente bancos/vhost descartáveis:

| Verificação | Resultado observado |
|---|---|
| Suíte global | **3.650 aprovados**, zero falhas, erros ou skips; 996,49 segundos |
| M21 na suíte global | **146 testes aprovados**, incluindo PostgreSQL, RabbitMQ e Chromium |
| Cobertura M21 | **100% de linhas e branches**: 1.044/1.044 statements, 254/254 branches |
| Cobertura global combinada com branches | **92,41%** |
| Cobertura global de linhas | 94,37%: 39.122/41.457 statements |
| Cobertura global de branches | 83,82%: 7.939/9.472 branches |
| Mypy | Sem erros em **1.252 arquivos** |
| Ruff | Todos os checks aprovados em `erp tests migrations scripts` |
| Cadeias Alembic | Operacional **0069**; analítica independente **0070** |

O E2E executou Chromium real em desktop/mobile, controle RBAC/MFA, troca de empresa,
ausência de token em Web Storage/cookies e navegação entre revisões 2 e 1 do snapshot.
As integrações verificaram RLS, ausência de drift ORM/PostgreSQL, reversões analíticas
0070 ↔ 0069 e 0069 ↔ 0068, fluxo Outbox/RabbitMQ/Inbox, replay, concorrência,
SKIP LOCKED, rollback injetado e escrita bloqueada na conexão READ ONLY dos owners.
O runner terminou com exit code 0 e removeu somente os recursos descartáveis próprios.
Houve um aviso conhecido de depreciação da integração Starlette/AnyIO, sem falha de teste.

Artefatos locais em `test-results/`: `commit-239-global.log`,
`commit-239-global.xml`, `commit-239-global-coverage.json`,
`commit-239-focused.log`, `commit-239-focused.xml`,
`commit-239-focused-coverage.json` e `commit-239-browser-final.log`.
Screenshots sintéticos: `commit-239-browser/analytics-desktop.png` e
`commit-239-browser/analytics-mobile.png`. Artefatos não contêm dados do operador.

## Limites de prontidão

Fechamento técnico das capacidades solicitadas; homologação de negócio pertence ao usuário.
Não declara completude de receita sem vínculo fiscal-pedido, devoluções/custos sem export
autoritativo, recebíveis ausentes ou encargos patronais não apurados pelos owners.
Essas situações permanecem explicitamente INCOMPLETE, com null e motivo no cockpit.
Não estima dados, não corrige OLTP nem regrava snapshots para esconder divergências.
Não inclui gestão corporativa de metas/budgets, alertas avançados ou catálogo arbitrário
de métricas fora das 16 definições deste slice.
