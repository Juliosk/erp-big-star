# Commit 232 — encerramento técnico da extensão M20 / Folha e DP

## Escopo entregue

- Serviços de aplicação independentes de HTTP e ORM: configuração versionada,
  vínculo RH/MDM, classificação complementar de ponto, verbas variáveis, cálculo,
  submissão, revisão e fechamento independente.
- Vínculo explícito com CPF, parceiro EMPLOYEE, conta/PIX próprios e aprovação
  independente, conforme decisão autorizada. Validação estrutural bancária permanece
  separada dos futuros algoritmos de DV por instituição.
- Consumo idempotente de TimePeriodClosed, preservando eventos legados e o espelho
  imutável. Pendências não são convertidas em ausência de remuneração.
- Holerites congelados, declaração de histórico tributário, retenção de preparadores
  históricos, prevenção de duplicação mensal e bloqueio de fechamento após drift de
  versão RH/MDM/classificação.
- Estado + Audit + Outbox + resposta idempotente em uma única transação PostgreSQL.
  Publicação de PayrollPayableRequested e recebimento idempotente próprio no M12.
- APIs `/api/v1/payroll/*`, RBAC/MFA, ETag/If-Match, Error Contract e no-store.
- Cockpit `/ui/payroll/cockpit`, desktop/mobile, token somente em memória, navegação
  corporativa, revisão, detalhamento e acompanhamento do recibo de Tesouraria.
- Migration 0066, guards append-only, reversão em banco descartável e comparação
  completa ORM/PostgreSQL sem drift. Os testes não alteram a base operacional homologada.

## Evidências e métricas

Os relatórios reproduzíveis ficam em `test-results/` e não são dados produtivos.
Validação realizada em 29/11/2026, com PostgreSQL real, RabbitMQ real e Chromium.

| Indicador final | Resultado |
| --- | --- |
| Coleta atual consolidada, sem testes ausentes/ignorados | **3.084 aprovados; zero falhas** |
| Unitários, contratos e fronteiras reexecutados | **2.349 aprovados** |
| Suíte focada Payroll e contratos M12 | **259 aprovados**, além do ciclo de schema |
| Cobertura global medida na auditoria, com branches | **92,12%** |
| Cobertura Payroll, com branches | **96,68%** |
| Linhas Payroll | 2.057 / 2.105 (**97,72%**) |
| Branches Payroll | 477 / 516 (**92,44%**) |
| Domínio puro Payroll | **100%**: 575 linhas e 198 branches |
| Mypy global | **zero erros em 1.136 arquivos** |
| Ruff global / diff whitespace | **aprovados** |
| Alembic e comparação completa de ORM | **0066**, sem drift; reversão comprovada |

A auditoria global inicial executou 3.006 casos: 3.004 passaram e duas expectativas
de testes foram corrigidas (conjunto de papéis MDM e vhost explícito na fixture de URL
Celery). Todos os unitários foram reexecutados; a URL também foi revalidada dentro
do vhost isolado. Os cenários adicionais foram executados na suíte focada. O manifesto
`commit-232-audit.json` compara os relatórios JUnit com **cada nodeid da coleta atual**:
3.084 casos possuem evidência de aprovação, sem dupla contagem. O consolidado é
`commit-232-consolidated.xml`. Não se apresenta a primeira execução como integralmente
verde nem se somam testes repetidos. A cobertura global de 92,12% é da execução ampla;
a cobertura focada posterior é apresentada separadamente.

| Verificação | Evidência |
| --- | --- |
| PostgreSQL 0066 → 0065 → 0066 | test_payroll_operations_schema.py |
| Fluxo RH → Folha → M12, rollback e SoD | test_payroll_operations.py |
| RBAC/MFA, idempotência e anti-enumeração | test_payroll_api.py |
| RabbitMQ, Inbox, replay e DLQ reais | test_payroll_messaging.py |
| Chromium desktop/mobile, SoD e isolamento | test_payroll_browser.py |
| Conformidade operacional | test_runbook.py e payroll-runbook.md |
| Cobertura Payroll com branches | commit-232-payroll-coverage.json |
| Auditoria global e revalidações | commit-232-global.xml / commit-232-unit.xml / commit-232-focused.xml / commit-232-vhost-regression.xml |
| Coleta consolidada | commit-232-collection.log / commit-232-audit.json / commit-232-consolidated.xml |
| Capturas visuais revisadas | commit-232-browser/payroll-desktop.png e payroll-mobile.png |

## Fronteiras de prontidão

O encerramento refere-se ao slice regular mensal da extensão M20; M21 permanece BI.
Solicitação recebida no M12 fica PENDING_APPROVAL. Não há transferência bancária,
liquidação salarial, emissão de guia ou envio a eSocial nesta entrega. O legado de
compras/matching não é fabricado para encaixar salários em uma origem financeira errada.

Evoluções dependem de homologação específica da DP: férias, 13º, rescisões,
convenções coletivas adicionais, múltiplos vínculos consultados automaticamente,
obrigações acessórias e execução bancária salarial. O protocolo de execução deve
preservar preparadores excluídos, aprovação independente e confirmação bancária para PAID.

## Operação e recuperação

Consultar [payroll-runbook.md](payroll-runbook.md). Aplicar a 0066 no ambiente local
somente após backup, iniciar o worker de Payroll e o publicador Outbox, conceder os
papéis corporativos e conferir uma competência com preparador e aprovador distintos.
Erros não autorizam edição direta de holerite, exclusão de Inbox ou remoção de volumes.
Fechamento em produção e aceitação funcional final pertencem ao responsável da DP.

**Resultado:** slice regular mensal da extensão M20/Payroll tecnicamente concluído e
entregue para homologação local. Migration 0066 validada em bases descartáveis; a base
operacional permanece preservada para aplicação controlada pelo responsável.
