# ADR 0208 — Servidor central e estações via API

Status: implementado no Commit 236; infraestrutura da plataforma e contratos do M1/settings.
Complementa ADRs 0205 e 0206. Nenhum ownership de domínio é alterado; M21 permanece BI.

## Decisão

Servidor executa API, workers e configuração de infraestrutura. PostgreSQL permanece
principal; SQL Server/Firebird continuam compatibilidade controlada no servidor.
Estações usam navegador e uma origem ERP confiável. Não recebem `.env`, DSN, senha,
keyring, chave PIX ou certificado de infraestrutura para abrir uma conexão direta.
Preferências por company_id vêm do bootstrap autenticado existente, por allowlist.

`DEPLOYMENT_PROFILE=server` habilita checks de inicialização e readiness completos.
Staging/production também os exigem, mesmo com profile development. Profile station é
rejeitado pelo servidor. Desenvolvimento local mantém o readiness PostgreSQL anterior.
A configuração é revalidada na fábrica, inclusive após model_copy, e copiada para a app.
Erros Pydantic não refletem os valores de entrada. Não há migration: head permanece 0068.

## Ingress e identidade

Servidor exige origem pública e Trusted Hosts explícitos, sem wildcard. Staging/production
exigem origem HTTPS; proxy TLS confiável termina a conexão e encaminha à API loopback.
CORS por origem exata, sem cookies; origem vazia significa mesma origem, não acesso livre.
Middlewares globais preservam CORS nos erros 500. CORS não substitui RBAC nem firewall.
Headers forwarded só são aceitos dos IPs/CIDRs explícitos do proxy, nunca rede /0.

O checkout possui a porta SecurityContextResolver e Dev Auth local/test. Não possui
uma composição produtiva de identidade pronta. Um factory instalado deve injetar o
adaptador real M1/IdP; o servidor recusa iniciar sem resolver. Dev Auth continua
explicitamente opt-in, proibido fora de local/test; não se cria um token universal
de estação nem se eleva MFA automaticamente nesta entrega.

## Checks e proteção de segredos

Inicialização exige keyring ativo utilizável (self-check AES-GCM), PostgreSQL acessível,
canal AMQP autenticado, AUTH/PING Redis e resolver configurado. Probes paralelos têm
timeout, cleanup limitado e nunca declaram filas, consomem mensagens ou gravam dados.
Falha bloqueia startup com nomes dos componentes, sem URL, senha ou exceção de driver.
Após startup, dependência perdida gera readiness 503; liveness continua independente.
Esses checks não comprovam worker ativo, entrega end-to-end, restore, rotação completa
de chaves antigas ou saúde de cada integração. Esses gates continuam operacionais.

GET settings/diagnostics exige settings.diagnostics.read, MFA nível 3 e escopo M1.
Mostra apenas up/down e data UTC. Bootstrap continua com settings.bootstrap.read,
sem step-up adicional, e ganha campos aditivos contract_version/connection. Nenhum GET
altera Audit/Outbox; mutações settings mantêm seu boundary atômico existente.

## Implantação

Overlay Compose substitui portas por binds 127.0.0.1, mantendo projeto, nomes e volumes.
Aplicação do overlay exige janela controlada porque pode recriar containers. Não é
executada automaticamente nesta entrega. Backend e infraestrutura podem continuar no
mesmo host; HA física, TLS do domínio, identidade real e rede entre PCs exigem homologação.
Em containers/hosts separados, usar redes privadas e reavaliar os binds; nunca apontar
estações diretamente para PostgreSQL/RabbitMQ/Redis/MinIO.

Estações mantêm token só em memória. Troca de company_id/logout/pagehide abortam chamadas
e removem dados. A página usa URLs relativas ao próprio servidor, CSP self e no-store.
Launcher opcional é stdlib isolada e aceita somente JSON com server_url; não lê .env.

Referências: [Etapa 8](../../Arquivos%20.MD/ERP_BigStar_Consolidacao_Etapa_8_Infra_Deployment_Observabilidade_Seguranca.md),
[Starlette](https://starlette.dev/middleware/),
[Uvicorn](https://uvicorn.dev/settings/),
[merge Compose](https://docs.docker.com/reference/compose-file/merge/).
