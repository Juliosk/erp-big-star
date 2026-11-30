# Folha e DP — operação da extensão M20

Commit 232. Payroll permanece extensão do M20/RH; M21 continua Analytics/BI.
As decisões de cálculo e fechamento estão nas ADRs 0203 e 0204. Esta entrega
cobre folha regular mensal urbana, com dados e políticas explicitamente aprovados.

## Preparação do ambiente

1. Fazer backup do PostgreSQL e executar `python -m alembic upgrade head`.
   A revisão operacional é **0066**, sucessora da persistência 0065.
2. Manter PostgreSQL e RabbitMQ saudáveis e as credenciais fora dos logs.
3. Iniciar `python -m erp.apps.payroll_worker` antes do publicador de Outbox:
   as filas precisam estar declaradas para receber os eventos. `--once` executa
   uma passagem limitada. Iniciar o publicador corporativo de Outbox normalmente.
4. Abrir `/ui/payroll/cockpit`. O conteúdo estático é público; os dados sempre
   dependem das APIs autenticadas. O token fica exclusivamente em memória.

Em local/test, o resolvedor de desenvolvimento respeita
`DEV_AUTH_AUTHENTICATION_LEVEL`; para exercitar operações restritas, configurar
explicitamente `LEVEL_3` no ambiente de homologação. A flag de Dev Auth permanece
desabilitada por padrão. Esse contexto sintético não substitui MFA real em produção.

Não executar downgrade em uma base operacional com evidências de folha. A reversão
0066 → 0065 → 0066 é validada em banco descartável. O downgrade rejeita a presença
do papel EMPLOYEE no MDM, em vez de remover papéis de colaboradores silenciosamente.
Não usar reset do Docker, prune de volumes ou exclusão de evidências para recuperar falhas.

## Vínculo explícito RH ↔ MDM e titularidade

O RH não possuía vínculo bancário canônico. Por decisão autorizada pelo responsável,
a Folha registra o vínculo explícito: colaborador RH, CPF, parceiro MDM, conta e PIX
opcional. O parceiro deve possuir o papel composicional **EMPLOYEE (Colaborador)**,
estar ativo e possuir o mesmo CPF válido do titular da conta. Não cadastrar empregados
como fornecedores fictícios. A validação bancária é estrutural; DVs específicos por
instituição continuam fora deste slice, conforme a decisão do MDM.

A busca por CPF usa POST `/api/v1/payroll/beneficiaries/search`, evitando CPF em URL.
As respostas mostram referências de conta e PIX mascaradas. O cliente envia um seletor
opaco para a chave PIX. O retrato completo só segue no contrato restrito de pagamento.

O preparador informa salário contratual, divisor mensal, dependentes, aprendiz e política
de cálculo. Um usuário independente aprova a revisão. Todos os preparadores históricos
permanecem impedidos de aprovar esse vínculo, mesmo após alterações sucessivas.
As versões RH/MDM aprovadas são verificadas novamente no cálculo e no fechamento.
Mudança de titularidade, versão ou inativação bloqueia o processo até nova conferência.

## Do ponto fechado ao holerite

1. Concluir a apuração e o fechamento independente no RH.
2. Receber o evento **TimePeriodClosed** pelo worker ou por
   POST `/api/v1/payroll/periods/ingest`, informando somente o ID do evento oficial.
   O serviço consulta o Outbox autorizado do RH; não aceita resumos arbitrários do cliente.
3. Períodos `READY` já possuem partição autorizada. Eventos `LEGACY` e
   `CLASSIFICATION_REQUIRED` ficam pendentes. Nenhum evento legado vira salário zero.
4. Preparar classificação complementar com justificativa e obter aprovação independente.
   O serviço cruza a partição com os totais congelados do RH. Extras destinadas ao banco
   de horas não podem ser pagas novamente; faltas, atrasos, adicional noturno e DSR são
   discriminados. O evento original e o espelho fechado nunca são reescritos.
5. Registrar tabelas INSS/IRRF/FGTS e catálogo de rubricas com vigências e fontes.
   A referência 2026 exige conferência; não extrapolar tabelas para 2027.
6. Criar lote, informar dias remunerados e data de pagamento, selecionar as revisões
   de tabelas/rubricas e declarar o histórico tributário anterior. São obrigatórios:
   base INSS já tributada, rendimentos anteriores no caixa, deduções legais anteriores,
   IRRF retido e outras deduções legais. Mesmo valores zero exigem conferência expressa
   e referência documental. O motor separa competência INSS e data de caixa IRRF.
7. Calcular e conferir proventos, descontos, líquido, encargos e fingerprint do holerite.
   Valores monetários são strings decimais exatas. O servidor rejeita floats JSON.

Há uma atribuição única por **company_id + employee_id + competence** para impedir
pagamento mensal duplicado em lotes diferentes. Uma revisão em DRAFT substitui o
ponteiro do holerite ativo no mesmo lote, preservando todos os snapshots anteriores.
Verbas variáveis consumidas são congeladas. Reprocessamentos não removem os autores
históricos das regras de segregação.

## SoD, revisão e fechamento

O fluxo é **DRAFT → PENDING_APPROVAL → CLOSED**. Preparadores, autores de ajustes
de verba e de classificação/vínculo que alimentaram o cálculo não podem fechar o lote.
Um usuário com `payroll.batch.approve` e `payroll.batch.close`, MFA nível 3 e acesso
a holerites deve conferir e fechar. O erro **SOD_VIOLATION** não admite bypass.

Se uma entrada aprovada mudou após o cálculo, retornar o lote pendente para revisão
com motivo, corrigir e aprovar a entrada, recalcular e submeter novamente. A revisão
preserva holerites antigos e autores. Um lote CLOSED não pode ser reaberto ou editado.
Correção após fechamento requer processo posterior específico; não alterar SQL diretamente.

## APIs, idempotência e Error Contract

Todas as rotas usam `/api/v1/payroll`, `company_id` explícito e
`Cache-Control: no-store`, inclusive erros. Recursos alheios retornam 404 sem revelar
outra empresa. Leituras individuais retornam `ETag`. Atualizações exigem `If-Match`
forte (`"3"`, por exemplo). Na primeira classificação usa-se `If-Match: "0"`.
Todas as mutações exigem `Idempotency-Key`; replay do mesmo comando/ator/empresa
retorna o resultado original; reuso com outro payload é conflito.

| Recursos | Operações |
| --- | --- |
| `/tables`, `/rubrics` | GET, POST; `/{id}` GET; `/{id}/versions` POST |
| `/variables` | GET, POST; `/{id}` GET/PATCH/DELETE |
| `/enrollments` | GET, POST; `/{id}` GET/PUT; `/{id}/approve` POST |
| `/periods`, `/rh-periods` | GET; `/periods/ingest` POST; `/periods/{id}` GET |
| `/periods/{id}/classify` | POST com partição e justificativa |
| `/classifications` | GET; `/{id}` GET; `/{id}/approve` POST |
| `/batches` | GET, POST; `/{id}` GET; ações calculate/submit/review/close POST |
| `/stubs` | GET; `/{id}` GET com rubricas e snapshots de cálculo |
| `/batches/{id}/treasury-requests` | GET dos recebimentos confirmados pelo M12 |
| `/employees`, `/cockpit`, `/reference/2026` | GET de referências e metadados |

`GET /batches/{id}?sensitive=true` exige acesso restrito a holerites.
Detalhes e paginação usam os contratos HTTP oficiais; não acessar tabelas de outros
domínios a partir dos serviços de aplicação.

| Permissão | Uso | MFA |
| --- | --- | --- |
| payroll.batch.read | Metadados e períodos, sem valores de holerite | Contexto autenticado |
| payroll.batch.prepare | Preparar vínculos, receber ponto, criar/submeter lotes | Nível 3 |
| payroll.batch.adjust | Classificação, verbas, cálculo e retorno para revisão | Nível 3 |
| payroll.batch.approve | Aprovação independente | Nível 3 |
| payroll.batch.close | Fechamento, junto de approve e stub.read | Nível 3 |
| payroll.stub.read | Valores e vínculos sensíveis | Nível 3 |
| payroll.table.manage | Tabelas progressivas | Nível 3 |
| payroll.rubric.manage | Catálogos de rubricas | Nível 3 |

| Código | Conduta |
| --- | --- |
| VERSION_CONFLICT | Atualizar a revisão; não sobrescrever automaticamente |
| PRECONDITION_REQUIRED / INVALID_IF_MATCH | Enviar ETag forte da leitura atual |
| SOD_VIOLATION | Encaminhar a conferente independente |
| STEP_UP_REQUIRED / ACCESS_DENIED | Renovar MFA ou corrigir concessões corporativas |
| PAYROLL_CONFLICT | Conferir titularidade, versões e duplicidades do período |
| PAYROLL_TABLE_NOT_APPLICABLE | Registrar tabela válida para a competência/data de caixa |
| PAYROLL_INVALID_STATE / PAYROLL_VALIDATION_ERROR | Conferir estado e entradas autorizadas |
| PAYROLL_RESOURCE_NOT_FOUND | Conferir empresa/referência sem enumerar outros tenants |

## Outbox, Inbox e contrato da Tesouraria

Estado, registro Audit, idempotência e Outbox são gravados na mesma transação
PostgreSQL. Cada comando usa contenção transacional por empresa; o bloqueio de uma
empresa não serializa as demais. RH e MDM mantêm as consultas e locks em seus próprios
adaptadores; o composition root integra somente seus contratos públicos.

| Evento / fila | Efeito |
| --- | --- |
| TimePeriodClosed / `erp.payroll.time-periods.v1` | Inbox imutável; READY ou pendência explícita |
| PayrollBatchCreated/Calculated/Submitted/Closed | Auditoria e metadados transacionais |
| PayrollPayableRequested / `erp.finance.payroll-payment-requests.v1` | Solicitação salarial ao M12 |

Routing keys: `hr.attendance.closed.v1` e `payroll.payroll.requested.v1`.
O consumer M12 utiliza Inbox corporativo `finance.payroll-payment-requests.v1` e
deduplicação lógica por empresa/lote/holerite, além do ID do evento. O contrato congela
líquido, data, referências, fingerprint, titularidade, versões bancárias e preparadores
excluídos da aprovação. Líquido zero não gera solicitação de pagamento.

**CLOSED não significa PAID.** O recebimento M12 persiste `PENDING_APPROVAL`.
Não se fabricam fornecedores, faturas fiscais ou Three-Way Match para salários.
A adaptação salarial à execução bancária, nova alçada independente, remessa/retorno e
liquidação continuam como evolução da Tesouraria. Esta entrega gera a solicitação
governada, sem executar transferências bancárias.

O ACK ocorre após commit. Falhas transitórias usam retentativas e DLQ corporativos;
eventos inválidos seguem para DLQ sem insistência. Em recuperação, identificar a
correlação, corrigir a causa e reenviar o mesmo envelope, preservando o ID original.
Nunca apagar Inbox, holerites ou handoff para forçar reprocessamento. Consultar Outbox
pendente e recibos M12 antes de reenviar. Erros não incluem salário, CPF ou chave PIX.

## Auditoria, segurança e limites da homologação

Os registros `operational_revision`, `calculation_binding`, `payment_handoff` e recibos
M12 são append-only. Holerites permanecem imutáveis. O histórico de revisão é recuperado
na base restrita, com acesso operacional auditado. Não exportar payloads completos de
pagamento para logs, URLs ou analytics. Token não vai para Web Storage, cookies ou HTML;
troca de empresa e logout abortam requisições e limpam dados em tela.

Os indicadores do cockpit são da página de metadados carregada (até 25 lotes/períodos),
não totalizadores contábeis de toda a empresa. Listas operacionais permitem paginação;
seletores auxiliares carregam até 100 referências. O processamento possui limite
explícito de 100 colaboradores e 100 eventos variáveis por cálculo; não há truncamento
silencioso de eventos na apuração.

As ADRs não constituem homologação de eSocial, FGTS Digital, DCTFWeb, férias, rescisão,
13º, múltiplos vínculos automaticamente consultados ou CCTs não parametrizadas.
Esses casos exigem novos contratos e homologação da DP. Dados de REP/P7S e equipamento
real seguem os limites documentados no runbook de RH.

A extensão do Commit 235 permite conferir XMLs de totalizadores recebidos contra a
folha fechada, sem emitir eventos nem alterar holerites. Consulte o
[runbook de conferência eSocial](esocial-reconciliation-runbook.md) para a Migration
0068, seleção de competências, lacunas de cobertura e homologação futura do A1.

## Verificação reproduzível

Na raiz do repositório, usar o Python da `.venv`:

```text
python -m scripts.check_payroll_operations
python -m scripts.check_payroll_operations --global
python -m ruff check erp tests migrations
python -m mypy erp tests migrations
```

O runner cria e remove somente bancos `erp_payroll_232_<uuid>` e um vhost RabbitMQ
exclusivo. A auditoria global isola cada teste destrutivo de migration em outra base
descartável. Exige API de gerenciamento RabbitMQ local na porta 15672; credenciais são
lidas da configuração sem impressão. Evidências: relatórios em `test-results/`, incluindo
screenshots Chromium desktop/mobile. Nunca direcionar esse runner para dados produtivos.
