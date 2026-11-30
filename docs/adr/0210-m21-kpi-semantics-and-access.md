# ADR 0210 — Catálogo semântico determinístico do M21, versão 1

Status: fundação do Commit 237. Complementa [ADR 0209](0209-m21-read-only-analytics-boundaries.md).
As fórmulas abaixo são definições gerenciais versionadas, não nova apuração tributária,
contábil ou trabalhista. Fonte incompleta não vira zero ou estimativa de faturamento.

## Precisão e disponibilidade

Python Decimal exato; float é rejeitado. Entradas monetárias até 4 casas, quantidades
até 6; limites explícitos. Contexto local de 50 dígitos/ROUND_HALF_UP independe da
precisão, arredondamento e traps do chamador. Somar antes de arredondar: moeda com
4 casas e percentuais com 6. Não somar moedas nem fazer FX ou conversão de UOM implícitos.

KPI contém escopo, código, definition_version=1, dimensões imutáveis, valor e issues.
AVAILABLE: valor Decimal. INCOMPLETE: value=None e lacuna explícita. UNDEFINED:
denominador zero ou negativo, value=None. Ausência de fonte é diferente de conjunto
explicitamente completo e vazio: este pode produzir total monetário zero; taxa 0/0
continua indefinida. Relatórios não possuem efeitos colaterais ou dados individuais.

## Comercial e margem

RevenueEntry representa deltas econômicos fiscais autorizados, em data de competência,
com order_id e canal B2B/Mercado Livre/Shopee/Nuvemshop/Other. O ID da evidência é o
identificador canônico do movimento/linha, não um ID de webhook reprocessável.
Devoluções em data posterior são deltas no período da devolução; não reescrevem o passado.
O normalizador exclui documentos rejeitados/denegados e preserva a versão válida no
cutoff ao tratar cancelamentos fiscais, com reversões explícitas quando cabíveis.
Uma mensagem de pedido cancelado, sozinha, não comprova estorno de receita fiscal.

| KPI | Fórmula / denominador |
| --- | --- |
| net_revenue | bruto − descontos − devoluções − tributos sobre venda |
| contribution | receita líquida − custo variável − taxas de canal − frete de saída |
| contribution_margin | contribuição / receita líquida positiva × 100; margem, não markup |
| average_ticket | receita líquida / pedidos distintos com bruto reconhecido > 0 na janela |
| cancellation_rate | pedidos cancelados / total de pedidos da coorte de criação × 100 |
| return_rate | pedidos devolvidos parcial/totalmente / total da coorte de criação × 100 |

Frete cobrado ao comprador integra o bruto fiscal normalizado; frete efetivamente
suportado pela empresa é custo separado. Crédito/reversão de desconto, tributo, custo
ou taxa deve chegar com sinal explícito do owner; não inverter automaticamente todas
as taxas numa devolução. Bruto e devoluções são não negativos. Valores líquidos e
contribuição podem ser negativos. Custos/taxas/frete desconhecidos anulam os KPIs de
contribuição, mas não apagam receita conhecida. Registros de pedido, sozinho, não são receita.

Ticket é de receita reconhecida na janela, não valor médio de cotações nem total vitalício
do pedido. Linhas da mesma venda não multiplicam o denominador. Taxas por coorte usam
o estado histórico conhecido no cutoff, uma ocorrência por pedido, e não misturam
denominador de faturados com cancelados não faturados. Coorte de pedidos e fluxo fiscal
possuem relógios próprios; adaptar a fonte corretamente é responsabilidade do ETL futuro.

Todos os KPIs comerciais são emitidos no total e por canal; não calcular margem global
pela média das margens individuais. Ausência de completude de uma fonte é issue própria.

## Produção MRP/MES

order_fulfillment_rate = OPs concluídas até a data planejada / OPs com vencimento no
período, excluindo canceladas, × 100. Atrasadas e abertas permanecem no denominador;
conclusão futura é rejeitada. A coorte usa data planejada, não data do apontamento.

scrap_rate = refugo / (produto bom final + refugo) × 100, para uma UOM explicitamente
selecionada. Não misturar KG e PC nem contar o mesmo produto bom em cada operação
intermediária. Os fatos são deltas de produto bom final e perda equivalente normalizados
pelo owner MES. Não inferir capacidade, OEE ou conversão física neste lote.

## Financeiro

payable_open/receivable_open = soma de saldos abertos no cutoff, já líquidos das
liquidações/estornos confirmados no owner. overdue_receivable inclui vencimento anterior
à data local do corte; vencimento hoje ainda não é inadimplente. delinquency_rate =
saldo vencido / saldo a receber aberto × 100. Não é taxa por número de clientes.
A posição usa period.end; as_of limita o conhecimento da evidência. Assim, setembro
e outubro não são comparados usando o mesmo saldo bancário atual como saldo histórico.

cash_position = soma de posições bancárias reais no cutoff, incluindo saldo negativo.
Não descontar novamente contas a pagar nem somar previsões sobre saldo já liquidado.
Não filtrar títulos vencidos antes do início do período: são posições, não fluxos.
Fonte de recebíveis ou banco indisponível gera issue UNAVAILABLE; fonte parcial gera
INCOMPLETE. Não converter NF-e ou venda paga de marketplace em dinheiro bancário.

## RH e Folha M20

payroll_cost = proventos brutos da folha fechada + encargos patronais efetivos conhecidos;
não usar líquido do holerite nem apenas descontos do empregado como se fossem encargos.
payroll_revenue_ratio = esse custo / receita líquida total positiva da mesma empresa,
competência e cutoff × 100. Exige métrica geral, sem filtro de canal. Encargos não
disponíveis impedem o custo completo e a razão; não se extrapola tabela legal no BI.

overtime_rate = minutos físicos de horas extras autorizadas / minutos totais trabalhados
(incluindo extras) × 100. Inclui extras destinadas ao banco de horas; não confundir com
somente as horas pagas nem com hora noturna reduzida. As duas fontes são independentes.
O engine exige meses-calendário completos (ou conjunto de meses); não rateia folha
mensal para uma semana. Fonte fechada/tempo autorizado são pré-condições do normalizador.

## Comparativos temporais

Mesmo código, versão, moeda, empresa, timezone e dimensões; períodos ordenados, sem
sobreposição, com cutoff anterior não posterior ao atual. Comparar períodos com igual
duração ou igual número de meses-calendário completos: fevereiro e janeiro são comparáveis.
Não preencher fonte ausente com zero nem dividir receita mensal por dias implicitamente.

Variação absoluta = atual − anterior, na unidade original; para taxas, pontos percentuais.
Variação relativa = (atual − anterior) / abs(anterior) × 100, inclusive baseline negativa.
Baseline zero preserva delta absoluto e deixa percentual indefinido (BASELINE_ZERO).
Baseline/atual incompletos preservam issues e anulam as variações, sem sucesso fictício.

## Permissões e aplicação futura

Registro oficial: analytics.dashboard.read, analytics.self_service.use,
analytics.metric.manage, analytics.metric.activate, analytics.target.manage, analytics.budget.manage,
analytics.alert.manage. Leituras deste slice: analytics.commercial.read,
analytics.manufacturing.read, analytics.finance.read, analytics.hr.read e analytics.margin.read.
Financeiro/RH/margem: MFA nível 3; self-service governado: nível 2; gestão crítica: nível 3.
Dashboard isolado não autoriza dados de nenhuma área. require_report deriva os grants
dos códigos realmente presentes, exige empresa/grupo M1 e impede expansão de filial.
Relatórios com peso da folha exigem HR e comercial; contribuição exige comercial e margem.
Nenhuma permissão analytics.* concede escrita em títulos, NF-e, estoque ou folha.
