# Implantação — Servidor central e estações

Commit 236; [ADR 0208](adr/0208-central-server-and-thin-stations.md).
Este perfil prepara a implantação; não instala serviços Windows, certificados, DNS,
firewall ou um IdP automaticamente. Não altera `.env` nem os containers operacionais.

## Contrato de responsabilidades

| Recurso | Servidor central | Estação |
| --- | --- | --- |
| PostgreSQL principal | Conexão e migrations | Sem conexão direta |
| SQL Server / Firebird | Compatibilidade controlada por tenant | Sem DSN/driver |
| Redis / RabbitMQ / MinIO | Credenciais e rede privada | Nenhuma credencial |
| Keyring AES-256-GCM | Ambiente protegido e backup separado | Nunca distribuído |
| Parâmetros operacionais | Configuração versionada por company_id | Bootstrap autenticado |
| Identidade | Resolver M1/IdP, RBAC, MFA | Sessão pessoal; token em memória |
| Apontamento | Origem ERP publicada em HTTPS | Bookmark/atalho da origem ERP |

Uma estação só precisa de navegador e acesso HTTPS ao ERP. Não instalar o repositório,
Python, banco ou `.env` de servidor nos clientes. Segredos ficam no servidor. O catálogo
do bootstrap não inclui os grupos integrations/connectivity, senhas ou endpoints privados.

## Preparar servidor sem expor credenciais

1. Registrar o host, IP estável e nome DNS interno, por exemplo erp.example.internal.
   Confirmar versão aprovada do repositório, backup PostgreSQL/MinIO e backup do keyring.
   Restauração do banco sem as chaves antigas pode tornar segredos irrecuperáveis.
2. Preparar Python/dependências fixadas pelo uv.lock somente no servidor. Copiar o
   template `deploy/server.env.example` para a configuração privada do serviço; completar
   credenciais sem colocá-las em comandos, screenshots, chamados ou Git. Restringir ACL
   ao operador/conta do serviço. Não usar credenciais de exemplo.
3. Configurar SYSTEM_SETTINGS_KEYRING_JSON com chaves base64 de 32 bytes e
   SYSTEM_SETTINGS_ACTIVE_KEY_ID presente no mapa. Não gerar uma chave a cada boot.
   Manter as chaves antigas necessárias aos envelopes já persistidos; o self-check
   da inicialização comprova a chave ativa, não a recuperação de todo segredo histórico.
4. Definir DEPLOYMENT_PROFILE=server, ENVIRONMENT=staging/production, DEBUG=false,
   SERVER_PUBLIC_URL e API_ALLOWED_HOSTS com nomes exatos. Incluir 127.0.0.1 apenas
   se houver probe local com esse Host. Profile station é recusado pelo servidor.
5. SERVER_BIND_HOST=127.0.0.1 e SERVER_BIND_PORT=8000 atrás do proxy. Definir
   SERVER_TRUSTED_PROXY_IPS somente para os IPs/CIDRs confiáveis do proxy. `*` e /0
   são recusados. Staging/production exigem SERVER_PUBLIC_URL HTTPS, mesmo quando o
   DEPLOYMENT_PROFILE foi incorretamente deixado como development.
6. API_CORS_ORIGINS=[] é o recomendado quando UI/API compartilham origem. Para outro
   frontend aprovado, informar a origem exata com esquema/porta, sem caminho, barra
   final ou wildcard. CORS não autoriza usuários e não substitui firewall. Bearer via
   Authorization; cookies cross-origin não são habilitados.

Variáveis adicionais: POSTGRES_HOST/PORT/DB/USER/PASSWORD; RABBITMQ_HOST/AMQP_PORT/
DEFAULT_USER/DEFAULT_PASS/VIRTUAL_HOST; REDIS_HOST/PORT/USERNAME/PASSWORD/TLS;
SERVER_DEPENDENCY_TIMEOUT_SECONDS (0,1–15; padrão 3). MinIO e demais integrações
continuam com suas variáveis existentes e checks específicos de operação.
Compatibilidade SQL Server/Firebird permanece no servidor, nunca no bootstrap.

## Subir infraestrutura preservando os volumes

O overlay `deploy/compose.server.yaml` usa !override para substituir, e não acrescentar,
portas ao compose base. Exige Docker Compose com suporte a !override (2.24.4+; validar
no host). [Referência oficial](https://docs.docker.com/reference/compose-file/merge/).
Reutilizar o mesmo COMPOSE_PROJECT_NAME, arquivos de ambiente e diretório do projeto.

```powershell
docker compose version
docker compose -f docker-compose.yml -f deploy/compose.server.yaml config --quiet
.\.venv\Scripts\python.exe -m scripts.check_server_compose
docker compose -f docker-compose.yml -f deploy/compose.server.yaml up -d
docker compose -f docker-compose.yml -f deploy/compose.server.yaml ps
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic check
```

O up pode recriar containers para alterar binds; aplicar em janela de manutenção,
com backup e workers coordenados. Head esperado: 0068; não há migration nova neste
commit. Nunca executar downgrade contra dados operacionais para testar reversibilidade.
Não usar `down -v`, factory reset ou prune de volumes. `config` sem --quiet pode revelar
credenciais resolvidas: não anexar sua saída a chamados. O overlay mantém os volumes
postgres_data, rabbitmq_data, redis_data e minio_data do projeto existente.

Neste perfil a API executa no host e acessa infraestrutura por loopback. Apenas o proxy
HTTPS deve receber conexões das estações. Não publicar 5432, 5672, 15672, 6379, 9000 ou
9001 na LAN/Internet. Se a API estiver em container, não usar 127.0.0.1 para outro
container: adaptar hosts à rede backend privada sem reabrir essas portas às estações.

## Identidade e inicialização da API

O checkout entrega SecurityContextResolver e Dev Auth de local/test; a composição
produtiva M1/IdP deve ser fornecida pela implantação. Sem resolver o servidor falha
com SERVER_STARTUP_CHECK_FAILED: authentication. Não usar Dev Auth em staging/production.
Não criar token compartilhado para todos os PCs. MFA deve vir da identidade validada.

O factory confiável instalado deve chamar create_app(settings, security_context_resolver=...)
com o adaptador real. Iniciar pelo entry point, substituindo o exemplo pelo módulo
efetivamente instalado e homologado:

```powershell
.\.venv\Scripts\python.exe -m erp.apps.server --factory deployment_identity:create_authenticated_app
```

`deployment_identity` é um exemplo, não um módulo entregue. O entry point usa binds e
proxy allowlist configurados, sem reload e sem access log que registre querystrings.
Configurar o serviço para reinício supervisionado e política de logs sem corpos/segredos.
Executar workers, Outbox publisher e schedulers conforme runbooks dos módulos, antes
de liberar tráfego. Probes AMQP só autenticam/abrem canal: não comprovam workers,
topologia de todas as filas ou entrega funcional. Redis é cache, nunca fonte de verdade.

Na homologação local, ENVIRONMENT=local/test pode usar Dev Auth com flag explícita,
ator, company_ids, grants e nível de autenticação configurados. Continua sendo identidade
sintética; esse resultado não homologa um IdP real nem MFA produtivo.

## TLS, proxy e rede local

Publicar HTTPS no DNS interno com certificado confiável pelas estações. No proxy,
encaminhar Host original e X-Forwarded-Proto; sobrescrever headers enviados pelo cliente.
Restringir o upstream ao loopback/segmento privado e os forwarded headers aos proxies
confiáveis. Não usar um proxy aberto nem desabilitar validação de certificado no cliente.
Referências: [Uvicorn](https://uvicorn.dev/deployment/) e
[middlewares Starlette](https://starlette.dev/middleware/).

No firewall, permitir entrada HTTPS somente das redes autorizadas e administração
somente da rede de operação. Validar DNS, rota, relógios/NTP, expiração do certificado
e cadeia confiável em uma estação real. Esta entrega não modifica regras do firewall,
não instala certificados e não comprova comunicação entre duas máquinas físicas.

## Configurar e usar cada estação

1. Abrir `https://<origem-ERP>/ui/station/` e salvar bookmark/atalho. A página mostra
   a origem atual; não solicita senha de PostgreSQL ou configuração do servidor.
2. Informar a empresa de trabalho autorizada e o token da sessão pessoal atual.
   Carregar estação. O campo do token é limpo; a credencial fica exclusivamente em
   memória, sem Local Storage, Session Storage, cookies ou URL.
3. Conferir os parâmetros e versões retornados por
   GET `/api/v1/settings/bootstrap?company_id=<uuid>`. Alterações centrais aparecem ao
   reconectar/recarregar. Não há modo offline com uma cópia durável de configuração.
4. Troca de company_id, logout e pagehide abortam requisições e removem dados. Um
   resultado atrasado de outra empresa não pode reaparecer na tela. Token perdido ao
   fechar/recarregar requer nova sessão autorizada; não persistir para contornar isso.
5. Opcionalmente distribuir apenas `scripts/open_erp_station.py` e um JSON baseado em
   `deploy/station.example.json`, contendo somente server_url. O launcher é stdlib e
   não importa ERP, drivers, keyring ou .env. O bookmark dispensa Python na estação.

```powershell
python open_erp_station.py station.json --check
python open_erp_station.py station.json
```

HTTP exige --local-http explícito no launcher, somente para homologação local.
Não usar a exceção como perfil de produção. Endereços com credencial, path, querystring
ou fragmento e arquivos com outros campos são rejeitados. Não enviar tokens por JSON.

## Contratos, permissões e diagnóstico

| Contrato | Permissão | Resposta |
| --- | --- | --- |
| GET /health/live | Pública | alive, sem dependências |
| GET /health/ready | Pública, metadados mínimos | ready 200 ou not_ready 503 |
| GET /api/v1/settings/bootstrap | settings.bootstrap.read + escopo M1 | Defaults allowlisted, ETag, no-store |
| GET /api/v1/settings/diagnostics | settings.diagnostics.read + MFA nível 3 + escopo M1 | Checks up/down e checked_at UTC, no-store |

Bootstrap preserva campos anteriores e acrescenta contract_version=1 e connection:
mode=server_api, direct_database_access=false, infrastructure_secrets=false. Não envia
segredos, perfis de conectividade ou permissões que substituam a checagem das demais APIs.
Diagnóstico é disponível ao administrador, não requisito de permissão para toda estação.
Respostas das APIs protegidas usam Cache-Control: no-store; desabilitar cache de /health
no proxy para que sondas reflitam o estado atual.
Dependência indisponível retorna status not_ready nos diagnósticos (HTTP 200 porque a
consulta foi executada); falha da autorização/M1 pode retornar Error Contract 503.

No perfil central os checks são keyring, postgresql, rabbitmq, redis e authentication.
Executam em paralelo, cada um com timeout; fechamento de conexão tem limite adicional
de 0,2 s. Startup falha se qualquer check falhar e libera os recursos da API. Após
subida, falha de dependência mantém live=alive e ready=503. Autenticação up significa
adaptador configurado, não uma chamada sintética ao IdP ou prova de autorização do usuário.
Desenvolvimento sem perfil central preserva o readiness PostgreSQL original.

## Falhas e recuperação

| Sinal | Procedimento |
| --- | --- |
| SERVER_STARTUP_CHECK_FAILED: keyring | Conferir active key e mapa privado; restaurar chave correta, não substituir segredos por vazios |
| postgresql down | Conferir serviço, credencial, rede privada; migrations via Alembic; nunca publicar banco para a estação |
| rabbitmq down | Conferir credencial/vhost e serviço; recuperar workers/topologia/Outbox conforme runbook |
| redis down | Conferir AUTH/ACL, senha, TLS e serviço; nenhuma perda de verdade de negócio pode ser tratada apagando evidências |
| authentication down | Instalar/compor resolver real; Dev Auth somente em local/test |
| 400 Invalid host | Conferir DNS e API_ALLOWED_HOSTS; não liberar wildcard |
| Preflight CORS rejeitado | Conferir origem exata; não habilitar credenciais/cookies para contornar |
| 401 AUTHENTICATION_REQUIRED | Renovar sessão pessoal pelo fluxo M1 aprovado |
| 403 PERMISSION_FORBIDDEN / STEP_UP_REQUIRED | Conferir grant e MFA; não distribuir token administrativo |
| 404 RESOURCE_NOT_FOUND | Conferir company_id e escopo sem enumerar empresas |
| Bootstrap indisponível | Estação permanece bloqueada; recuperar central, sem fallback para banco direto |

Registrar request/correlation IDs e nomes dos componentes, sem `.env`, keyring, senhas,
Authorization ou payloads pessoais. GETs de bootstrap/diagnóstico não gravam Audit/Outbox;
alterações de parâmetros continuam com version, If-Match, Audit e Outbox atômicos.
Não reverter o schema para desfazer configuração de rede. Rollback do perfil exige
restaurar configuração aprovada e revisar exposição de portas, preservando os volumes.

## Aceite e verificação reproduzível

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_server_station
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_server_station.py
.\.venv\Scripts\python.exe -m ruff check erp tests migrations scripts
```

O runner usa somente banco/vhost exclusivos descartáveis; não faz downgrade no banco
operacional. Artefatos em test-results/commit-236-*, screenshots em commit-236-browser.
O próprio processo de testes força environment test/profile development e limpa as
allowlists de ingress para seus clientes sintéticos, mesmo quando a configuração de
origem é produtiva. Os testes do perfil central o habilitam explicitamente. Isso não
modifica `.env`, serviços já em execução ou variáveis de outros processos.
Aceite: checks ativos, perda de dependência detectada, CORS/Host restritos, RBAC/MFA,
bootstrap tenant-bound, Chromium desktop/mobile, troca de empresa e armazenamento vazio.
Head 0068 sem mudança de domínio. TLS/DNS/firewall, identidade real, workers end-to-end,
backup/restore e teste de outra estação física são gates da implantação local, não
evidências presumidas por um teste Chromium localhost.

## Evidências do Commit 236 — 29/11/2026

- Suíte global: **3.493 aprovados**, nenhuma falha ou skip; um aviso preexistente de
  depreciação AnyIO no Starlette TestClient. Tempo: 931,47 s.
- Cobertura global com branches: **92,28%**; linhas 94,30%, branches 83,44%.
  Ingress, composição dos checks e serviço de diagnóstico: 100% nos respectivos arquivos.
- Bateria focada inicial: 148 aprovados. Reexecução final do executor iniciado com
  perfil produtivo herdado: 80 aprovados, incluindo infraestrutura real e Chromium.
  O ajuste final do executor altera somente o modo de seus subprocessos; o código
  de aplicação permaneceu congelado durante a execução global.
- Mypy: sem erros em **1.202 arquivos**; Ruff aprovado em erp/tests/migrations/scripts.
- Docker Compose v5.5.0 renderizou o overlay corretamente; binds exclusivamente
  loopback e identidades de projeto/volumes preservadas. Não foi executado compose up.
- Head permanece **0068**. O teste de comparação completa ORM/PostgreSQL e o ciclo
  reversível da 0068 passaram na suíte global, somente em bases descartáveis.
- Chromium desktop/mobile: bootstrap, diagnóstico, RBAC, empresa não autorizada,
  logout, ausência de token no DOM/Web Storage/cookies e chamadas somente à origem ERP.

Relatórios: `test-results/commit-236-global.xml`, `commit-236-global-coverage.json`,
`commit-236-focused.xml` e `commit-236-profile-recheck.xml`; logs correspondentes e
capturas `commit-236-browser/station-desktop.png` e `station-mobile.png`.
Banco, volumes, .env, regras de firewall e certificados operacionais foram preservados.
