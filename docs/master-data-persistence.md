# MDM — Persistência PostgreSQL (Commit 228)

Data: 28/11/2026. Implementa a persistência das ADRs [0201](adr/0201-mdm-business-partners.md)
e [0202](adr/0202-mdm-banking-and-pix.md). Os cadastros operacionais anteriores
continuam com seus respectivos owners; não há migração de registros nem dual write.

## Modelo e isolamento

Migration `0064`, após `0063`, cria cinco tabelas no schema `master_data`:

| Tabela | Responsabilidade / identidade |
| --- | --- |
| `business_partner` | Raiz; PK `(company_id, id)`; documento único por empresa, país e tipo |
| `business_partner_role` | Papéis composicionais; PK `(company_id, partner_id, role)` |
| `partner_address` | Endereços contidos; código único por parceiro; um principal por uso |
| `bank_account` | Raiz; PK `(company_id, id)`; coordenadas únicas por empresa e tipo de conta |
| `pix_key` | Chaves contidas; valor canônico único por empresa, inclusive em contas inativas |

Todas as referências entre tabelas MDM incluem `company_id`. A FK da conta inclui
também tipo, país e valor do documento do parceiro, impedindo a troca silenciosa
do titular. A única referência externa é `business_partner.company_id` para o
cadastro corporativo M1 (`admin.company`), com `RESTRICT`, seguindo a convenção
de tenant do monólito. Não há FK para clientes, fornecedores, RH ou Financeiro,
nem importação de seus modelos pelos adaptadores MDM.

As posições de endereços e PIX preservam a ordem das tuplas no round-trip.
Papéis são conjuntos; não dependem de ordem. Constraints conferem estrutura,
enumerações, versão positiva, referências e unicidade. Triggers diferidos
`mdm_partner_requires_role` e `mdm_partner_retains_role` impedem concluir a
transação com parceiro sem papel, permitindo substituir a coleção atomicamente.
CPF/CNPJ e regras semânticas continuam sendo validados pelos VOs puros.

## Portas, repositórios e unidade de trabalho

Portas: `application/repositories.py`. Adaptadores:
`BusinessPartnerRepository` e `BankAccountRepository`, ambos construídos com
uma `AsyncSession` e `company_id` explícito. `add`, `get`, `list`, `save` e
`delete` operam apenas nesse tenant. A versão da raiz governa toda a coleção.

- `list` de parceiros filtra por `PartnerRole`, `TaxIdentity` e `PartnerStatus`.
  O documento é um VO canônico completo, incluindo país/tipo.
- `list` de contas filtra por parceiro, status e `PixKey` canônica.
- Paginação: `limit` de 1 a 100, `offset` inteiro não negativo; ordenação estável.
  A paginação seleciona raízes antes dos joins, sem cortar coleções.
- Leituras comuns usam um único statement PostgreSQL para raiz e filhos,
  evitando versões híbridas entre consultas separadas no nível READ COMMITTED.
- `save` exige `expected_version` e versão do candidato estritamente superior.
  O UPDATE compara empresa, ID, versão e identidade imutável; apenas um escritor
  concorrente vence. Remoção também exige a versão esperada.
- Contas revalidam o parceiro atual sob lock `FOR UPDATE` antes de add/save:
  mesma empresa, mesmo titular e parceiro ativo, conforme o contrato do domínio.
- `get` inacessível retorna `None`; uma mutação sem correspondência retorna
  o mesmo conflito de versão para ID ausente, externo ou obsoleto.

Os repositórios executam SQL/flush, sem `commit()`, `rollback()`, `begin()` ou
savepoints próprios. O chamador deve abrir a transação e revertê-la após falha.
Os testes comprovam invisibilidade antes do commit e rollback de criação,
atualização e remoção de ambas as raízes e seus filhos.

| Exceção pura | Código | Uso |
| --- | --- | --- |
| `MasterDataScopeError` | `MDM_SCOPE_VIOLATION` | Agregado/conta fora do contexto ou parceiro inacessível |
| `MasterDataConflictError` | `MDM_CONFLICT` | Violação de unicidade ou integridade referencial |
| `MasterDataVersionConflictError` | `VERSION_CONFLICT` | Versão obsoleta, identidade alterada ou registro ausente |

Mensagens públicas não incluem documento, conta ou chave PIX. A camada futura
de aplicação/HTTP fará a tradução para Error Contract e aplicará RBAC/MFA.
Este lote não expõe endpoints nem publica eventos: Audit/Outbox e idempotência
de comandos permanecem no boundary da futura aplicação.

`delete` remove a raiz cadastral e apenas seus filhos contidos. Um parceiro com
conta vinculada é protegido por `RESTRICT`; a conta deve ser tratada antes.
Não existe limpeza em cascata de históricos operacionais de outros módulos.
Essa porta de persistência não constitui uma autorização de exclusão via API.

## Limites bancários homologados

Mantida a decisão: **validação estrutural agora; DVs por banco depois**.
Zeros à esquerda são preservados; não há truncamento nem inferência de DV.
Índices únicos separados cobrem coordenadas COMPE e ISPB quando informados,
ignorando os campos de DV na identidade da conta. Sem catálogo institucional,
não se infere equivalência entre uma conta informada somente por COMPE e outra
somente por ISPB, nem se confirma correspondência COMPE/ISPB, titularidade DICT
ou existência da conta. Nada deste lote habilita pagamentos.

## Validação segura

Os testes foram executados na base **isolada `erp_audit_228`**, criada no
PostgreSQL local do Docker. A base operacional não recebeu a migration neste
lote. Não execute testes de downgrade em uma base com dados operacionais:
o downgrade remove as cinco tabelas MDM; reversibilidade de schema não é backup.

```powershell
$env:POSTGRES_DB = 'erp_audit_228'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/integration/test_master_data_repository.py tests/integration/test_master_data_schema.py -q
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/unit/modules/master_data tests/integration/test_master_data_repository.py tests/integration/test_master_data_schema.py tests/integration/test_triple_track_schema.py::test_migration_head_matches_erp_orm_across_schemas --cov=erp.modules.master_data --cov-branch --cov-report=term-missing -q
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib tests/unit -q
.\.venv\Scripts\python.exe -m mypy erp tests migrations
.\.venv\Scripts\python.exe -m ruff check .
```

A prova de alinhamento completo é o `compare_metadata` com todas as mappings
registradas, `include_schemas`, comparação de tipos e defaults. O teste global
registra explicitamente o MDM mesmo quando executado sozinho. `alembic check`
sem registrar todas as mappings não substitui essa prova.

O teste de schema executa `0064 → 0063 → 0064`, repete `upgrade head`, verifica
FKs/PKs/triggers e ausência de drift em todo o ERP. Testes de repositório cobrem
CRUD, filtros/paginação, CNPJ alfanumérico/CPF/exterior, duplicidades locais,
mesmos IDs/documentos em empresas distintas, SQL cross-tenant, titular inválido,
concorrência entre conexões independentes e transações do chamador.

## Evidências de entrega — 28/11/2026

| Gate | Resultado executado |
| --- | --- |
| Regressão unitária/arquitetural de todo o ERP | 2.037 testes aprovados |
| Suíte focada MDM + comparação global de schema | 157 testes aprovados |
| Falha adicional de filhos e rollback da raiz | 1 teste PostgreSQL aprovado separadamente |
| Total PostgreSQL deste lote | 19 testes: repositórios, reversão e comparação global |
| Domínio puro MDM | 100% de linhas e branches: 345 statements e 120 branches |
| Pacote MDM completo | 99,88% com branches: 650/650 statements; 165/166 branches |
| Mypy global | 1.046 arquivos sem erros em `erp tests migrations` |
| Ruff global | `ruff check .` aprovado |
| Alembic e drift | `0064 (head)` na base isolada, reversão comprovada, diferença ORM/PostgreSQL vazia |

As contagens de testes unitários e focados se sobrepõem; não devem ser somadas
como se fossem uma suíte global independente. A suíte global de integração e
Chromium não foi reexecutada neste lote de persistência. O único aviso da
regressão unitária é a depreciação preexistente de `anyio.abc.BlockingPortal`
no Starlette. A única saída de branch não exercitada no pacote é a leitura de
uma raiz sem nenhum papel durante uma transação ainda incompleta; as constraints
diferidas impedem persistir esse estado no commit.

Evidências locais (ignoradas pelo Git):
`test-results/mdm-228-tests.xml`, `test-results/mdm-228-child-rollback.xml`,
`test-results/mdm-228-coverage.json` e `test-results/commit-228-unit.xml`.
