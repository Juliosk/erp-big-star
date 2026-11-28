# RH — Pessoas, ponto e fechamento mensal (M20)

Referência operacional: Commits 225–226. Alembic **0063 (head)**; estes commits
não introduzem migração. Decisões: [ADR 0198](adr/0198-hr-employee-domain.md),
[ADR 0199](adr/0199-hr-rep-and-attendance-domain.md) e
[ADR 0200](adr/0200-hr-monthly-timesheet-closure.md).

## Acesso e proteção de dados

O cockpit está em `/ui/hr/cockpit`. As informações são consultadas exclusivamente
nas APIs protegidas `/api/v1/hr`. A página estática não concede acesso a dados.
O token Bearer fica em memória, é removido do campo ao conectar e não é gravado
em cookies, Local Storage, Session Storage, URL ou arquivos. Encerrar a sessão
limpa as tabelas e os formulários; recarregar a página exige nova autenticação.
Não compartilhe tokens, CPF, AFDs ou capturas com dados reais em chamados públicos.

Todas as respostas de RH, inclusive recusas de autenticação e validação, usam
`Cache-Control: no-store`. O contexto exige escopo corporativo da empresa;
concessão restrita a uma filial não autoriza leitura corporativa de dados pessoais.
Um identificador de outra empresa não revela a existência do colaborador,
perfil REP ou espelho. Cada consulta e gravação contém o `company_id` autorizado.

| Permissão | Operação |
| --- | --- |
| `hr.employee.read` | Colaboradores, detalhes e escalas |
| `hr.contract.manage` | Admissão, alteração de vínculo, de/para REP |
| `hr.time_schedule.manage` | Criar/alterar escala diária |
| `hr.time_punch.read` | Consultar marcações originais |
| `hr.time_punch.ingest` | Perfis REP, AFD, Push autenticado e sincronização iDClass |
| `hr.time_adjustment.create` | Apurar/reapurar competência e registrar ocorrências |
| `hr.time_period.read` | Espelho, ocorrências apuradas e banco de horas |
| `hr.time_period.close` | Fechar competência com revisão independente |

O cockpit exige `hr.employee.read`, `hr.time_period.read` e acesso ao seletor
corporativo (`admin.company.read`). Ações adicionais aparecem conforme as
permissões. Alteração cadastral também exige leitura do vínculo. As permissões
do Dev Auth são habilitadas apenas com a flag já governada em `local`/`test`.
Use atores distintos para preparar e fechar, inclusive em homologação.

Para o Dev Auth, configure `ENVIRONMENT=local` (ou `test`),
`DEV_AUTH_ENABLED=true`, um `DEV_AUTH_TOKEN` secreto de 32–256 caracteres ASCII
sem espaços, `DEV_AUTH_ACTOR_ID` e a lista JSON `DEV_AUTH_COMPANY_IDS`.
O resolver de desenvolvimento representa um ator por processo. Para conferir
SoD manualmente, prepare com o ator A e reinicie a instância de homologação
com configuração/token do revisor B, preservando o mesmo banco de testes.
Não mude a autoria persistida para contornar o bloqueio. A identidade real
de produção deve vir do adaptador de autenticação corporativa.

## Rotina diária

1. Selecione a empresa de trabalho e a competência. Confira a matrícula antes
   de qualquer ação. O resumo considera toda a empresa; a lista é paginada e
   permite busca literal por nome ou matrícula.
2. Na área **Colaboradores e escalas**, cadastre a pessoa corporativa, matrícula,
   nome e admissão. Atualize nome/desligamento com a revisão corrente do vínculo.
3. Cadastre uma escala por data coberta pelo vínculo, inclusive descanso com
   lista vazia de intervalos. Informe fuso IANA e instantes com offset explícito;
   o navegador não deduz o offset do estabelecimento. Para alterar uma escala,
   selecione uma data já cadastrada e informe os intervalos completos.
4. Na área **Integração REP**, selecione um perfil confiável e registre o de/para
   do CPF do REP para o colaborador, com vigência. Não use identificadores de
   logs de acesso como NSR. Vínculos sobrepostos são recusados.
5. Importe o AFD original ou sincronize a partir do NSR inicial. Confira incluídas,
   replays, SHA-256 e sinalização de marcações tardias. Consulte as marcações
   originais sem editá-las; a consulta do cockpit usa limites mensais em UTC,
   diferentes do dia operacional usado na apuração.
6. Selecione **Conferência mensal**, informe a referência da política, fuso e
   limite do dia operacional. Um turno que atravessa meia-noite exige um limite
   que preserve entrada e saída na mesma data de trabalho.
7. Apure e confira os dias e as ocorrências. O período precisa ser reapurado
   quando escalas, vínculos ou novas marcações alterarem a origem dos dados.

## REP agnóstico, Control iD e AFD

O contrato contempla REP-C, REP-A e REP-P na fronteira de ingestão da
Portaria MTP 671/2021, conforme o [ADR 0199](adr/0199-hr-rep-and-attendance-domain.md).
O suporte de parser não equivale à homologação do dispositivo instalado.

Configure `HR_REP_PROFILES_JSON` no ambiente seguro do servidor. O valor é
tratado como segredo nas configurações. O servidor inicia sem perfis por padrão;
nessa situação, o cockpit informa que é preciso cadastrá-los. Exemplo fictício:

```json
[
  {
    "id": "galpao",
    "company_id": "11111111-1111-4111-8111-111111111111",
    "rep_serial": "REP-GALPAO-001",
    "factory_identifier": "00000000000000001",
    "employer_tax_id": "12345678000190",
    "kind": "REP_C",
    "crc_algorithm": "CCITT_FALSE",
    "previous_hash": "",
    "api_url": "https://rep.exemplo.interno",
    "login": "USUARIO_DE_INTEGRACAO",
    "password": "SEGREDO_GERENCIADO",
    "push_actor_id": "22222222-2222-4222-8222-222222222222"
  }
]
```

Use a identificação fiscal real e o perfil CRC do modelo homologado. REP-A/P
exigem KERMIT. Para fragmentos REP-P, configure a cadeia anterior conforme a
evidência de origem. Os exemplos não são credenciais ou equipamento homologado.
Os perfis devolvidos ao navegador não incluem CNPJ/CPF, host, usuário ou senha.
Reinicie a aplicação após atualizar os perfis; nunca envie credenciais em um upload.

O upload multipart aceita `profile_id` e `file`, limitado a **16 MiB**. AFDs
preservam bytes ISO-8859-1/CRLF, cabeçalho, registros, trailer e assinatura.
O parser valida estrutura, identificação, contagens, CRC e cadeia aplicável.
A validação criptográfica da assinatura/P7S permanece **NOT_PERFORMED**; isso é
exibido na importação. Não se declara conformidade criptográfica ou homologação
de equipamento apenas por um teste de parser.

O iDClass usa HTTPS com verificação TLS, sessão efêmera, `get_afd.fcgi`,
`mode=671`, `headerTop=true` e logout. A cadeia de confiança do certificado deve
estar disponível ao transporte do servidor. Não desabilite TLS para contornar
erros. O navegador informa somente perfil e NSR; não pode escolher hosts.

O endpoint Push aceita **AFD original retransmitido por gateway autenticado**.
Além de Bearer, RBAC e empresa, o usuário do token deve coincidir com
`push_actor_id` cadastrado para o perfil. Não é um receptor universal de JSON de
firmware. Notificações nativas precisam ser adaptadas pelo gateway ou disparar
o download oficial. Faça homologação com o modelo, firmware e arquivos reais.

## API operacional e revisões

Todas as rotas abaixo usam o query parameter `company_id` e Bearer.

| Método e rota relativa a `/api/v1/hr` | Contrato |
| --- | --- |
| `GET/POST /employees` | Lista paginada (`page`, `page_size`, `search`) / admissão |
| `GET/PATCH /employees/{employee_id}` | Detalhe / nome e desligamento |
| `GET /employees/{employee_id}/schedules` | Datas `start` e `end`, inclusivas, até 367 datas |
| `POST/PATCH /employees/{employee_id}/schedules` | Escala completa de uma data |
| `POST /employees/{employee_id}/rep-bindings` | Perfil, CPF e vigência |
| `GET /rep-profiles` | Perfis sanitizados da empresa |
| `POST /punches/afd` | Upload multipart de AFD |
| `POST /punches/control-id/push` | Upload multipart de gateway autorizado |
| `POST /punches/control-id/sync` | JSON `profile_id`, `initial_nsr` |
| `GET /punches` | `employee_id`, `start`/`end` com offset, intervalo semiaberto e paginação |
| `GET /employees/{employee_id}/periods/{competence}` | Espelho e ocorrências, sem revelar marcações brutas |
| `POST /employees/{employee_id}/periods/{competence}/assess` | Política e acordo explícitos; cria ou reapura |
| `POST /employees/{employee_id}/periods/{competence}/close` | Fechamento independente |
| `GET /employees/{employee_id}/time-bank` | Lançamentos efetivados no fechamento |
| `GET /cockpit` | Resumo corporativo de `competence` |

`competence` é o primeiro dia do mês (`2026-10-01`). Leituras individuais de
colaborador e espelho e respostas de gravação retornam `ETag: "N"`.
As escalas listadas contêm sua versão individual. PATCH e fechamento exigem
`If-Match: "N"`; sem ele, HTTP 428. ETags fracos, listas e asterisco são rejeitados.
A primeira apuração não envia revisão; reapurações exigem a revisão vigente.

Uploads deduplicam fatos por `(company_id, rep_serial, nsr)` e o arquivo por
SHA-256. O replay exato não recria marcações. Fechar novamente um espelho já
fechado com a revisão atual não duplica banco de horas ou evento. Após uma
resposta perdida, consulte o estado antes de repetir; uma revisão antiga retorna
`VERSION_CONFLICT`. Não substitua essa proteção por repetição cega.

## Ocorrências, banco de horas e SoD

Marcações incompletas/ambíguas, escala ausente ou atravessando o limite do dia e
prorrogação noturna pendente impedem o fechamento. O tratamento inicial não
insere batidas sintéticas nem permite excluir marcações brutas. Corrija a origem,
a escala ou a política aplicável e reapure; casos que exigem ajuste individual
de marcações devem seguir evolução específica com motivo e auditoria próprios.

As regras CLT já aprovadas no domínio mantêm separados tempo físico, tolerância
diária e duração noturna equivalente exata. A decisão de aplicar/excluir
prorrogação noturna exige justificativa; o padrão é revisão. O slice não calcula
folha, adicionais monetários ou regimes especiais automaticamente.

Para transferir uma diferença ao banco, informe acordo identificado, modalidade
e vigência. Sem acordo, a ocorrência é informativa e nenhum crédito/débito é
gerado automaticamente; o tratamento remuneratório segue seu processo próprio. Prazos
e limites são validados pelo domínio homologado; débitos exigem autorização
expressa do acordo. O banco apresentado é de duração física, não substitui a
base de remuneração noturna. Conferir não efetiva banco: somente fechar grava
lançamentos imutáveis com data de expiração e referência do acordo.

### Regras de apuração implementadas

O motor urbano aprovado aplica tolerância inclusiva de **5 minutos por marca**
e **10 minutos no total diário**, somando os desvios absolutos de todas as
marcas. Se qualquer limite for excedido, considera a duração física integral,
sem subtrair uma franquia de minutos. Horários previstos e marcas originais
permanecem separados. A faixa noturna usa **22:00–05:00**, no fuso IANA da
escala, e a hora reduzida de **52 minutos e 30 segundos**, com conversão exata
`night_seconds * 3600 / 3150`, sem arredondamento intermediário.
Referência: [CLT, arts. 58 e 73 — Câmara dos Deputados](https://www2.camara.leg.br/legin/fed/declei/1940-1949/decreto-lei-5452-1-maio-1943-415500-normaatualizada-pe.html).

Prorrogação após 05:00 tem padrão `REVIEW`, sinalizando pendência.
`APPLY` e `EXCLUDE` exigem justificativa explícita e decisão adequada ao regime
e às normas aplicáveis. O código não decide automaticamente essa elegibilidade.
O banco admite `SAME_MONTH` no mesmo mês, `INDIVIDUAL_WRITTEN` em até seis meses
e `COLLECTIVE` em até doze meses, sempre com acordo vigente. No fluxo inicial,
mais de dez horas físicas ou mais de duas horas de saldo positivo geram revisão;
débitos dependem de `allow_debits`. A duração noturna equivalente não é somada
automaticamente ao banco físico nem transformada em adicional monetário.

### Exemplos executáveis de apuração

Dados sintéticos para demonstrar a aritmética do motor. Estes exemplos não
atestam a regularidade de uma escala, intervalos ou regime remuneratório.
`test_hr_runbook_compliance.py` lê este JSON e executa o calculador público,
comparando tempos físicos, tempos considerados, noturno e prorrogação pendente.
As datas com virada de dia são explícitas; durações estão em segundos.

```json
[
  {
    "id": "tolerancia_dentro_dos_dois_limites",
    "work_date": "2026-10-01",
    "zone": "America/Sao_Paulo",
    "planned": [["2026-10-01T08:00:00-03:00", "2026-10-01T12:00:00-03:00"], ["2026-10-01T13:00:00-03:00", "2026-10-01T17:00:00-03:00"]],
    "punches": ["2026-10-01T08:04:00-03:00", "2026-10-01T12:00:00-03:00", "2026-10-01T13:00:00-03:00", "2026-10-01T17:05:00-03:00"],
    "expected": {"worked_seconds": 28860, "credited_seconds": 28800, "night_seconds": 0, "pending_night_extension_seconds": 0, "night_equivalent_seconds": "0"}
  },
  {
    "id": "limite_por_marca_excedido",
    "work_date": "2026-10-01",
    "zone": "America/Sao_Paulo",
    "planned": [["2026-10-01T08:00:00-03:00", "2026-10-01T12:00:00-03:00"], ["2026-10-01T13:00:00-03:00", "2026-10-01T17:00:00-03:00"]],
    "punches": ["2026-10-01T08:00:00-03:00", "2026-10-01T12:00:00-03:00", "2026-10-01T13:00:00-03:00", "2026-10-01T17:06:00-03:00"],
    "expected": {"worked_seconds": 29160, "credited_seconds": 29160, "night_seconds": 0, "pending_night_extension_seconds": 0, "night_equivalent_seconds": "0"}
  },
  {
    "id": "limite_diario_excedido",
    "work_date": "2026-10-01",
    "zone": "America/Sao_Paulo",
    "planned": [["2026-10-01T08:00:00-03:00", "2026-10-01T12:00:00-03:00"], ["2026-10-01T13:00:00-03:00", "2026-10-01T17:00:00-03:00"]],
    "punches": ["2026-10-01T08:05:00-03:00", "2026-10-01T11:55:00-03:00", "2026-10-01T13:05:00-03:00", "2026-10-01T17:05:00-03:00"],
    "expected": {"worked_seconds": 28200, "credited_seconds": 28200, "night_seconds": 0, "pending_night_extension_seconds": 0, "night_equivalent_seconds": "0"}
  },
  {
    "id": "noturno_com_prorrogacao_em_revisao",
    "work_date": "2026-10-01",
    "zone": "America/Sao_Paulo",
    "planned": [["2026-10-01T22:00:00-03:00", "2026-10-02T06:00:00-03:00"]],
    "punches": ["2026-10-01T22:00:00-03:00", "2026-10-02T06:00:00-03:00"],
    "expected": {"worked_seconds": 28800, "credited_seconds": 28800, "night_seconds": 25200, "pending_night_extension_seconds": 3600, "night_equivalent_seconds": "28800"}
  }
]
```

### Matriz de ocorrências

| Código | Bloqueia fechamento | Tratamento operacional |
| --- | --- | --- |
| `MISSING_SCHEDULE` | Sim | Cadastrar a escala do dia, inclusive descanso, e reapurar |
| `SCHEDULE_CROSSES_DAY_BOUNDARY` | Sim | Conferir limite do dia operacional e intervalos da escala |
| `INCOMPLETE_OR_AMBIGUOUS_MARKS` | Sim | Conferir a origem REP e encaminhar tratamento governado, sem criar batida sintética |
| `NIGHT_EXTENSION_REVIEW` | Sim | Decidir a política noturna aplicável com justificativa e reapurar |
| `TOLERANCE_APPLIED` | Não | Conferir a diferença entre duração física e duração considerada |
| `OVERTIME_DETECTED` | Não | Conferir o saldo e seu tratamento remuneratório ou acordo |
| `SHORTFALL_DETECTED` | Não | Conferir o saldo negativo e a política aplicável |
| `BALANCE_WITHOUT_BANK_AGREEMENT` | Não | Não gera banco; encaminhar o tratamento remuneratório próprio |
| `BANK_AGREEMENT_OUT_OF_VALIDITY` | Sim | Verificar a vigência do acordo e reapurar |
| `BANK_DAILY_LIMIT_REVIEW` | Sim | Encaminhar revisão de limites, sem lançamento automático |
| `BANK_DEBIT_REVIEW` | Sim | Conferir a autorização expressa de débito no acordo |

**SOD_VIOLATION:** preparador e qualquer autor de ajuste estão impedidos de
fechar o mesmo espelho. Um segundo usuário autorizado precisa revisar e fechar.
Conceder a permissão de fechamento ao preparador não supera a regra.

Estado do espelho, lançamentos do banco, `AuditEvent` e evento Outbox
`TimePeriodClosed` compartilham a mesma transação PostgreSQL. Uma falha provoca
rollback de todos os efeitos. As auditorias de admissão, escala, vínculo REP,
importação e apuração conservam request/correlation IDs. Não registre tokens,
senhas ou CPF em logs de diagnóstico. Espelhos fechados e batidas originais
são imutáveis também por restrições/triggers no banco.

## Catálogo de falhas e recuperação

| Código | Conduta |
| --- | --- |
| `AUTHENTICATION_REQUIRED` / `PERMISSION_FORBIDDEN` | Reautenticar ou solicitar o perfil adequado; não trocar o `company_id` para contornar |
| `AUTHENTICATION_UNAVAILABLE` | Restabelecer o adaptador de identidade; não ativar autenticação de desenvolvimento em produção |
| `HR_RESOURCE_NOT_FOUND` / `RESOURCE_NOT_FOUND` | Conferir empresa, colaborador, competência e perfil REP autorizado; a resposta não confirma recursos fora do escopo |
| `SCOPE_FORBIDDEN` | Solicitar escopo corporativo válido; uma concessão restrita à filial não autoriza dados pessoais de toda a empresa |
| `PRECONDITION_REQUIRED` / `INVALID_IF_MATCH` | Consultar a versão e enviar ETag forte |
| `VERSION_CONFLICT` | Recarregar, revisar alterações e repetir conscientemente |
| `SOD_VIOLATION` | Solicitar fechamento a revisor independente |
| `PUNCH_CONFLICT` | Preservar arquivos e NSR; investigar o REP e de/para, sem sobrescrever a marcação |
| `REP_IMPORT_INVALID` | Conferir perfil/layout/CRC e integridade do arquivo; para sync, verificar rede, TLS e credenciais no servidor |
| `REP_FILE_TOO_LARGE` | Exportar fragmentos válidos pelo equipamento respeitando cadeia/NSR e o limite de 16 MiB |
| `HR_CONFLICT` | Conferir cadastro duplicado, vigências, fontes alteradas e ocorrências bloqueantes; reapurar quando necessário |
| `TIMESHEET_IMMUTABLE` | Não reabrir ou editar diretamente; encaminhar correção por processo governado |
| `HR_VALIDATION_ERROR` / `VALIDATION_ERROR` | Corrigir campos, intervalos, fuso, competência ou política |
| `HR_UNAVAILABLE` | Verificar composição da aplicação, banco e migrações antes de repetir |
| `INTERNAL_ERROR` | Preservar o correlation ID, verificar infraestrutura e rollback, consultar o estado antes de repetir e não divulgar payloads pessoais no chamado |

Em indisponibilidade do REP, retenha o AFD original e retome por NSR cadastrado.
Em falha transacional, consulte o SHA/resultado da importação e a versão do
espelho. Nunca apague evidências, desative triggers ou altere NSR para forçar
reprocessamento. Uma marcação tardia após fechamento é preservada e sinalizada
em `late_employee_ids`; não altera o espelho já fechado. Encaminhe a revisão ao
responsável de RH com correlation ID e evidência sob acesso restrito.

### Contingência operacional

1. **REP ou rede indisponível:** registre o incidente, responsável e último NSR
   recebido. Retenha os arquivos originais sob acesso restrito e retome a coleta
   oficial do equipamento quando a comunicação estiver restabelecida. Não gere
   horários sintéticos para preencher lacunas.
2. **Timeout com resultado desconhecido:** consulte as marcações e a versão do
   espelho. Reenvie a mesma evidência original; o SHA-256 e a chave
   `(company_id, rep_serial, nsr)` desduplicam o replay exato.
3. **NSR conflitante ou arquivo inválido:** separe a evidência e o correlation ID
   para investigação do responsável pela integração. Nenhuma parte do lote
   inválido deve ser aceita manualmente nem deve substituir a marcação existente.
4. **Falha de Audit/Outbox ou banco:** restabeleça a infraestrutura, confirme o
   rollback do estado e consulte a revisão antes de tentar novamente. Não
   publique `TimePeriodClosed` manualmente para simular um fechamento.
5. **Marcação tardia:** preserve a evidência, observe `late_employee_ids` e
   encaminhe revisão. Não reabra o espelho ou regrave o banco fechado por SQL.

### Pendências e limites do encerramento

| Identificador | Item | Estado | Responsável e evidência de liberação |
| --- | --- | --- | --- |
| HR-PILOT-001 | Equipamento real | PENDENTE | Integração/RH: modelo, firmware, identificação do estabelecimento e AFD real validado com comparação dos NSRs e horários |
| HR-PILOT-002 | Assinatura P7S | PENDENTE | Integração/Segurança: validação criptográfica, cadeia de confiança e testes com assinaturas válidas, inválidas e expiradas; até lá `NOT_PERFORMED` |
| HR-EVOLUTION-001 | AEJ e exportações legais | FORA DO SLICE | RH/Produto: contrato, leiaute e testes próprios antes de declarar entrega |
| HR-EVOLUTION-002 | Folha, férias, benefícios e regimes especiais | FORA DO SLICE | RH/Produto: backlog e regras específicos, sem inferência de folha pelo saldo físico |

O encerramento técnico cobre os Commits 222–226. O piloto com REP real depende
de HR-PILOT-001 e HR-PILOT-002; não se declara homologação integral da Portaria
671 a partir dos mocks. Métricas e auditoria final: [relatório de encerramento](hr-closure.md).

## Verificação de entrega

Os testes de `test_hr_api.py` usam PostgreSQL real; `test_hr_browser.py` percorre
o cockpit em Chromium desktop/mobile, replay AFD, bloqueios de ocorrência,
SoD, fechamento e ausência de token em armazenamento persistente. Capturas
sintéticas ficam em `test-results/hr-cockpit-desktop.png` e
`test-results/hr-cockpit-mobile.png`. Execute testes de migração apenas em base
isolada; não use a base operacional para downgrade de homologação.

### Evidências do Commit 225 — 28/11/2026

Validação executada na base isolada `erp_audit_225`:

- Suíte global: **2.548 testes aprovados**, incluindo Chromium e integrações reais.
- Cobertura global combinando linhas e branches: **92,13%**.
- Cobertura do RH combinando linhas e branches: **97,14%**.
- Domínio puro de RH: **100% de linhas e branches** (266 linhas, 92 branches).
- Mypy: **1.019 arquivos sem erros**. Ruff: `check .` aprovado.
- Alembic: **0063 (head)** e comparação global ORM/PostgreSQL sem drift.
- Um aviso preexistente de depreciação de `BlockingPortal` no Starlette/AnyIO.

Relatórios reproduzíveis da execução ficam em
`test-results/commit-225-global-coverage.json` e
`test-results/commit-225-global-coverage.xml`. Control iD foi validado com
transporte simulado; equipamento real e verificação P7S seguem sujeitos aos
limites de homologação descritos neste manual.
