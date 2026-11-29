# ADR 0201 — MDM e parceiros de negócio composicionais

- Status: Accepted — roadmap MDM + Folha/DP autorizado pelo usuário.
- Entrega: Commit 227 — fundação pura; sem migration, persistência ou API neste lote.
- Continuação: Commit 228 — persistência PostgreSQL conforme [contrato operacional](../master-data-persistence.md).
- Continuação: Commit 229 — serviços, APIs e cockpit conforme [runbook MDM](../master-data-runbook.md).
- Contexto: `erp/modules/master_data`, separado de RH, CRM, Compras e Financeiro.

## Decisão e ownership

`BusinessPartner` representa uma identidade cadastral dentro de `company_id`.
Cliente, fornecedor, transportadora e representante são papéis composicionais
(`CUSTOMER`, `SUPPLIER`, `CARRIER`, `REPRESENTATIVE`), não subclasses nem quatro
cópias da mesma identidade. Um parceiro deve possuir ao menos um papel.
As atribuições são conjuntos imutáveis; conceder um papel já existente é no-op.
Retirar o último papel exige outro processo, não cria parceiro inválido.

O MDM é o owner da nova identidade canônica, endereços e vínculos bancários.
M14/CRM continua responsável por comportamento comercial/segmentação de clientes;
M6/Procurement por qualificação de fornecedores, requisições e compras; os owners
de logística e comissões conservam suas regras operacionais. M12 conserva títulos,
pagamentos, retornos e liquidação; M20 conserva vínculo, ponto e fechamento de RH.
Nenhuma dessas autoridades é transferida por conveniência ao cadastro unificado.

Os cadastros já homologados permanecem autoridades operacionais até um cutover
futuro aprovado. Este commit não altera seus IDs, tax IDs, regras ou tabelas e
não cria dual write. O MDM inicia sem espelhamento automático. A futura migração
passará pelo M23, com de/para explícito por empresa/owner/ID de origem, detecção
de conflitos, reconciliação e estratégia de rollback. A extensão arquitetural
foi autorizada pelo roadmap e é registrada por esta ADR; não se inventa novo
número M1–M23 para o pacote `master_data`.

A auditoria do checkout encontrou validação numérica de documentos em
Administração, Clientes, Fornecedores e nos snapshots bancários de Financeiro.
O suporte alfanumérico deste commit pertence ao novo domínio MDM. A futura
integração deverá tratar essa compatibilidade explicitamente, sem remover
letras, regravar históricos ou declarar os cadastros anteriores migrados.

## Invariantes puras

- Agregados e VOs usam dataclasses congeladas, tuplas/frozensets e UUIDs não nulos.
- CPF usa dois dígitos de módulo 11; CNPJ aceita o formato numérico e o
  alfanumérico, com doze posições de base e duas numéricas de verificação.
  A conversão de caracteres para o cálculo segue ASCII menos 48. Sequências
  repetidas e caracteres Unicode parecidos com dígitos são rejeitados.
- Identidade estrangeira exige país diferente de BR e registro explícito;
  não é convertida em CPF/CNPJ artificial. Validade algorítmica não confirma
  situação cadastral na Receita, existência ou identidade civil do titular.
- CNPJ exige regime tributário informado: códigos CRT 1, 2, 3 ou 4. CPF e
  registro estrangeiro usam `NOT_APPLICABLE`. A informação é declaratória;
  M11 continua owner da decisão e dos snapshots tributários das operações.
- Endereços brasileiros exigem UF reconhecida e CEP de oito dígitos. País usa
  sintaxe alpha-2; CEP, país e endereço não são consultados em serviço externo.
- `PartnerAddress` possui `company_id` e `partner_id`. IDs/códigos são únicos
  no agregado, com no máximo um endereço principal por uso.
- Estados: `ACTIVE`, `INACTIVE`, `BLOCKED`. Sair de bloqueado para inativo
  diretamente é recusado; há reativação explícita. Toda alteração efetiva gera
  uma nova versão; operações sem mudança retornam o mesmo objeto.
- A identidade fiscal não é alterada por `update_master`. Correção, merge e
  deduplicação entre agregados exigem caso de uso governado posterior.

## Fronteiras e integração futura

O domínio importa somente biblioteca padrão e seu próprio domínio. Não há
SQLAlchemy, Pydantic, FastAPI, I/O, ORM ou imports de entidades privadas de outros
owners. A aplicação usa os contratos públicos de autorização do M1. Os demais
owners deverão usar contratos públicos explícitos do MDM, a definir no slice de
integração; não importar `master_data.domain` ou seus futuros repositórios.

Persistência futura: schema dedicado `master_data`, unicidade de identidade por
`(company_id, country_code, identity_kind, identity_value)`, filhos com FKs
compostas e concorrência otimista por `version`. Nenhuma unicidade global entre
empresas é inferida. Não se cria FK física cross-domain neste lote.

No Commit 228 essa persistência passa a existir. A referência corporativa
`business_partner.company_id → admin.company.id` segue a convenção M1 de tenant
com `RESTRICT`. Os demais vínculos permanecem internos ao MDM, compostos por
`company_id`; não há FKs nem importações privadas para owners operacionais.

Serviços futuros controlarão transação, idempotência, Audit e Outbox no mesmo
boundary. Snapshots históricos de pedidos, documentos fiscais e pagamentos não
serão reescritos após uma alteração cadastral. Eventos e APIs terão contratos
versionados antes da integração; este commit não publica mensagens.

## RBAC

| Permissão | Finalidade |
| --- | --- |
| `mdm.partner.read` | Consultar o cadastro canônico dentro da empresa |
| `mdm.partner.create` | Criar um parceiro |
| `mdm.partner.update` | Atualizar dados mestre e regime declarado |
| `mdm.partner.role_manage` | Administrar papéis composicionais; nível 3 |
| `mdm.partner.status_manage` | Administrar estados e bloqueios; nível 3 |

Todas são RESTRICTED. Default deny e escopo corporativo autorizado são
obrigatórios, inclusive em consultas. Um grant restrito à filial não autoriza
ler dados canônicos de toda a empresa. Dev Auth recebe os códigos apenas nos
defaults já restritos a local/test. A ADR 0202 detalha os acessos bancários.

## Critérios de aceite

Testes puros em `tests/unit/modules/master_data/domain/` devem cobrir 100% das
linhas e branches, com vetores independentes de CPF/CNPJ, imutabilidade, papéis,
regimes, endereços, tenant e versões. Testes arquiteturais impedem acoplamento
entre owners; RBAC cobre ausência de permissão, scope e step-up. Mypy e Ruff
devem passar em todo o projeto.

## Referência oficial

[Receita Federal — manual de cálculo do DV do CNPJ alfanumérico](https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/documentos-tecnicos/cnpj/manual-dv-cnpj.pdf).
Vetor publicado: `12.ABC.345/01DE-35`. A implementação do domínio não depende de
conexão com a Receita para validar os dígitos.

[Portal NF-e — NT 2024.001, inclusão do CRT 4 para MEI](https://www.nfe.fazenda.gov.br/portal/informe.aspx?AspxAutoDetectCookieSupport=1&Informe=jdud5BY4gT4%3D&ehCTG=false).
O MDM registra o regime declarado; seu cadastro não confirma enquadramento na SEFAZ.

## Evidências do Commit 227 — 28/11/2026

| Gate | Resultado |
| --- | --- |
| Suíte focada MDM | 138 testes aprovados: domínio, RBAC e fronteiras |
| Cobertura de todo o pacote `master_data` | 100% de linhas e branches: 364/364 statements e 120/120 branches |
| Regressão unitária/arquitetural do ERP | 2.035 testes aprovados |
| Mypy global | 1.037 arquivos sem erros em `erp tests migrations` |
| Ruff global | `ruff check .` aprovado |
| Persistência | Sem nova migration, ORM, repositório ou escrita em banco neste commit |

A execução unitária apresenta somente o aviso preexistente de depreciação
`anyio.abc.BlockingPortal` do Starlette. PostgreSQL/Chromium não foram
reexecutados neste lote de domínio puro; os resultados de integração do Commit
226 permanecem históricos, não são apresentados como nova execução.

Comandos reproduzíveis:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit/modules/master_data --import-mode=importlib --cov=erp.modules.master_data --cov-branch --cov-fail-under=100 --cov-report=term-missing --cov-report=json:test-results/commit-227-mdm-coverage.json -q
.\.venv\Scripts\python.exe -m pytest tests/unit --import-mode=importlib -q
.\.venv\Scripts\python.exe -m mypy erp tests migrations
.\.venv\Scripts\python.exe -m ruff check .
```
# Adendo do Commit 232 — papel Colaborador

O papel composicional EMPLOYEE permite vincular colaboradores RH à própria identidade
MDM sem classificá-los como fornecedores. A Folha valida CPF/titularidade e congela as
versões do parceiro e conta mediante aprovação independente. O MDM conserva a propriedade
das contas/PIX e validações. A migration 0066 amplia o check de papéis; seu downgrade
recusa referências EMPLOYEE existentes em vez de apagá-las.
