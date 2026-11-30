# Configurações centrais — manual operacional

## Escopo e preparação do servidor

Commit 234; [ADR 0206](adr/0206-company-system-settings.md).
O PostgreSQL principal armazena configurações por `company_id` no schema `configuration`.
Migração necessária: `0067 (head)`. Com backup validado, executar no servidor:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

O ciclo `0067 → 0066 → 0067` é exclusivo de banco temporário sem dados operacionais.
O runner cria e remove somente banco e vhost RabbitMQ de sua própria execução:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_system_settings
```

MFA Nível 3 é obrigatório na administração. Dev Auth permanece desabilitado por padrão;
em local/test configurar explicitamente `DEV_AUTH_AUTHENTICATION_LEVEL=LEVEL_3` para
usuários de teste, sem alterar a política de produção. Bootstrap aceita o nível normal
do usuário autorizado. Uma permissão não concede acesso a outras empresas.

## Catálogo e propriedade dos parâmetros

| Grupo | Uso | Limites |
| --- | --- | --- |
| `general` | Nome de exibição, fuso, idioma, formato de data, paginação | Identidade legal continua em M1 |
| `sales-billing` | Observação e validade sugeridas, paginação | Não muda preços, tributação nem documentos existentes |
| `purchasing-finance` | Referência de pagamento, e-mail operacional, paginação | Não altera alçadas, SoD, títulos nem liquidação |
| `hr-payroll` | Rodapé sugerido, fuso de exibição, paginação | Não recalcula ponto, holerite, INSS/IRRF/FGTS |
| `integrations` | Provedor, URL HTTPS, timeout, credenciais protegidas | Perfil preparatório; não ativa conectores |
| `connectivity` | Perfil SQL Server/Firebird somente leitura | Não substitui conexão principal PostgreSQL nem ignora allowlist |

GET `/catalog` descreve todos os campos, tipos, limites, defaults e flags `editable` e
`station`. Valores desconhecidos são rejeitados. Sem cadastro o grupo usa defaults e
`ETag: "0"`; ler não cria dados. A porta do perfil deve ser informada conforme a fonte
(SQL Server normalmente 1433; Firebird normalmente 3050). Não inserir DSN/connection
string em campos. Ajustar o perfil não testa conexão nem altera o ambiente do servidor.
Fusos são IANA. URLs de integração exigem HTTPS e não aceitam credenciais, query ou fragmento.

## Matriz RBAC

| Permissão | Operação | MFA |
| --- | --- | --- |
| `settings.configuration.read` | Catálogo, grupos, cockpit e histórico | Nível 3 |
| `settings.configuration.manage` | Alterar preferências | Nível 3 |
| `settings.secret.manage` | Substituir/remover segredos, junto de manage | Nível 3 |
| `settings.connectivity.manage` | Alterar conectividade, junto de manage | Nível 3 |
| `settings.bootstrap.read` | Defaults seguros da estação | Sem step-up adicional |
| `settings.diagnostics.read` | Diagnóstico sanitizado dos serviços centrais | Nível 3 |

Administração exige empresa/grupo com escrita autorizado no M1, inclusive para ler
configuração administrativa. Bootstrap respeita os escopos de leitura normais.

## Contratos REST

Prefixo `/api/v1/settings`; todas as rotas exigem Bearer e query `company_id`.

| Método e rota | Contrato |
| --- | --- |
| `GET /catalog` | Catálogo tipado dos seis grupos |
| `GET /groups` | Grupos, revisões e permissões |
| `GET /cockpit` | Mesma projeção resumida para a UI |
| `GET /bootstrap` | Somente campos públicos de estação e versões; ETag composto |
| `GET /diagnostics` | Checks de keyring, PostgreSQL, RabbitMQ, Redis e identidade; sem segredos |
| `GET /groups/{group}` | Valores resolvidos, metadados de segredos; ETag numérico |
| `GET /groups/{group}/history` | Revisões mascaradas, `page`/`page_size` até 100, `has_more` |
| `PATCH /groups/{group}` | Valores/segredos/motivo; If-Match e Idempotency-Key obrigatórios |

PATCH exemplo (versão inicial):

```http
PATCH /api/v1/settings/groups/general?company_id=<uuid>
Authorization: Bearer <token em memória>
If-Match: "0"
Idempotency-Key: <UUID único do comando>
Content-Type: application/json

{"values":{"display_name":"Big Star - Central","page_size":25},"reason":"Padronização das estações da empresa"}
```

Sucesso retorna o estado persistido e novo ETag. Repetir exatamente o mesmo comando,
ator, empresa, grupo e chave devolve o recibo sem novos efeitos por 24 horas.
Outra carga com a mesma chave: `IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD` (409).
Ausência de If-Match: 428; ETag fraco/inválido: 400; `VERSION_CONFLICT`: 409.
Recarregar e comparar antes de enviar uma nova decisão com nova chave; nunca forçar
retry automático sobre revisão concorrente. ETag de bootstrap não é precondição de PATCH.

Todas as respostas, inclusive falhas, têm `Cache-Control: no-store`. Error Contract
inclui request/correlation IDs. Sem token: 401; permissão/MFA: 403; outra empresa ou
inexistente: 404 `RESOURCE_NOT_FOUND`; catálogo inválido: 422; segredo indisponível: 503
`SETTINGS_SECRET_SERVICE_UNAVAILABLE`. Erro de infraestrutura é sanitizado como 503.

## Operação do cockpit e bootstrap das estações

Abrir `/ui/settings/cockpit`. Conectar, selecionar a empresa, conferir faixa de contexto,
grupo/revisão, preencher alterações e motivo, salvar. O histórico mostra autor, horário,
campos alterados e motivo, com paginação. Em conflito, usar “Recarregar revisão” e
reconciliar as alterações. Perfil de leitura oculta mutações; back-end valida novamente.
Trocar empresa cancela requisições e limpa formulário/histórico/bootstrap imediatamente.

Token apenas em memória: sem Local Storage, Session Storage, cookies, querystring ou
atributo HTML; input é limpo após conexão. Logout e `pagehide` limpam sessão e dados.
Não incluir credenciais no motivo, nome da empresa ou observações; esses campos são
auditáveis. Não habilitar captura de corpo HTTP em proxy, logs ou APM.

Bootstrap de estação: configurar apenas a URL base HTTPS do servidor ERP e autenticar
com o provedor M1. Buscar `/api/v1/settings/bootstrap?company_id=<empresa autorizada>`
com `settings.bootstrap.read`; guardar parâmetros apenas na sessão e recarregar na
troca de empresa. Resposta fornece `api_base: /api/v1`, `ui_base: /ui/`, versões e
campos `station` dos quatro primeiros grupos. Exclui e-mail operacional, integrações,
conectividade, host/porta de banco, senha, DSN e chaves de criptografia.
Falha de rede não autoriza conexão direta ao banco ou uso de dados de outra empresa.
Clientes existentes podem adotar o contrato sem mudar seus bancos; preferências não
substituem validações dos módulos nem permissões fornecidas por M1.

## Gestão de segredos no servidor

Configurar `SYSTEM_SETTINGS_KEYRING_JSON` em ambiente/secret manager do servidor como
objeto JSON de identificadores e chaves AES-256 em base64 (32 bytes). Configurar
`SYSTEM_SETTINGS_ACTIVE_KEY_ID=primary` ou identificador existente no keyring.
Não armazenar chave no Git, no banco ou nas estações. Não imprimir a chave nos logs.
Keyring vazio é permitido para preferências sem segredo; gravar segredo retorna 503.
Keyring inválido impede inicialização para evitar operar com proteção equivocada.

Formato de troca: `secrets: [{"key":"access_token","action":"replace","value":"<novo valor>"}]`.
Formato de remoção: `secrets: [{"key":"access_token","action":"clear"}]`.
Campo em branco/ausente na UI mantém segredo; remover exige escolha explícita. Não enviar
`***MASKED***` ou `********` como valor. Não existe leitura de conteúdo pela API.
Resposta/histórico: apenas `configured` e máscara. Criptografia AES-256-GCM vincula
empresa/grupo/campo/versão; chave errada, ciphertext adulterado ou troca de empresa falham.
O servidor tem método interno de leitura para adaptadores confiáveis, sem rota pública.

Backup deve incluir PostgreSQL e keyring externo com controle de acesso independente.
Rotação: adicionar nova chave preservando antigas, trocar identificador ativo e reiniciar
servidor; substituir credenciais pelo fluxo normal para recriptografá-las. Manter chaves
antigas enquanto existirem registros/backups dependentes. Não regenerar chaves para
“corrigir” dados antigos. Replays de comandos com segredo usam HMAC da chave ativa;
concluir a janela de 24h antes de girá-la, ou tratar retry após rotação como conflito e
consultar a revisão antes de novo comando. Histórico não preserva conteúdo de segredos
removidos/substituídos. Restauração exige backup; não há botão de revelar/reverter senha.

## Audit, Outbox e recuperação

Cada mutação grava atomicamente estado + revisão mascarada + Audit + Outbox + recibo.
`configuration.settings_revision` é append-only por trigger. Identidade do grupo e
incremento unitário de versão são guardados no PostgreSQL. Segredos usam tabela separada
`configuration.settings_secret`. Repositórios não controlam commit/rollback.
Evento `CompanySettingsUpdated`, rota `configuration.company-settings.updated.v1`, contém
somente `company_id`, `group`, `version`, `revision_id`, `changed_keys`; consumidores
deduplicam por message_id e respeitam revisão monotônica sob entrega at-least-once.
Não há consumer que altere políticas de negócio automaticamente neste slice.

Falha de Audit/Outbox/criptografia: rollback completo, inclusive recibo; repetir o mesmo
comando após corrigir infraestrutura. Falha depois da resposta perdida: repetir mesma
chave/carga. Sem chave criptográfica: recuperar keyring validado, nunca revelar pelo SQL.
Outbox atrasado: recuperar publisher corporativo, sem editar manualmente revisões.
Banco indisponível: restaurar conectividade do servidor; estações continuam sem DSN.
Reversão de versão funcional usa nova revisão motivada, sem apagar histórico. Downgrade
0067 remove tabelas: não é procedimento de recuperação em produção.

## Evidências de validação

`tests/integration/test_settings_schema.py`: reversibilidade e comparação completa sem drift.
`tests/integration/test_system_settings_api.py`: PostgreSQL, RBAC/MFA, replay, primeira
escrita concorrente, rollback de Audit/Outbox, isolamento e proteção de segredos.
`tests/integration/test_settings_browser.py`: Chromium desktop/mobile, disputa de ETags,
secrets mascarados, estado limpo na troca de empresa, RBAC e armazenamento de token.
Relatórios e screenshots ficam em `test-results/commit-234-*`.

## Resultado da validação — 29/11/2026

Entrega técnica do Commit 234, pronta para homologação local.

| Gate | Resultado |
| --- | --- |
| Suíte global, incluindo integrações e Chromium | **3.297 aprovados**, zero falhas, zero erros e zero skips |
| Cobertura global combinada de linhas e branches | **92,30%** |
| Linhas cobertas / branches cobertos no ERP | **94,34% / 83,30%**, respectivamente |
| Suíte focada de configurações | **92 aprovados** |
| Cobertura combinada no módulo system_settings | **99,53%** |
| Domínio puro, serviços, APIs e criptografia do módulo | **100% das linhas e branches** |
| Mypy, incluindo o novo runner | **zero erros em 1.172 arquivos** |
| Ruff | **aprovado** em erp, tests, migrations e scripts |
| Alembic / ORM | **0067 (head)**, ciclo **0067 → 0066 → 0067** e comparação completa sem drift |
| Chromium | **desktop 1440×1050 e mobile 390×844**, RBAC/MFA, ETag concorrente, privacidade e troca de empresa |
| Dependências | Sem alterações em pyproject.toml/uv.lock; cryptography já pertencia à baseline |
| Ambiente operacional | `.env`, banco operacional e volumes preservados |

O pytest global levou 14min36s e emitiu apenas a depreciação preexistente
Starlette/AnyIO (`anyio.abc.BlockingPortal`); nenhuma falha foi suprimida.
O ajuste no teste histórico 0066 limita sua comparação ao schema daquela revisão e
restaura o head ao terminar. O teste 0067 faz a comparação integral, sem excluir tabelas.
As bases e vhosts temporários foram removidos pelo runner ao finalizar.

Evidências: `test-results/commit-234-global.xml`, `commit-234-global-coverage.json`,
`commit-234-global.log`, `commit-234-focused.xml`, `commit-234-focused-coverage.json`,
`commit-234-mypy.log`, `commit-234-ruff.log` e capturas em `commit-234-browser/`.
No ambiente operacional ainda é necessário aplicar a migration 0067 e configurar o
keyring externo para gravar segredos. Essa preparação não foi aplicada automaticamente.
