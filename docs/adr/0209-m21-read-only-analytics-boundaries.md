# ADR 0209 — M21 Analytics/BI e isolamento da operação

Status: implementação de fundação no Commit 237. M21 é Analytics/BI; RH/Folha
permanece M20. Fontes: Etapas 1 §19, 2 §67–69, 4 §9, 5 §74 e 10 §122.

Evolução no Commit 238: a persistência separada e o read model abaixo projetados
foram implementados com duas cadeias Alembic 0069, sem instalar BI no OLTP.
As descrições de ausência de infraestrutura neste ADR registram o recorte histórico
do Commit 237. Estado atual, comandos e limites: [runbook M21](../analytics-persistence-runbook.md).

## Fronteira e persistência futura

M21 é consumidor analítico não crítico. Não participa do boundary transacional dos
módulos e não é dependência síncrona de venda, fiscal, estoque, fabricação ou folha.
Não corrige dados operacionais. Falha/atraso do BI não bloqueia a operação.

O componente persistente futuro será PostgreSQL **fisicamente separado**, banco
`erp_analytics`, com dim/fact/semantic/analytics_admin, credenciais e pool próprios.
Não criar schema analytics no OLTP como substituto desse isolamento. Dimensões SCD2,
fatos, watermarks e snapshots mensais imutáveis seguirão a Etapa 2. Neste commit não
há banco analítico, ORM, migration, API, worker, consumer, UI ou consulta ao OLTP.
Head operacional continua 0068. Essa ausência é escopo do lote, não pipeline homologado.

Ingestão futura: eventos corporativos pós-commit Outbox → RabbitMQ → Inbox idempotente
do BI, versões monotônicas, reprocessamento e carga histórica governada/read-only.
Eventos fora de ordem não podem fazer um estado antigo prevalecer. Normalizadores
autorizados traduzirão contratos públicos dos owners para fatos imutáveis do M21.
Sem imports de infraestrutura cross-domain, joins operacionais em rotas analíticas,
dual-write ou alteração de eventos já emitidos. O domínio só aceita Python stdlib.

## Escopo, moeda e tempo

Cada AnalyticsScope possui company_id único, moeda explícita, período inclusivo,
timezone IANA da empresa e cutoff UTC consciente. O fim do período não ultrapassa a
data local desse cutoff. Não há consolidação multiempresa ou câmbio implícitos.
Fatos de outra empresa/moeda são rejeitados mesmo fora da janela. A posição de banco
e títulos exige a data exata de corte, incluindo vencidos de períodos anteriores.

FactSet declara completude explicitamente e aceita uma versão por identidade canônica
(owner, id). Duplicação é erro, nunca soma nem eleição de "último" por ordem da lista.
Fluxos filtram data de negócio e conhecimento até cutoff. Posições recusam evidência
posterior ou snapshots desatualizados. A posição usa o fim do período; as_of limita
o conhecimento e pode ser posterior para evidências autorizadas recebidas com atraso.
Adapters futuros devem fornecer a versão
histórica correta e marcar fonte incompleta se ela não estiver disponível.

Nenhum parser/raw webhook é autoridade financeira do M21. Receita vem de deltas
fiscais autorizados, pedidos/coortes do owner comercial, produção do MRP/MES, saldos
financeiros do owner, folha fechada e tempo autorizado do M20. Não transformar cotação,
pedido, faturamento ou valor de remessa em recebível liquidado ou saldo bancário.
Recebíveis ainda ausentes no checkout são lacuna explícita, sem criar um módulo
fictício nem remapear a numeração da arquitetura. Encargos patronais ausentes também
não são estimados pelo BI. Fórmulas e granularidade: [ADR 0210](0210-m21-kpi-semantics-and-access.md).

## Segurança

Empresa/grupo autorizado no M1 e row-level security são obrigatórios no banco analítico
futuro; company_id nunca vem apenas de um filtro visual. Neste lote, o domínio rejeita
mix de tenants e AnalyticsAuthorization aplica M1 por relatório. Escopo apenas de filial
não autoriza métricas da empresa inteira. Repositórios/RLS ainda não são entregues.

Permissões da Etapa 5 são registradas, com leituras granulares de comercial, manufatura,
financeiro, RH e margem. Dashboard/read não autoriza seções sensíveis. Financeiro,
RH e margem exigem MFA nível 3; peso da folha sobre receita exige também leitura
comercial por permitir inferir o denominador. Campos restritos devem ser omitidos ou
o relatório negado; nunca expostos como zero. O lote atual só entrega o gate, sem APIs.

Fatos e resultados são imutáveis; repr não mostra valores de evidência/KPIs. Não incluir
CPF, salário individual, credencial, PIX ou XML em logs/telemetria analítica. Agregação
RH não autoriza drill-down individual; regras de cohorts mínimos/exports exigem projeto
específico. Gestão futura de métricas/targets/budgets/alerts só escreve metadados M21,
com governança, Audit/Outbox e versões; nenhuma dessas permissões autoriza corrigir OLTP.

## Evidências de validação — Commit 237

Execução local concluída em 29/11/2026 (America/Sao_Paulo):

- 89 testes focados M21 aprovados; domínio com 384 statements e 112 branches,
  todos cobertos (100% linhas e branches). Na suíte global, o pacote M21 completo
  também atingiu 100%: 409 statements e 118 branches.
- Suíte global: 3.589 testes aprovados, zero falhas, erros ou skips; uma advertência
  preexistente de depreciação Starlette/AnyIO. Cobertura combinada com branches:
  92,36%; linhas: 94,35% (38.305/40.597); branches: 83,65% (7.771/9.290).
- Mypy sem inconsistências em 1.215 arquivos; Ruff aprovado em erp/tests/migrations/scripts.
- Alembic permanece 0068 (head), sem nova migration. O runner criou e removeu
  apenas seu banco descartável; não alterou o banco operacional do usuário.

Comandos de reprodução, a partir da raiz do repositório:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest --import-mode=importlib tests/unit/modules/analytics --cov=erp.modules.analytics.domain --cov-branch --cov-fail-under=100
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_analytics
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_analytics.py
.\.venv\Scripts\python.exe -m ruff check erp tests migrations scripts
.\.venv\Scripts\python.exe -m alembic heads
```

Artefatos locais ignorados pelo Git: `test-results/commit-237-domain.log`,
`commit-237-domain.xml`, `commit-237-domain-coverage.json`, `commit-237-global.log`,
`commit-237-global.xml` e `commit-237-global-coverage.json`, todos em `test-results/`.
O runner global inclui as regressões Chromium existentes; este lote não cria tela BI.
A prontidão registrada é da fundação pura e do controle de acesso. Banco analítico
separado, ingestão, persistência, APIs e visualização permanecem para os próximos lotes.
