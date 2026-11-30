# ADR 0207 — Conferência de retornos eSocial contra a Folha fechada

Status: implementado no Commit 235; extensão de M20/RH, dentro de `payroll`.
M21 permanece Analytics/BI. Complementa as ADRs 0203 e 0204.

## Referência e escopo

Base consultada em 29/11/2026: eSocial S-1.3, NT 07/2026 revisada, pacote XSD de
23/11/2026, conforme [documentação técnica oficial](https://www.gov.br/esocial/pt-br/documentacao-tecnica/documentacao-tecnica)
e [leiautes oficiais](https://www.gov.br/esocial/pt-br/documentacao-tecnica/leiautes-esocial-versao-s-1-3-nt-07-2026-rev-20-10-2026/index.html).
Os nomes de campos são mapeados por caminho e namespace, sem busca global por nome.
O parser faz validação estrutural do perfil suportado; não declara validação XSD completa,
assinatura XMLDSig ou autenticidade de um upload manual.

S-5001, S-5002 e S-5003 são por trabalhador. S-5011 e S-5013 são consolidados do
empregador. O reconciliador mantém esses escopos separados. Não usa o total patronal
de contribuições sociais como se fosse o INSS descontado dos trabalhadores.
S-5002 considera `perApur` de caixa, `dmDev/perRef` de remuneração e `dtPgto`.
Resumo `totInfoIR` não é somado novamente aos demonstrativos `dmDev`.

## Decisão de domínio

Motor puro determinístico usa `Decimal`, contexto local de precisão 38, entradas
imutáveis e diferença assinada retorno menos ERP. Tolerância padrão é exata (R$ 0,00);
o operador pode registrar R$ 0,01 para arredondamento. A política fica congelada no
relatório. Ausência de campo não equivale a zero; ausência de trabalhador/retorno é
divergência explícita. Duas evidências para o mesmo trabalhador/evento/período geram
`AMBIGUOUS`, sem eleição implícita de “último arquivo”.

Referências usam exclusivamente lotes `CLOSED` da competência. O CPF vem da versão
aprovada de vínculo referenciada em `calculation_binding`, não do cadastro atual.
Todos os lotes fechados da competência devem ser selecionados para não comparar um
subconjunto com consolidados do empregador. O lock corporativo de comandos da Folha
serializa a captura com fechamentos simultâneos. Holerites e seus fingerprints são
preservados. Este fluxo não altera remuneração, alçadas, fechamento ou pagamentos.

## Lacunas explicáveis

Totalizadores não são arquivos completos de rubricas. É possível conferir o desconto
de INSS representado no código 21 do S-5001 contra a rubrica INSS, e os demais valores
totalizados mapeados; conferir todo código de rubrica exige S-1200/S-1210 e catálogo
S-1010 correlacionados. O motor registra essa lacuna e não inventa essas linhas.
O Payroll atual não calcula todos os encargos patronais do S-5011; a comparação
implementada limita-se ao INSS do segurado. Eventos anuais, ajustes de períodos
anteriores, suspensões, códigos fora do perfil e dados complementares geram lacunas.
Mesmo com todos os valores comparáveis coincidentes, o relatório indica `INCOMPLETE`
quando houver cobertura parcial. Não há aprovação automática de conformidade fiscal.

## Persistência e segurança

Migration 0068: `payroll.esocial_return`, `payroll.esocial_reconciliation` e
`payroll.esocial_reconciliation_source`. PKs/FKs compostas incluem `company_id`, inclusive
os vínculos a retornos e lotes. Triggers impedem UPDATE/DELETE/TRUNCATE da evidência.
Versão fixa 1 identifica a natureza append-only; nova conferência cria outro relatório.
Gravação de evidência, deduplicação, Audit e Outbox é atômica. Repositórios não controlam
commit/rollback. Eventos `EsocialReturnImported` e `EsocialReconciliationCompleted`
levam apenas metadados, sem CPF, valores de salário ou XML.

Employer CNPJ é conferido com M1 pela composition root. Raiz de oito posições só é
aceita quando identifica unicamente uma empresa no M1; raiz ambígua é bloqueada.
Uploads exigem ator autorizado com MFA nível 3 e escopo de empresa, limites de bytes,
nós e profundidade. Entidades, DTDs e acesso externo são proibidos. O XML original não
é armazenado: conservam-se SHA-256 e os dados normalizados necessários à comparação.
CPF integral fica restrito ao servidor; respostas, auditoria e Outbox usam máscara ou
referências técnicas. Todas as respostas são `Cache-Control: no-store`.

## Consulta com A1

Porta de consulta e adaptador mTLS ficam isolados da importação. O transporte fica
desabilitado por padrão e não é exposto como executor genérico na API. A1 PKCS#12:
chave RSA, validade temporal e titularidade ICP-Brasil SAN são verificadas; chaves
temporárias PEM ficam criptografadas e são removidas após carregamento do contexto TLS.
Somente HTTPS em hosts e caminhos de consulta/download explicitamente permitidos,
verificação de servidor ativa, redirects/proxies de ambiente desabilitados e resposta
limitada. Sem retry automático que consuma quotas de consulta.
Homologação real do certificado, cadeia, procuração, contratos SOAP/ações vigentes e
quotas do serviço permanece pendente, conforme o escopo autorizado. Não se transmitiu
nenhum evento ou requisição com certificado real durante esta entrega.
