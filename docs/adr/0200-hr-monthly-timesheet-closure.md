# ADR 0200 — Fechamento mensal de ponto com segregação de funções

- **Status:** Accepted
- **Decisão:** Commit 222

## Serviços e atomicidade no Commit 224

`HrApplicationService` controla a unidade de trabalho. Os repositórios
compartilham a sessão PostgreSQL com Audit e Outbox. O fechamento emite
`TimePeriodClosed` com competência, vínculo, empresa, versão e hash das
fontes utilizadas. A operação bloqueia o vínculo durante a verificação das
fontes, gravação do espelho e dos lançamentos de banco de horas. Falhas
de Audit ou Outbox revertem todas essas gravações.

Preparador e autores de reapuração compõem a restrição de SoD. Um ator
independente com `hr.time_period.close` decide o fechamento. As permissões
continuam avaliadas junto ao escopo corporativo, e a aplicação deriva a
autoria do contexto autenticado.

O banco de horas exige acordo identificado e vigente na política.
`TimeBankAgreement` registra a modalidade e o prazo de compensação,
limitado ao mês corrente, a seis meses no acordo individual escrito ou a
doze meses no instrumento coletivo. Débitos exigem configuração expressa.
Jornadas que ultrapassem dez horas de trabalho ou duas horas de saldo
positivo exigem revisão antes do lançamento pelo fluxo inicial.

O saldo deste slice usa segundos decorridos, conforme a base definida na
fundação de ponto. A apuração preserva também a duração noturna equivalente
como fração exata para os contratos de folha. Cada lançamento registra
data de trabalho, vencimento e referência do acordo, com unicidade por
empresa, vínculo, competência e dia. O lançamento ocorre no fechamento.
O schema de suporte consta da Migration 0063.

[CLT, arts. 58, 59 e 73](https://www.planalto.gov.br/ccivil_03/decreto-lei/del5452compilado.htm)

## Decisão

`timesheet_closure` consolida a apuração de um vínculo em uma competência.
A competência começa no primeiro dia do mês. O fechamento exige um
resultado para cada dia coberto pelo vínculo, incluindo dias de descanso,
sem datas duplicadas, sem reaproveitar a mesma batida e sem prorrogação
noturna pendente. Uma jornada cruzando a virada do mês pertence à data
operacional de início. Afastamentos, omissões e ajustes ainda exigem
tratamento em uma etapa futura antes do fechamento.

A preparação e o fechamento são feitos por atores distintos. Quem
preparou o espelho ou lançou ajustes na competência fica impedido de
fechá-la. O domínio retorna um novo espelho fechado e rejeita um segundo
fechamento do mesmo snapshot. A aplicação deverá derivar o ator do
contexto autenticado e carregar os autores de preparação e ajustes da
trilha auditável.

O RBAC usa a convenção corporativa de três segmentos. Todas as permissões
abaixo são restritas e exigem escopo de empresa ou grupo autorizado. Um
acesso limitado à filial não habilita uma operação de RH sobre toda a empresa.

| Permissão | Uso |
| --- | --- |
| `hr.employee.read` | Consultar vínculos |
| `hr.contract.manage` | Administrar vínculos |
| `hr.time_schedule.manage` | Administrar horários contratuais |
| `hr.time_punch.read` | Consultar marcações originais |
| `hr.time_punch.ingest` | Ingerir marcações do REP |
| `hr.time_adjustment.create` | Registrar ajuste auditável |
| `hr.time_period.read` | Consultar competências |
| `hr.time_period.close` | Fechar competência sob SoD |

A persistência futura deve versionar o espelho, verificar concorrência no
fechamento e registrar ator, data, versão de política e trilha na mesma
transação. Uma integração futura de folha poderá consumir
`TimePeriodClosed` pelo Outbox. Reaberturas exigem fluxo próprio de revisão
com preservação da versão fechada.
