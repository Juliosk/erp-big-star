# ADR 0206 — Configurações centrais por empresa e bootstrap de estações

Status: implementado no Commit 234. Complementa a [ADR 0205](0205-database-dialect-compatibility.md).

## Contexto e decisão

O servidor ERP mantém parâmetros operacionais por `company_id` no PostgreSQL principal.
O bounded context `system_settings` possui catálogo explícito, agregado puro imutável,
serviço de aplicação sem HTTP/ORM e adaptadores PostgreSQL/criptografia/REST.
Seis grupos: `general`, `sales-billing`, `purchasing-finance`, `hr-payroll`,
`integrations` e `connectivity`. Campos desconhecidos são rejeitados. Não há armazenamento
genérico de objetos, DSNs ou código executável.

Cada grupo começa virtualmente na versão zero, sem gravação em GET. PATCH exige
`If-Match`, `Idempotency-Key`, motivo operacional e autorização atual. O mesmo comando
repetido retorna o recibo mascarado; outra carga com a mesma chave é conflito. A revisão
avança exatamente uma unidade. Advisory lock resolve a corrida do primeiro cadastro e
`SELECT FOR UPDATE` protege alterações existentes; o PostgreSQL também valida versões.
Uma leitura de grupo e metadados de segredo usa uma única instrução MVCC.

## Persistência e evidência

A migration 0067 cria `configuration.company_settings`, `configuration.settings_revision`
e `configuration.settings_secret`. PKs/FKs compostas incluem a empresa. As revisões são
append-only por trigger, inclusive contra TRUNCATE. O serviço mantém Estado + segredo
criptografado + revisão mascarada + Audit + Outbox + recibo idempotente na mesma transação.
Repositórios não executam commit/rollback. Uma falha em qualquer efeito desfaz o conjunto.
`CompanySettingsUpdated` informa somente empresa, grupo, revisão e nomes dos campos.
O evento notifica consumidores; não contém credenciais nem altera automaticamente as
políticas de outros módulos. Entrega pelo Outbox corporativo, com semântica at-least-once.

## Segredos e confiança

AES-256-GCM com nonce aleatório de 12 bytes e AAD vinculando empresa/grupo/campo/versão.
O keyring e seu identificador ativo ficam somente no ambiente/gerenciador de segredos do
servidor. Ciphertext e nonce ficam em tabela separada; sem criptografia disponível,
operações de segredo falham fechadas com 503. Não há endpoint de revelação. Troca e
remoção são explícitas; ausência mantém o valor. Histórico, Audit, Outbox, respostas e
recibos não recebem conteúdo de segredo. A impressão do comando idempotente usa HMAC
para o material secreto, evitando verificador simples de senha. Não registrar corpos
HTTP em proxies/APM. Dados de conexão não são expostos a estações pelo bootstrap.

## Fronteiras de governança

M1 continua proprietário de identidade legal, RBAC, escopos e MFA. Configurações não
mudam CNPJ, alçadas, SoD, tabelas fiscais, tabelas da Folha ou fatos históricos.
Preferências de novos formulários são sugestões; validações dos módulos permanecem
obrigatórias. O bootstrap filtra campos marcados `station` e só devolve caminhos
relativos ao servidor ERP. Não utiliza o Host recebido para construir URLs.

Perfis `mssql`/`firebird` são preparatórios, somente leitura. Salvar não cria engine,
não abre conexão e não ativa adaptadores. A allowlist por empresa e configuração
operacional do servidor da ADR 0205 continuam exigidas. O PostgreSQL principal, senha
do banco, RabbitMQ e keyring não são configuráveis por esta API.

## Segurança e consequências

Administração exige permissões específicas com MFA Nível 3; bootstrap possui grant
próprio de menor privilégio. Escrita exige escopo de empresa/grupo autorizado em M1.
Todas as respostas usam `Cache-Control: no-store` e Error Contract. Cockpit mantém token
apenas em memória, limpa ao sair/pagehide e cancela requisições ao trocar empresa.
Reversão é comprovada apenas em banco descartável exclusivo: nunca executar downgrade
no banco operacional com histórico. A reversão remove configurações; restaurar dados
requer backup compatível e suas chaves externas, não recriar segredos aleatórios.
