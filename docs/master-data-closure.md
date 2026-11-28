# Encerramento técnico MDM — Commits 227–229

O bloco MDM reúne domínio puro (227), persistência PostgreSQL (228) e aplicação,
REST, cockpit e operação (229). Os gates técnicos abaixo foram concluídos em
28/11/2026. Entregue para homologação local; não declara cutover de cadastros produtivos.

Contratos: [ADR 0201](adr/0201-mdm-business-partners.md),
[ADR 0202](adr/0202-mdm-banking-and-pix.md),
[persistência](master-data-persistence.md) e [runbook](master-data-runbook.md).

## Escopo entregue

- Parceiros com papéis composicionais, identidade fiscal normalizada, endereços
  por empresa e estados ACTIVE/INACTIVE/BLOCKED.
- Contas do próprio titular, estrutura COMPE/ISPB e PIX; leitura mascarada e
  detalhe restrito por `mdm.banking.read_sensitive` + nível 3.
- Serviços sem FastAPI/SQLAlchemy, portas de transação e Audit/Outbox atômicos.
- APIs `/api/v1/master-data/*`, ETag/If-Match, Error Contract e no-store.
- Cockpit `/ui/master-data/cockpit`, desktop/mobile, token só em memória.
- Homologação manual com `DEV_AUTH_AUTHENTICATION_LEVEL=LEVEL_3` explícito em
  local/test; padrão `LEVEL_1`, sem habilitar Dev Auth em staging/produção.
- Regressão global, schema `0064 (head)`, comparação ORM/PostgreSQL sem drift e
  testes de conformidade documental.

## Limites e sequência

Sem dual write, migração M23 ou alteração dos owners legados. Validação
estrutural de dados bancários, com DVs institucionais e DICT pendentes. O MDM
não executa pagamentos. Folha/DP permanece FORA DO SLICE até DoR específico
de integração com RH/M20 e Financeiro/M12, sem presumir eSocial homologado.

A simulação local não comprova MFA real nem dispensa permissões ou tenant.
O teste com o Dev Resolver oficial demonstra `STEP_UP_REQUIRED` no nível 1 e
criação autorizada no nível 3. A configuração `.env` operacional não foi alterada.

## Correção identificada pela auditoria global

O teste legado `test_matching_governance.py` comparava a sequência de Audit sem
ordenação SQL. A execução global expôs retorno invertido apesar de decisões e
eventos corretos. A consulta de evidências passou a ordenar por `occurred_at, id`,
preservando a verificação de sequência e as regras de SoD. Nenhuma regra de
negócio Matching/M22 foi alterada.

## Indicadores finais

| Gate | Resultado executado |
| --- | --- |
| Suíte global ERP | 2.780 testes aprovados: 2.073 unitários/arquiteturais e 707 de integração |
| Cobertura global combinada (linhas + branches) | 92,37% |
| Linhas globais | 33.891/35.808, ou 94,65% |
| Saídas de branches globais | 6.608/8.036, ou 82,23% |
| Pacote MDM completo | 99,92% combinados; 1.083/1.083 statements e 221/222 branches |
| Domínio puro MDM | 100% de linhas e branches: 347 statements e 120 branches |
| Runbook | 29 testes de conformidade: rotas, RBAC, eventos, OpenAPI e limites operacionais |
| Chromium MDM | 2 testes, cobrindo desktop/mobile, acesso negado, concorrência, empresa e token |
| Mypy global | 1.059 arquivos sem erros em `erp tests migrations` |
| Ruff global | `ruff check .` aprovado |
| Alembic final | `0064 (head)`, sem migration adicional no Commit 229 |
| ORM/PostgreSQL | Diferença vazia em todos os schemas; verificação final adicional aprovada após a suíte |

O único aviso global é a depreciação preexistente de `anyio.abc.BlockingPortal`
no Starlette. A única saída de branch não exercitada no MDM é a hidratação de
um parceiro sem papel durante transação incompleta; as constraints diferidas
impedem persistir esse estado no commit. Não foram adicionadas exclusões de
cobertura para alcançar os indicadores.

As execuções usam apenas dados sintéticos em base isolada. Não houve execução
de pagamentos, validação DICT, migração legada ou escrita na base operacional.

## Comandos de reprodução

Ambiente de auditoria: `erp_audit_229`, PostgreSQL local do Docker. Nenhum
downgrade desta validação deve ser executado sobre a base operacional.

```powershell
$env:POSTGRES_DB = 'erp_audit_229'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m pytest --import-mode=importlib --cov=erp --cov-branch --cov-report=term --cov-report=json:test-results/commit-229-global-coverage.json --junitxml=test-results/commit-229-global-tests.xml -q
.\.venv\Scripts\python.exe -m mypy erp tests migrations
.\.venv\Scripts\python.exe -m ruff check .
```

Após a auditoria, restaure a seleção de banco da sessão antes de iniciar a
aplicação operacional. Os testes globais incluem os ciclos reversíveis; a
prova completa de alinhamento usa `compare_metadata`, `include_schemas`,
`compare_type` e `compare_server_default`, carregando todas as mappings.

Evidências locais (ignoradas no Git):
`test-results/commit-229-global-tests.xml`,
`test-results/commit-229-global-coverage.json` e screenshots em
`test-results/commit-229-browser/` (`mdm-desktop.png`, `mdm-mobile.png`,
`mdm-denied-mobile.png`). São dados sintéticos de teste.
