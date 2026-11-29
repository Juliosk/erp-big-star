# MDM — Parceiros de Negócio, Dados Bancários e PIX

Entrega técnica: Commit 229, 28/11/2026. Cockpit: `/ui/master-data/cockpit`.
Este manual complementa as ADRs [0201](adr/0201-mdm-business-partners.md) e
[0202](adr/0202-mdm-banking-and-pix.md) e o
[contrato de persistência](master-data-persistence.md). O relatório de evidências
fica em [master-data-closure.md](master-data-closure.md).

## Acesso e proteção de dados

Cada requisição usa Bearer, `company_id` explícito e contexto corporativo ativo.
Escopo limitado a filial não concede acesso ao cadastro de toda a empresa.
Default deny vale no servidor, independentemente dos botões exibidos na tela.
`Cache-Control: no-store` é aplicado a sucesso, validação, negação e falha inesperada.

| Permissão | Uso | Autenticação mínima adicional |
| --- | --- | --- |
| `mdm.partner.read` | Listagem, filtros, detalhe e cockpit | Contexto autenticado |
| `mdm.partner.create` | Criar identidade; exige também role_manage | Nível 3 por role_manage |
| `mdm.partner.update` | Dados mestre e endereços | Contexto autenticado |
| `mdm.partner.role_manage` | Conceder/remover papéis, inclusive na criação | Nível 3 / MFA |
| `mdm.partner.status_manage` | Ativar, inativar ou bloquear parceiro | Nível 3 / MFA |
| `mdm.banking.read` | Consultar contas e PIX mascarados | Contexto autenticado |
| `mdm.banking.manage` | Cadastrar/corrigir conta, desativar e gerir PIX | Nível 3 / MFA |
| `mdm.banking.read_sensitive` | Revelar dados bancários/PIX; exige também banking.read | Nível 3 / MFA |

Todas as permissões são RESTRICTED. O token permanece exclusivamente em memória
do módulo JavaScript: não há Local Storage, Session Storage, cookies ou token em
URL. O campo de token é limpo após a conexão. Logout, troca de empresa e
`pagehide` cancelam requisições em andamento e limpam dados/formulários; troca de
empresa conserva a autenticação, mas remove os dados do contexto anterior.
Recarregar exige nova conexão. A leitura sem máscara é explícita; ocultar dados,
selecionar outra conta ou mudar de contexto recupera a representação mascarada.

A identidade de produção e o nível MFA vêm do `SecurityContextResolver` do M1;
o cliente não pode declarar o próprio nível. Dev Auth continua restrito a
local/test por configuração do servidor; não é autenticação de produção.
O padrão `DEV_AUTH_AUTHENTICATION_LEVEL=LEVEL_1` continua sendo leitura sem
step-up para as operações críticas. Para homologação manual isolada, após
configurar os demais campos Dev Auth já existentes, é possível simular nível 3:

```powershell
$env:DEV_AUTH_AUTHENTICATION_LEVEL = 'LEVEL_3'
.\.venv\Scripts\python.exe -m uvicorn erp.apps.api.app:app --host 127.0.0.1 --port 8000
```

Essa opção só tem efeito com `DEV_AUTH_ENABLED=true` e ambiente `local` ou
`test`; staging/production continuam rejeitando Dev Auth. A opção não dispensa
RBAC, escopo ou checagem de nível. É um Mock Auth Adapter explícito, não uma
comprovação de MFA real. Remova a variável ou volte a `LEVEL_1` ao encerrar a
homologação. Nenhum token, ator ou empresa de desenvolvimento é criado por ela.

O menu de `/ui/` mostra o atalho a quem possui `mdm.partner.read`. O cockpit
consulta também o Company Selector oficial (`admin.company.read`) para escolher
a empresa; a autorização MDM é novamente verificada no backend.

## Operação diária

1. Conecte-se e escolha a empresa de trabalho. Pesquise por papel, status ou
   documento exato. A busca fiscal exige tipo (`CPF`, `CNPJ`, `FOREIGN`) e país.
2. Cadastre o parceiro com ao menos um papel composicional. A concessão inicial
   exige `mdm.partner.create` + `mdm.partner.role_manage`, com nível 3. Um mesmo
   parceiro pode ser cliente, fornecedor, transportadora e representante.
3. CPF/CNPJ são normalizados e validados algoritmicamente, incluindo CNPJ
   alfanumérico. Registro estrangeiro exige país diferente de BR. CNPJ exige
   CRT declarado (1, 2, 3 ou 4); CPF/exterior usam `NOT_APPLICABLE`.
4. Atualize nome, fantasia e regime pela aba Dados mestre. A identidade fiscal
   não pode ser corrigida pelo PATCH genérico. Papéis e status têm comandos
   próprios. `BLOCKED → INACTIVE` é recusado: primeiro reative explicitamente.
5. Na aba Endereços, adicione/remova vínculos. Cada código é único no parceiro;
   há apenas um principal por uso. A API PUT substitui a coleção completa:
   preserve os IDs devolvidos para endereços que continuam vinculados.
6. Na aba Contas e PIX, cadastre coordenadas com zeros à esquerda e selecione
   o titular pelo parceiro, sem digitar uma identidade fiscal independente.
   O parceiro deve estar ativo; contas de terceiros não são aceitas.
7. Vincule uma chave PIX sem precisar revelar as chaves anteriores. O POST
   acrescenta um vínculo; o PUT substitui toda a coleção. A ação visual
   “Desvincular todas as chaves” envia coleção vazia. Desativar conserva os PIX;
   contas inativas não aceitam alteração de coordenadas ou vínculos.

Validação bancária: **validação estrutural agora; DVs por banco depois**. Não há
consulta DICT, prova de titularidade, confirmação cadastral da Receita ou
validação específica de DV institucional. COMPE e ISPB não são equiparados
sem catálogo. Uma validação bem-sucedida não libera nem executa pagamento.

## API operacional e revisões

Prefixo `/api/v1/master-data`. Todas as rotas recebem `company_id` como query
parameter e `Authorization: Bearer ...`. Listagens usam `page` (1–100000) e
`page_size` (1–100). `has_more` indica página cheia; a última página cheia pode
ser seguida de uma vazia. Não há total global estimado.

| Método e rota | Operação e filtros |
| --- | --- |
| `GET /cockpit` | Mesmo contrato paginado da consulta de parceiros |
| `GET /partners` | Filtros role, status, document + identity_kind + country_code |
| `POST /partners` | Criar parceiro ativo, versão 1, com papéis e endereços opcionais |
| `GET /partners/{partner_id}` | Detalhe completo e ETag |
| `PATCH /partners/{partner_id}` | Nome, fantasia e regime; não aceita roles/status/identidade |
| `PUT /partners/{partner_id}/roles` | Substituir papéis; ao menos um |
| `PUT /partners/{partner_id}/addresses` | Substituir endereços contidos |
| `POST /partners/{partner_id}/status` | Transição explícita de status |
| `GET /bank-accounts` | Consulta mascarada; filtros partner_id e status |
| `POST /bank-accounts` | Criar conta do titular atual, com PIX iniciais opcionais |
| `GET /bank-accounts/{account_id}` | Detalhe mascarado; sensitive=true exige banking.read_sensitive + MFA |
| `PATCH /bank-accounts/{account_id}` | Coordenadas completas e tipo; não altera titular/parceiro |
| `POST /bank-accounts/{account_id}/pix-keys` | Acrescentar uma chave PIX |
| `PUT /bank-accounts/{account_id}/pix-keys` | Substituir todos os vínculos PIX |
| `POST /bank-accounts/{account_id}/deactivate` | Inativar conservando os vínculos |

POST de criação devolve 201, `Location` e `ETag`. Leituras de detalhe e todas as
mutações de raiz devolvem `ETag: "N"`. Alterações de registros existentes exigem
`If-Match: "N"` forte. Curinga, lista, ETag fraca, zero ou valor excessivo são
recusados; ausência retorna 428. Um conflito 409 nunca deve ser tratado com
retry cego: releia e revise a diferença antes de reenviar.

Uma mutação sem mudança de estado conserva versão e não duplica Audit/Outbox,
mas exige a revisão vigente e as mesmas permissões. Após POST interrompido,
consulte por documento ou conta antes de repetir. Unicidade por empresa bloqueia
duplicação; este slice não implementa replay HTTP por `Idempotency-Key`.

## Auditoria e eventos transacionais

`PostgresMdmUnitOfWork` controla a mesma transação PostgreSQL para estado de
negócio, `platform.audit_event` e Outbox. Repositórios não executam commit,
rollback ou savepoints próprios. Falha em Audit ou Outbox reverte também raízes,
filhos e versões; os testes injetam falha após gravar cada efeito.

Eventos de domínio, envelope versão 1, produtor `master_data`:

| Evento | Agregado / gatilho |
| --- | --- |
| `BusinessPartnerCreated` | business_partner / criação |
| `BusinessPartnerUpdated` | business_partner / dados mestre |
| `BusinessPartnerRolesChanged` | business_partner / papéis |
| `BusinessPartnerAddressesChanged` | business_partner / endereços |
| `BusinessPartnerStatusChanged` | business_partner / estado |
| `BankAccountCreated` | bank_account / criação |
| `BankAccountUpdated` | bank_account / coordenadas ou tipo |
| `BankAccountPixKeysChanged` | bank_account / acréscimo ou substituição de PIX |
| `BankAccountDeactivated` | bank_account / inativação |

Audit conserva ator, empresa, entity_id, operação, snapshots antes/depois e
request/correlation IDs. Snapshots mínimos contêm versão, estado, papéis,
referências de endereços ou tipos de chave e `state_fingerprint` SHA-256.
Nomes, CPF/CNPJ, endereço postal, agência/conta e valores de PIX não são copiados
para Audit/Outbox. O fingerprint identifica a revisão, não permite restaurar
seus dados; recuperação exige fonte aprovada e não reescreve o histórico.

O publisher corporativo pode encaminhar os eventos; a entrega é at-least-once.
Não há novo consumer MDM nem atualização automática dos cadastros legados neste
lote. Consumidores futuros devem usar Inbox e contratos públicos versionados.

## Catálogo de falhas e recuperação

| Código | HTTP | Conduta |
| --- | --- | --- |
| `AUTHENTICATION_REQUIRED` | 401 | Reconectar com identidade válida |
| `AUTHENTICATION_UNAVAILABLE` | 503 | Verificar resolver M1; não habilitar Dev Auth em produção |
| `PERMISSION_FORBIDDEN` | 403 | Conferir grants do ator e contexto corporativo |
| `SCOPE_FORBIDDEN` | 403 | Conferir os escopos presentes no contexto autenticado |
| `STEP_UP_REQUIRED` | 403 | Completar MFA no provedor e obter contexto nível 3 |
| `RESOURCE_NOT_FOUND` | 404 | Empresa não acessível; conferir Company Selector |
| `MDM_RESOURCE_NOT_FOUND` | 404 | ID ausente/externo; não tentar enumerar outros tenants |
| `PRECONDITION_REQUIRED` | 428 | Reler detalhe e enviar If-Match |
| `INVALID_IF_MATCH` | 400 | Enviar uma ETag forte no formato documentado |
| `VERSION_CONFLICT` | 409 | Recarregar a revisão e reconciliar alterações manualmente |
| `MDM_CONFLICT` | 409 | Investigar unicidade de documento, endereço, conta ou PIX na empresa |
| `MDM_VALIDATION_ERROR` | 422 | Conferir papéis, regime, IDs e valores obrigatórios |
| `MDM_INVALID_TAX_IDENTITY` | 422 | Conferir tipo, país e documento original |
| `MDM_INVALID_BANK_ACCOUNT` | 422 | Conferir estrutura e titular; não truncar campos |
| `MDM_INVALID_PIX_KEY` | 422 | Conferir formato e titular da chave CPF/CNPJ |
| `MDM_INVALID_STATE` | 422 | Conferir parceiro ativo, reativação explícita e conta inativa |
| `VALIDATION_ERROR` | 422 | Ajustar DTO; campos adicionais são recusados |
| `MDM_UNAVAILABLE` | 503 | Conferir composição dos serviços e conexão PostgreSQL |
| `INTERNAL_ERROR` | 500 | Investigar por correlation ID e confirmar rollback antes de repetir |

Mantenha o documento original e a empresa correta ao tratar duplicidade. Conta
ou PIX idêntico em outra empresa não constitui conflito neste modelo. Uma chave
continua reservada na empresa se sua conta foi inativada. Não contorne a regra
alterando diretamente as tabelas. Não envie dados bancários ou token em chamados;
use apenas identificadores técnicos e correlation ID.

## Contingência e recuperação

- PostgreSQL indisponível: interrompa mutações; confirme `/health/ready`, conexão
  e revisão Alembic. Nenhum cache é autoridade cadastral.
- Outbox indisponível/falha de escrita: a mutação deve fazer rollback. Confira
  detalhe e Audit antes de reenviar. Backlog do publisher exige investigação
  operacional; não recrie parceiros para tentar disparar outro evento.
- Conflito concorrente: releia por empresa/ID e ajuste a intenção; não substitua
  silenciosamente o If-Match por uma revisão recente.
- Sessão expirada: a interface apaga dados e pede nova conexão. Não persista o
  token para “recuperar” o trabalho. Na troca de empresa, refaça a seleção.
- Reversão de schema: `0064 → 0063 → 0064` remove/recria tabelas MDM. Execute
  somente em base isolada de auditoria; downgrade não é estratégia de restauração.

## Fronteiras e próximos passos

O MDM possui a nova identidade canônica. CRM, Procurement, Tesouraria, Fiscal e
RH conservam suas autoridades operacionais e snapshots históricos. Não há dual
write nem cutover de cadastros. Migração/de-para legada depende de M23 e
reconciliação aprovada. O domínio aceita CNPJ alfanumérico; integração com owners
antigos exige ACL/contrato de compatibilidade antes de qualquer migração.

Folha de Pagamento/DP está FORA DO SLICE: vínculo de pessoa com empregado,
cálculo de folha, encargos, eSocial e arquivos bancários de salários não foram
iniciados. A próxima etapa deve definir o DoR e contratos com M20 e M12 antes
da codificação. Validação de DV por banco e prova DICT continuam pendentes.
# Integração com Folha — adendo do Commit 232

O papel `EMPLOYEE` (Colaborador), adicionado na migration 0066, identifica o parceiro
composicional usado pela Folha. O CPF e a titularidade da conta devem coincidir; o vínculo
RH/MDM e a escolha de conta/PIX são aprovados por outra pessoa antes do cálculo/fechamento.
Não criar fornecedores fictícios para pagar salários. O MDM mantém a propriedade das
validações bancárias; nenhuma validação de DV específica por banco foi adicionada.
Ver `payroll-runbook.md` para a trilha e a distinção entre solicitação M12 e liquidação.
