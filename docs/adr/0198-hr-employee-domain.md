# ADR 0198 — Vínculo de trabalho no M20

- **Status:** Accepted
- **Decisão:** Commit 222

## Contexto

A arquitetura corporativa separa pessoa, vínculo empregatício e usuário do
ERP. Um usuário com acesso ao RH pode atuar sobre vínculos de outras pessoas
dentro das empresas autorizadas.

## Decisão

`Employee` representa um vínculo imutável escopado por `company_id`. O
`employee_id` identifica o vínculo e `person_id` referencia a pessoa. A
matrícula deve ser única por empresa na persistência futura. A admissão e o
desligamento são datas locais inclusivas para a apuração. Uma nova admissão
da mesma pessoa cria outro vínculo e preserva o anterior.

O domínio mantém nome legal, matrícula e datas do vínculo. A resolução de
identificadores externos do REP para o vínculo válido na data da batida
pertence ao adaptador e à aplicação. A resolução deve usar a empresa e a
vigência cadastral. CPF, biometria, salários e dados bancários têm acesso
separado e ficam fora desta fundação. Os fluxos de auditoria devem evitar
dados pessoais desnecessários.

A aplicação usa os contratos públicos do M1 para RBAC e escopo por empresa.
`hr.employee.read` permite consultar vínculos. `hr.contract.manage` governa
admissão e desligamento. O pacote de domínio usa a biblioteca padrão.
