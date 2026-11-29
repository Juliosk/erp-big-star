# Payroll / DP — extensão do M20/RH

Commit 231: Migration 0065, nove tabelas PostgreSQL, revisões de definições append-only, repositórios tenant-bound, holerites imutáveis e Inbox idempotente para `TimePeriodClosed` enriquecido. Detalhamento do contrato, schema e operação em [Payroll persistence](../../../docs/payroll-persistence.md). As evidências abaixo registram a fundação histórica do Commit 230.

Commit 230: fundação pura, sem banco, HTTP, transmissão eSocial ou execução financeira. M21 continua Analytics/BI.

Estrutura:

- `domain/values.py`, `inputs.py`, `rubrics.py`: dinheiro exato, snapshots e catálogo versionado.
- `domain/taxes.py`, `tables_2026.py`: INSS, IRRF e FGTS com vigência explícita.
- `domain/engine.py`, `pay_stub.py`: cálculo determinístico e holerite imutável.
- `domain/batch.py`: fechamento maker/checker e instrução pura de pagamento.
- `contracts.py`: contratos públicos para adaptadores futuros.
- `application/permissions.py`: RBAC/MFA pelo M1, sem infraestrutura privada.

Decisões e fontes oficiais: [ADR 0203](../../../docs/adr/0203-payroll-domain-and-statutory-tables.md) e [ADR 0204](../../../docs/adr/0204-payroll-closure-sod-and-treasury-contracts.md).

`TimePeriodClosed` requer enriquecimento autorizado; `bank_seconds` não é salário extra. Dados de exemplo dos testes não constituem integração efetiva com RH/M12. A tabela 2026 não é extrapolada para 2027. O cálculo cobre mensalista urbano e as políticas explicitadas nas ADRs, sujeito à validação de DP para operação.

Verificação do slice: `python -m pytest --import-mode=importlib tests/unit/modules/payroll --cov=erp.modules.payroll --cov-branch --cov-fail-under=100 -q`. Verificações amplas: `python -m pytest --import-mode=importlib tests/unit -q`, `python -m mypy erp tests migrations` e `python -m ruff check .`. Métricas efetivamente executadas constam na entrega do commit; suíte PostgreSQL/Chromium não é evidência deste slice puro.

Evidência do Commit 230 em 2026-11-29:

- 129 testes focados aprovados; pacote Payroll com 587/587 linhas executáveis e 196/196 branches cobertos, sem exclusões. Domínio puro: 561/561 linhas e 196/196 branches (100%).
- Regressão unitária/arquitetural do ERP: 2.214 testes aprovados. Aviso preexistente de depreciação de `anyio.abc.BlockingPortal` em Starlette, sem falhas.
- Mypy: nenhum erro em 1.080 arquivos. Ruff global aprovado. Nenhuma dependência nova.
- Nenhuma migration criada ou executada, nem mudança no ORM ou na aplicação Web. Não se reivindica execução da suíte global PostgreSQL/Chromium nesta entrega de domínio.

Relatório local reproduzível de cobertura: `test-results/commit-230-payroll-coverage.json` (artefato de execução, não versionado).
