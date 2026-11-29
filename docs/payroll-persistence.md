# Payroll / DP — persistência e contrato de ponto (Commit 231)

Payroll continua extensão do **M20/RH**; **M21 Analytics/BI** permanece reservado. As decisões do Commit 230 nas ADRs 0203/0204 continuam válidas; este documento registra sua evolução para PostgreSQL, sem criar APIs de Folha, geração automática de lotes ou transmissão eSocial.

## Modelo de persistência — Migration 0065

Todas as PKs começam por `company_id UUID`; FKs de entidades próprias repetem `company_id`, impedindo referência a outra empresa. Não há FK para tabelas privadas de RH/MDM/M12. A FK corporativa pública permanece em `admin.company`.

| Tabela no schema `payroll` | Chave e conteúdo | Concorrência e retenção |
| --- | --- | --- |
| `tax_rule_set` | `(company_id,id,version)`; vigência, conjunto coerente INSS/IRRF/FGTS, snapshot JSONB exato, SHA-256, autor/data | Revisões append-only; `save(expected_version)` insere versão seguinte e traduz disputa de versão |
| `rubric_catalog` | `(company_id,id,version)`; vigência, catálogo completo e hash | Mesma política; versão do domínio coincide com a revisão persistida |
| `rubric` | `(company_id,catalog_id,catalog_version,code)`; natureza e incidências congeladas | FK composta para o catálogo; append-only |
| `variable_event` | `(company_id,id)`; empregado, competência, rubrica/versão, snapshot e `version` | CRUD de eventos não consumidos, CAS por versão; não muda empregado/competência |
| `pay_stub` | `(company_id,id)`; empregado, competência, pagamento, versões de regras/catálogo, fingerprint e holerite completo | Imutável desde a criação; recálculo gera nova identidade, não sobrescreve evidência |
| `stub_variable` | `(company_id,stub_id,event_id)`; versão exata do evento variável utilizado | FK composta também por versão; impede excluir/alterar evento já incorporado ao holerite |
| `payroll_batch` | `(company_id,id)`; competência, estado, autores acumulados, fechador e `version` | Controle otimista + lock de raiz; SoD e transições reforçadas no PostgreSQL |
| `batch_stub` | `(company_id,batch_id,employee_id)`; holerite, competência e posição | FKs compostas vinculam empresa/competência/empregado; um holerite não integra dois lotes; membros congelados na submissão |
| `time_period_inbox` | `(company_id,event_id)`; período, empregado, competência, versão de origem, readiness, payload e hash | Unicidade adicional `(company_id,period_id,source_version)`; recepção append-only e detecção de conflito |

Os JSONBs usam codec tipado com allowlist fechada: Decimal como texto, UUID/data explícitos, enums e coleções imutáveis. Não há pickle, imports dinâmicos ou conversão monetária para float. O mapeamento revalida os agregados e rejeita divergências de hash, escopo ou revisão. Os snapshots guardam todos os dados tributários usados; alterar regras vigentes não recalcula holerites históricos.

As vigências de INSS por competência e IRRF por data de pagamento permanecem independentes dentro do snapshot. `valid_from/valid_until` de `tax_rule_set` são apenas um envelope de indexação que abrange ambas, não uma nova autorização de vigência. Não exigimos interseção: competência dezembro paga em janeiro pode precisar de conjuntos de anos distintos. O motor continua exigindo que cada tabela cubra sua própria data; o teste de persistência entre anos usa uma tabela sintética explicitamente identificada e não fornece uma tabela legal de 2027.

Índices atendem vigência de definições, empregado/competência de holerites/eventos/Inbox e competência/status dos lotes. Triggers bloqueiam UPDATE/DELETE/TRUNCATE das evidências e impedem alteração/exclusão de lote fechado ou alteração de membros após submissão. Exclusão de rascunho remove seus vínculos e preserva os holerites. Exclusão de definição histórica não faz parte do CRUD: revisão posterior substitui seu uso futuro.

## Contrato retrocompatível de `TimePeriodClosed`

O envelope conserva `event_version=1`, tipo, agregado, roteamento e os oito campos existentes: `period_id`, `company_id`, `employee_id`, `competence`, `closed_by`, `version`, `source_hash`, `bank_seconds`. A extensão aditiva `payroll_summary` tem `schema_version=1`:

```json
{
  "schema_version": 1,
  "readiness": "READY",
  "source_hash": "<mesmo SHA-256 do payload principal>",
  "attendance_policy_reference": "ACT-2026",
  "authorized_by": "<UUID do preparador autorizado da apuração>",
  "totals": {
    "covered_days": 1,
    "worked_seconds": 29160,
    "credited_seconds": 29160,
    "night_seconds": 0,
    "overtime_seconds": 360,
    "shortfall_seconds": 0,
    "bank_credit_seconds": 360,
    "bank_debit_seconds": 0
  },
  "allocation": {
    "policy_reference": "ACT-2026",
    "overtime_50_seconds": 0,
    "overtime_100_seconds": 0,
    "night_overtime_50_seconds": 0,
    "night_overtime_100_seconds": 0,
    "absence_seconds": 0,
    "absence_days": "0",
    "lateness_seconds": 0,
    "unpaid_rest_days": "0",
    "dsr_workdays": 1,
    "dsr_rest_days": 0
  }
}
```

Exemplo de vínculo admitido no último dia da competência: o calendário se limita aos dias efetivamente abrangidos pelo vínculo, não ao mês inteiro. Salário, divisor, dependentes e política de incidências continuam snapshots contratuais separados; **não pertencem ao evento de ponto**.

`PayrollAttendanceAllocation` é contrato puro público de RH (`erp.modules.hr.contracts`). O preparador fornece a classificação explicitamente no parâmetro opcional `payroll_allocation` de `HrApplicationService.assess_month`, sob o RBAC existente de ajuste/apuração. A classificação fica congelada no assessment e protegida pelo fechamento independente já existente. Não é aceita pela primeira vez no ato de fechamento e não altera batidas brutas.

As validações exigem partição exata: extras pagas 50% + 100% + crédito de banco = excedente apurado; segundos de falta + atraso + débito de banco = déficit apurado. Extras noturnas devem ser subconjunto das extras e do trabalho noturno. DSR/faltas são explicitamente classificados por política autorizada. O motor não converte banco de horas em salário nem paga o mesmo excedente duas vezes. `covered_days` considera admissão/desligamento e limita o calendário informado.

Sem classificação, clientes atuais continuam fechando a competência e publicando os campos antigos normalmente, com `readiness=CLASSIFICATION_REQUIRED`, `allocation=null` e `authorized_by=null`. Eventos históricos sem extensão são `LEGACY`. **Nenhum dos dois vira entrada de folha com quantidades zero presumidas**. A Folha recebe `ClosedTimePeriodSnapshot` apenas para `READY`, com hash, empresa, período, versão e separação de atores válidos. Salários/rubricas e histórico tributário exigidos pelo motor continuam sendo entradas separadas e autorizadas.

## Fronteira transacional e entrega idempotente

Repositórios não chamam `begin`, `commit`, `rollback` ou savepoints. A aplicação é responsável por abrir/confirmar/reverter sua transação. `PayrollInboxRepository.receive(MessageEnvelope)` pode participar da mesma transação dos futuros efeitos de folha: rollback desfaz tanto a recepção quanto os efeitos do chamador.

Entrega repetida do mesmo evento ou do mesmo período/versão com payload idêntico não cria outra linha. Mesmo identificador com conteúdo diferente produz `PAYROLL_CONFLICT`; duplicatas lógicas com novo identificador devolvem a primeira recepção. Unique constraints resolvem concorrência de entregas at-least-once. Payload de empresa diferente do envelope, agregado divergente ou schema desconhecido é rejeitado antes da persistência. Falhas não são marcadas como sucesso.

Uma recepção `LEGACY` ou `CLASSIFICATION_REQUIRED` é evidência preservada, não uma autorização de cálculo. Não se resolve essa pendência reescrevendo o evento da mesma versão: isso é conflito. O fluxo autorizado de revisão/enriquecimento de competências históricas será próprio; não há backfill especulativo ou alteração de evento já fechado neste commit.

O fechamento RH continua gravando estado, banco de horas, Audit e Outbox atomicamente. Este slice fornece a persistência de recepção Payroll, sem ativar worker de cálculo, assinaturas RabbitMQ novas, geração de títulos M12 ou eventos de fechamento da Folha. Integração de execução/roteamento será um slice próprio, com RBAC/MFA da fundação e atomicidade estado/Audit/Outbox.

Erros: `PAYROLL_CONFLICT` para unicidade/FK, `VERSION_CONFLICT` para versão ausente/obsoleta, `PAYROLL_IMMUTABLE` para evidência/lote protegido e `HR_PAYROLL_ALLOCATION_INVALID` para classificação inválida na origem. Erros públicos não incluem salários ou payloads.

## Verificação e operação

Executar a partir da raiz:

```powershell
.\.venv\Scripts\python.exe -m scripts.check_payroll_persistence
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/unit -q
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_payroll_persistence.py
.\.venv\Scripts\python.exe -m ruff check .
```

O primeiro comando cria exclusivamente `erp_payroll_231_<UUID>`, migra de vazio até head, verifica `0065 → 0064 → 0065`, compara **todo** o ORM com PostgreSQL (`compare_type` e `compare_server_default`), executa os testes e remove apenas essa base temporária. O nome é validado por expressão regular antes de CREATE/DROP DATABASE. Não há reset do Docker, prune ou exclusão de volumes. Requer acesso local ao PostgreSQL e permissão de criação de banco de teste.

Testes destrutivos de reversão/TRUNCATE recusam executar na base operacional; execução isolada por script é a evidência de reversibilidade. Para implantação local autorizada, `python -m alembic upgrade head` aplica somente upgrades pendentes. Não rebaixar a base operacional para experimentar a reversão. Relatório local: `test-results/commit-231-payroll-coverage.json`.

Não foram alteradas tabelas de RH/MDM nem emitidos pagamentos. A certificação operacional/legal da folha, APIs de classificação e adapters de dados contratuais/eSocial continuam fora deste commit.

## Evidências de validação — 2026-11-29

- Regressão unitária/arquitetural do ERP: **2.267 aprovados**, com um aviso preexistente de depreciação de Starlette/AnyIO.
- Esteira isolada: **212 testes focados RH/Payroll aprovados**, mais **1 teste de esquema/reversão**. Os testes focados incluem parte da suíte unitária; não somar estes números como testes globais distintos.
- Payroll: **1.183/1.183 linhas executáveis** e **340/340 branches**, cobertura **100%** com gate `--cov-fail-under=100`. Domínio puro: **567/567 linhas** e **196/196 branches**, sem exclusões no domínio. As declarações `Protocol` são interfaces omitidas pelo comportamento padrão do Coverage; nenhuma exclusão de cobertura foi adicionada ao projeto.
- PostgreSQL real: ciclo **0065 → 0064 → 0065**, repetição de head sem alterações e comparação completa ORM/PostgreSQL sem drift. Nove tabelas Payroll, FKs compostas, índices e triggers verificados.
- Concorrência: duas alterações sobre a mesma revisão de lote produzem um vencedor e um `VERSION_CONFLICT`; quatro entregas simultâneas do mesmo evento inserem uma única recepção. Visibilidade entre sessões e rollback do chamador comprovados.
- SoD reforçada no banco: omitir calculistas/autores de eventos variáveis do histórico impede submissão; fechamento pelo próprio autor é rejeitado. UPDATE/DELETE/TRUNCATE de evidências e alterações de membros submetidos foram bloqueados.
- Mypy: **1.104 arquivos sem erros**, incluindo `scripts/check_payroll_persistence.py`. Ruff global aprovado.
- As bases temporárias geradas pela esteira foram removidas após os testes. A migração foi validada nessas bases; **a base operacional foi preservada, sem upgrade/downgrade nesta entrega**. Não foi executada a suíte global de integrações/Chromium de outros módulos.
