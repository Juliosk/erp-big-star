# ADR 0200 — Fechamento mensal de ponto com segregação de funções

- **Status:** Accepted
- **Decisão:** Commit 222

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
