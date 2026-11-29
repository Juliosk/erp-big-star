# ADR 0203 — Folha/DP: motor determinístico e tabelas de vigência

Status: aceito para a fundação pura do Commit 230, em 2026-11-29.

Evolução no Commit 231: a situação descrita abaixo é o registro da fundação 230. A persistência na Migration 0065 e o enriquecimento retrocompatível do evento estão especificados em [Payroll persistence](../payroll-persistence.md), com classificação explícita e sem estimar salário a partir de banco de horas. M20/M21 e os limites tributários não mudam.

## Contexto e decisão de governança

Payroll é uma extensão do **M20/RH**, conforme decisão explícita do responsável pelo ERP. **M21 permanece Analytics/BI**. O pacote `erp/modules/payroll` organiza o subdomínio de Folha/DP sem alterar a numeração corporativa ou o proprietário das marcações e apurações do RH.

Adotamos domínio Python puro, sem SQLAlchemy, FastAPI, Pydantic, acesso a arquivos, relógio, banco ou chamadas externas. A camada de aplicação usa exclusivamente contratos públicos do M1 para RBAC. Integrações futuras devem usar `payroll.contracts` e portas, nunca modelos privados de RH, MDM ou Financeiro. Persistência, APIs, integração eSocial e consumidores serão entregues em slices posteriores.

## Entradas, determinismo e limites

`PayrollInput` congela empresa (`company_id`), empregado, versão contratual, salário, divisor mensal, dias remunerados, política coletiva aprovada, catálogo de rubricas versionado, competência, data de pagamento, eventos variáveis identificados e histórico tributário pertinente. Não há busca implícita de políticas ou geração de identificadores dentro do motor. Todas as quantidades são `Decimal` finitos ou segundos inteiros; `float` não é aceito. O contexto Decimal de cálculo é novo e explícito, independente de precisão e traps do chamador.

`ClosedTimePeriodSnapshot` é um contrato enriquecido do consumidor. O evento **TimePeriodClosed atual não contém** horas extras classificadas 50%/100%, faltas, atrasos, DSR e salário contratual. Um adaptador futuro deverá obter estes dados de contratos públicos de leitura do RH e das políticas trabalhistas aprovadas. `bank_seconds` não se transforma automaticamente em horas extras pagas; horas compensadas não podem ser pagas novamente. O hash e a versão da competência fechada ficam preservados no holerite. Este commit não instala um consumidor de TimePeriodClosed.

Primeiro regime: mensalista urbano, salário proporcional por dias/30 e divisor mensal explícito. Extras 50% e 100% já vêm classificadas; não inferimos feriados ou percentuais a partir do calendário civil. Hora noturna urbana de 52min30s e adicional mínimo de 20%; extras noturnas consideram o adicional em sua base sem duplicar sua parcela já lançada. A remuneração mensal já inclui o DSR ordinário. DSR adicional incide somente sobre rubricas marcadas no catálogo, com dias úteis/de repouso informados pelo calendário trabalhista validado; eventual perda de DSR é entrada explícita do RH, não punição inferida pelo motor.

Verbas salariais: arredondamento HALF_UP para centavos por rubrica. INSS: truncamento DOWN em cada faixa marginal, incluindo bases prévias de outros vínculos RGPS informadas ao cálculo. FGTS: truncamento DOWN por base do trabalhador neste slice. IRRF: cálculo mensal por data de pagamento, base agregada dos pagamentos anteriores da mesma fonte/mês e compensação do IRRF já retido; valores tributários são truncados em centavos. O adaptador de produção deverá assegurar completude do histórico, categoria previdenciária, incidências e individualização no eSocial. Recolhimento inferior ao mínimo legal, compensações e restituições não são executados aqui. Excesso de retenção anterior resulta em zero a reter, exigindo tratamento próprio para restituição.

Rubricas reservadas não podem ter incidências reconfiguradas nem ser sobrescritas por eventos variáveis. Rubricas adicionais exigem definição explícita de natureza e incidências INSS/IRRF/FGTS/DSR; a etiqueta da verba não determina tributação. FGTS é encargo patronal, não desconto do líquido. Regra/aprovação de incidências deve ser revisada por DP antes do uso operacional.

## Tabelas verificadas e vigência fechada

`brazil_2026()` entrega snapshots imutáveis aplicáveis exclusivamente de 2026-01-01 a 2026-12-31:

- INSS empregado: faixas R$ 1.621,00 / 2.902,84 / 4.354,27 / 8.475,55, alíquotas 7,5% / 9% / 12% / 14%. Pelo truncamento faixa a faixa do MOS, o vetor deste motor atinge R$ 988,07 no teto; não usar tabelas de terceiros que arredondem cada faixa.
- IRRF mensal: isenção da base até R$ 2.428,80; demais faixas e parcelas a deduzir publicadas pela Receita. Dependente R$ 189,59; desconto simplificado R$ 607,20 como **alternativa**, nunca acumulado às deduções legais. Seleção automática da maior dedução disponível.
- Redução 2026 sobre **rendimentos tributáveis mensais antes das deduções**: até R$ 5.000,00 zera o imposto calculado; até R$ 7.350,00 usa `978,62 - 0,133145 × rendimento`, limitada ao imposto devido e a zero. Não aplicar a redução sobre a base já deduzida.
- FGTS empregado 8%; aprendiz 2%, explicitamente categorizado. Não inclui empregador doméstico ou outros regimes especiais.

INSS usa a competência; IRRF usa a data de pagamento. Pagamento de dezembro/2026 em janeiro/2027 falha com `PAYROLL_TABLE_NOT_APPLICABLE` até inclusão de tabela aprovada para 2027. Não extrapolar tabelas nem atualizar snapshots históricos após recálculo.

Fontes primárias consultadas em 2026-11-29:

- [INSS — contribuição mensal](https://www.gov.br/inss/pt-br/direitos-e-deveres/inscricao-e-contribuicao/tabela-de-contribuicao-mensal).
- [Receita — tabelas 2026](https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/tabelas/2026) e [exemplos da Lei 15.270/2025](https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda/tabelas/exemplos-de-aplicacao-da-lei-15-270-2025).
- [MOS eSocial S-1.3 consolidado até NO 07/2026](https://www.gov.br/esocial/pt-br/documentacao-tecnica/manuais/mos-s-1-3-consolidada-ate-a-no-s-1-3-07-2026.pdf), exemplos e regras de truncamento dos totalizadores S-5001/S-5003.
- [FGTS — regras](https://www.fgts.gov.br/Paginas/sobre-o-fgts/regras.aspx) e [CLT, arts. 59 e 73](https://planalto.gov.br/ccivil_03/decreto-lei/del5452compilado.htm).
- [MAFON 2025, pagamentos acumulados no mês](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/manuais/irrf/mafon-2025.pdf).

## DoR, DoD e exclusões

O regime contratual, a convenção coletiva, calendário DSR, classificação de extras, incidências e histórico de pagamentos/vínculos devem ser fornecidos por fontes autorizadas. Ausência de tabela válida bloqueia cálculo. Não cobrimos férias, 13º, rescisão, PLR, RRA, rural, categorias especiais, pensões judiciais automáticas, eConsignado, guias ou transmissão eSocial neste commit.

DoD do slice: testes unitários independentes com 100% de linhas e branches no domínio, SoD e isolamento de empresa; testes arquiteturais; Mypy/Ruff globais sem erros. Isto comprova a fundação de software, não homologação legal de folha operacional. Nenhuma migration, rota, pagamento ou integração real de equipamento/banco é introduzida. Alembic permanece em 0064.
