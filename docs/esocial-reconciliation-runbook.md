# Conferência de retornos eSocial — operação M20/Payroll

Commit 235; [ADR 0207](adr/0207-esocial-return-reconciliation.md).
O cockpit fica em `/ui/payroll/esocial/cockpit`. Compara os valores dos retornos XML
com holerites de lotes fechados do ERP. Não recalcula nem altera os holerites, não
aprova conformidade legal e não gera guias ou liquida pagamentos.

## Preparação e fronteiras

PostgreSQL principal, migration `0068 (head)`. Fazer backup e aplicar `alembic upgrade head`
no servidor conforme a governança do ambiente. O ciclo `0068 → 0067 → 0068` e a comparação
completa ORM/PostgreSQL são executados somente em banco descartável exclusivo.
Executar a esteira isolada a partir da raiz:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m scripts.check_esocial_reconciliation
.\.venv\Scripts\python.exe -m mypy erp tests migrations scripts/check_esocial_reconciliation.py
.\.venv\Scripts\python.exe -m ruff check erp tests migrations scripts
```

O runner cria/remove apenas banco e vhost de sua própria execução. Não usar downgrade
em base operacional com evidências nem remover volumes Docker. Reversão remove as
tabelas novas; restauração operacional exige backup compatível.
M20/RH continua proprietário da Folha; M21 continua Analytics. M12/Tesouraria mantém
sua decisão de pagamento independente. Conferência não modifica SoD ou alçadas.

## Permissões e segurança

| Permissão | Uso |
| --- | --- |
| `payroll.esocial.read` | Listar retornos, lotes fechados, relatórios e detalhes |
| `payroll.esocial.import` | Receber XML de totalizadores |
| `payroll.esocial.reconcile` | Criar relatório imutável de conferência |

As três exigem MFA nível 3, classificação restrita e escopo de empresa/grupo válido
no M1. Ausência de autenticação: 401; permissão/MFA: 403; recurso de outra empresa ou
inexistente: 404 sem enumeração. Dev Auth continua opt-in apenas local/test, sem elevar
automaticamente o nível padrão. Para homologação local, definir explicitamente
`DEV_AUTH_AUTHENTICATION_LEVEL=LEVEL_3` e grants apropriados.

`company_id` é obrigatório em todas as chamadas. Error Contract preserva request e
correlation IDs. `Cache-Control: no-store` inclui erros e uploads. Token só em memória,
sem Local Storage, Session Storage, cookies ou querystring. Logout, `pagehide` e troca
de empresa limpam dados; requisições antigas são abortadas e não repintam outro contexto.
Não habilitar logs de corpo HTTP/arquivos em proxies ou APM: há dados trabalhistas.

## Leiautes e mapa de comparação

Perfil: S-1.3 / NT 07/2026 revisada, pacote publicado em 23/11/2026.
Referências: [documentação técnica](https://www.gov.br/esocial/pt-br/documentacao-tecnica/documentacao-tecnica),
[leiautes](https://www.gov.br/esocial/pt-br/documentacao-tecnica/leiautes-esocial-versao-s-1-3-nt-07-2026-rev-20-10-2026/index.html)
e [XSD oficial](https://www.gov.br/esocial/pt-br/documentacao-tecnica/manuais/2026-11-23_esquemas_xsd_v_s_01_03_00-1-1.zip/).
O parser local não aplica XSD integral nem verifica XMLDSig: indica
`schema_validation=STRUCTURAL_S1_3` e `signature_verification=NOT_PERFORMED`.
Upload manual não prova autenticidade governamental. Conservar o arquivo original em
repositório documental corporativo controlado; o ERP guarda hash SHA-256 e normalização
mínima, sem XML bruto, dependentes ou informações médicas complementares.

| Evento | Retorno → ERP |
| --- | --- |
| S-5001 | `infoBaseCS` mensal, tipos 11/19 → base INSS; tipo 21 → rubrica INSS; `infoCpCalc` CR 108201, `vrCpSeg`/`vrDescSeg` → INSS calculado/descontado |
| S-5002 | `dmDev/totApurMen`, CR 056107: `vlrRendTrib`, `vlrPrevOficial`, `vlrCRMen` → rendimento tributável, INSS, IRRF do holerite; conserva perRef e dtPgto |
| S-5003 | `basePerApur`, tipos 11/15, `indIncid=1`: remFGTS/dpsFGTS → base e FGTS do trabalhador |
| S-5011 | `infoCPSeg/vrCpSeg` e `vrDescCP` → soma INSS dos holerites fechados, sem confundir encargos patronais |
| S-5013 | `basePerApur`, tipos 11/15, `indIncid=1`: baseFGTS/vrFGTS → soma base e FGTS dos holerites |

S-5001/5002/5003 são por CPF; S-5011/5013 são do empregador. CNPJ integral é validado
contra M1. Raiz de oito posições só entra se houver uma única empresa M1 correspondente;
ambiguidade bloqueia a importação sem revelar outros tenants. CPF do ERP vem da versão
de vínculo aprovada usada no cálculo, preservando titularidade histórica.

**Competência não é mês de caixa.** Exemplo: remuneração de outubro paga em novembro
usa `perRef=2026-10`, `dtPgto=2026-11-05` e S-5002 `perApur=2026-11`. Não alterar datas
para obter coincidência. A tela separa competência da Folha e filtro opcional do retorno;
ao conferir outubro, inclua também o S-5002 de novembro pertinente. `totInfoIR` não é
somado a `dmDev`, evitando duplicidade. Todos os lotes fechados da competência devem
integrar a seleção; um subconjunto não representa o consolidado do empregador.

## Fluxo diário no cockpit

1. Conectar com MFA/grants, escolher empresa e competência de remuneração, carregar.
2. Importar arquivos XML. São aceitos os cinco tipos ou um contêiner XML com vários
   eventos suportados. Até 8 MiB/arquivo, 100 eventos/arquivo, 100 mil nós e 64 níveis.
   DTD, entidades, XML inseguro, namespace diferente e valores não decimais são rejeitados.
3. Selecionar evidências de retorno e todos os lotes fechados. Na UI, até 100 arquivos
   podem ser importados sequencialmente: cada arquivo é uma transação independente.
   Se um falhar, os arquivos anteriores continuam importados; atualizar e conferir o
   histórico antes de repetir. Não há semântica tudo-ou-nada entre vários arquivos.
4. Executar conferência exata, ou registrar tolerância explícita de um centavo.
5. Ler lado a lado ERP, eSocial, delta e status. Valores monetários trafegam como strings
   e são calculados em Decimal; a UI não usa ponto flutuante para fazer cálculos financeiros.
6. Tratar diferenças nos sistemas de origem e gerar outro relatório. O anterior permanece
   imutável com os fingerprints dos holerites e IDs de retorno/lote utilizados.

Não trocar automaticamente retornos por ordem de chegada. Arquivos diferentes com o
mesmo event_id e conteúdo normalizado diferente são 409 `PAYROLL_CONFLICT`. Reenvio
idêntico é deduplicado. Uma retificação com novo ID deve ser selecionada explicitamente,
retirando da conferência a evidência superada e preservando ambas no histórico.

## Estados, ausências e lacunas

| Estado da comparação | Interpretação |
| --- | --- |
| MATCHED | Valor comparável coincide dentro da tolerância registrada |
| VALUE_MISMATCH | Delta fora da tolerância; delta = retorno menos ERP |
| MISSING_RETURN | Trabalhador/grupo esperado sem retorno selecionado correspondente |
| MISSING_PAYROLL | Trabalhador retornado sem holerite na origem selecionada |
| AMBIGUOUS | Mais de um retorno para o mesmo tipo/CPF/período; escolher a origem correta |
| NOT_COMPARABLE | Campo ausente, data de pagamento sem correspondência ou evidência insuficiente |

Ausência não é zero. Zero explícito no XML é comparado como zero. Não imputar valores
para fazer o relatório ficar verde. Para consolidados FGTS, indicador explícito de
ausência de movimento informa zero apenas quando não há grupos de bases.

Status do relatório: `DISCREPANCY_DETECTED` quando há diferenças/ausências/ambiguidades;
`INCOMPLETE` quando os valores comparáveis podem coincidir mas existem lacunas;
`MATCHED` requer cobertura suficiente sem divergência. Neste slice sempre se explicita
`RUBRIC_DETAIL_REQUIRES_SOURCE_S1200_S1210`: os totalizadores não permitem conferir cada
rubrica individual. O desconto INSS código 21 é conferido contra a rubrica INSS;
catálogo completo exige eventos de origem e S-1010 correlacionados, fora desta entrega.
Também se registra `EMPLOYER_CONTRIBUTIONS_NOT_CALCULATED_BY_PAYROLL` no S-5011.
Encargos patronais, suspensões, categorias/códigos não mapeados, complementos IRRF,
períodos anteriores e 13º anual demandam revisão específica. Anual não vira dezembro
automaticamente. Lacunas não liberam fechamento, pagamentos ou conformidade fiscal.

## Contratos REST

Prefixo `/api/v1/payroll/esocial`; Bearer, MFA nível 3 e query company_id obrigatórios.

| Método e rota | Uso |
| --- | --- |
| `POST /returns/upload` | multipart `file`, Idempotency-Key; resposta com items/inserted/duplicates |
| `GET /returns` | Lista com period opcional (período do retorno), page/page_size |
| `GET /returns/{id}` | Normalização mascarada, hash e ETag "1" |
| `GET /batches` | Lotes CLOSED por competência, sem dados bancários |
| `GET /cockpit` | Histórico da competência e estado do adaptador de consulta |
| `GET /reconciliations` | Histórico paginado de relatórios |
| `POST /reconciliations` | Nova conferência imutável, If-Match "0" e Idempotency-Key |
| `GET /reconciliations/{id}` | Relatório congelado, origens e ETag "1" |

POST de conferência recebe `competence: YYYY-MM-01`, `batch_ids` (1–100), `return_ids`
(1–1000) e `tolerance` string `0.00` ou `0.01`. Todos os IDs são tenant-bound.
Idempotência por ator/empresa/operação por 24h (ou TTL corporativo configurado).
Mesma chave/carga retorna o recibo; chave com outra carga é 409. Falha antes do commit
desfaz evidência e recibo. Repetir o mesmo comando após recuperação. Sem If-Match: 428;
precondição diferente de zero: 409 `VERSION_CONFLICT`. Upload acima do limite: 413;
XML/período/valor inválido: 422; infraestrutura: Error Contract sanitizado.
GETs não produzem Audit/Outbox nem inserem dados.

## Audit, Outbox e recuperação

Importação e conferência gravam evidência + deduplicação + Audit + Outbox na mesma
transação. Eventos `EsocialReturnImported` e `EsocialReconciliationCompleted` carregam
IDs, tipo, competência, status, contagens ou hashes; nunca CPF integral, salário,
certificado, senha ou XML. Publisher corporativo mantém entrega at-least-once.
Não há consumer que modifique Tesouraria ou Folha em resposta a esses eventos.
As três tabelas são append-only por triggers, inclusive contra TRUNCATE CASCADE;
versão fixa 1 e FK composta preservam a origem. Criar novo relatório substitui uma
decisão de conferência; não atualizar manualmente snapshots no SQL.

Falha Audit/Outbox: rollback completo comprovado. Resposta perdida após commit: repetir
mesma Idempotency-Key e mesma carga, depois consultar histórico. Outbox atrasado: recuperar
publisher, sem reenviar XML ao governo. Divergência: corrigir origem e selecionar novo
retorno; não alterar o holerite fechado. Raiz CNPJ ambígua: corrigir governança de M1,
sem cadastro paralelo para contornar tenant. Guardar request/correlation IDs no chamado.

## Consulta A1 para homologação futura

Upload/conferência funcionam sem certificado. `query_adapter=AWAITING_A1_HOMOLOGATION`
é exibido pela API. Porta EsocialQueryPort e EsocialMtlsQueryAdapter ficam separados.
Não há executor HTTP genérico nem transmissão automática. O transporte aceita somente
hosts oficiais e caminhos de consulta/identificadores/download conhecidos, com TLS
verificado, sem redirects ou proxies de ambiente e resposta limitada a 8 MiB.
A1 exige RSA >=2048, validade temporal e titular CNPJ no SAN ICP-Brasil; chave privada
temporária é criptografada e removida após carregar o contexto SSL. Senha não é retida.

Para a próxima homologação: instalar cadeia confiável no servidor, conferir titular e
procuração (fluxo de procurador ainda pendente), selecionar ambiente/endpoint, validar
builder SOAP, action, namespaces, recibos e quotas vigentes antes de ativar o transporte.
Não fornecer PFX/senha por esta API ou pela UI. Não desabilitar verificação TLS para
resolver certificado. Nenhum certificado real, chamada produtiva ou transmissão foi
utilizado para validar esta entrega; testes usam certificados sintéticos e MockTransport.
Referência de serviços: [Produção Restrita](https://www.gov.br/esocial/pt-br/acesso-ao-sistema/ambiente-de-producao-restrita/ambiente-de-producao-restrita/).

## Evidências

Unidades em `tests/unit/modules/payroll/test_esocial.py` e `test_esocial_query.py`;
PostgreSQL em `tests/integration/test_esocial_reconciliation.py` e `test_esocial_schema.py`;
Chromium desktop/mobile em `test_esocial_browser.py`. Artefatos em `test-results/commit-235-*`.

### Resultado técnico de 29/11/2026

- 328 testes focados aprovados, incluindo concorrência, rollback, Chromium e schema.
- Execução global: 3.411 aprovados e uma falha no teste histórico da Migration 0067,
  que aplicava `head` (agora 0068) antes de exigir 0067. O teste passou a aplicar sua
  revisão explicitamente. Nenhum código de aplicação mudou após a execução global.
- Reexecução dos três testes de schema 0066/0067/0068: 3 aprovados. Com isso, todos
  os 3.412 casos da suíte foram validados; o relatório global original conserva a
  falha histórica e o relatório de reexecução comprova a correção, sem ocultá-la.
- Cobertura global com branches: 92,34% (linhas 94,38%; branches 83,41%).
  Novo domínio de conferência: 100% de linhas e branches. A cobertura global foi
  medida na execução completa, antes da correção exclusiva do teste histórico.
- Ruff aprovado em `erp tests migrations scripts`; Mypy sem erros em 1.189 arquivos
  (`erp tests migrations scripts/check_esocial_reconciliation.py`).
- Migration 0068 reversível e comparação completa ORM/PostgreSQL sem drift em base
  descartável. O banco operacional não foi migrado por esta validação.

Relatórios: `commit-235-global.xml`, `commit-235-global-coverage.json`,
`commit-235-schema-recheck.xml`, `commit-235-focused.xml`, seus logs e capturas em
`test-results/commit-235-browser/`. Há um aviso preexistente de depreciação do
alias AnyIO utilizado pelo Starlette TestClient, sem falha associada.
