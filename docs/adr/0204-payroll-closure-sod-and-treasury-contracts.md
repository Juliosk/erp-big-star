# ADR 0204 — Holerites imutáveis, fechamento SoD e fronteira de Tesouraria

Status: aceito para o Commit 230; Payroll como extensão de M20/RH, M21 Analytics preservado.

Evolução no Commit 231: persistência tenant-bound de lotes/holerites e recepção Inbox entregues conforme [Payroll persistence](../payroll-persistence.md). A fronteira transacional continua na aplicação. Publicação de fechamento da Folha e integração de pagamentos M12 permanecem futuras; a Outbox do fechamento RH é preservada.

## Holerite e fechamento

`PayStub` é imutável, com entrada completa, tabela de vigência, catálogo de rubricas, linhas e apuração de IRRF congelados. O SHA-256 de serialização canônica identifica o conteúdo calculado e suas fontes. Não substitui assinatura digital, controle de acesso ou evidência de publicação. Revisões geram novos valores; não existe mutação de holerite já emitido.

`PayrollBatch`: `DRAFT → PENDING_APPROVAL → CLOSED`. Somente DRAFT aceita substituição/inclusão de holerites e acumula todo autor de preparação/ajuste, inclusive autores de eventos variáveis e de versões substituídas. Não há exclusão de histórico que permita lavar a SoD. Um lote contém no máximo um holerite por empregado e uma identidade de cálculo por empresa/competência.

O responsável pelo fechamento deve ser diferente de **todos** os preparadores e ajustadores históricos. Violação gera `SOD_VIOLATION`, independentemente de permissões ou MFA. Não há superusuário ou override para autoaprovação. Fechamento exige lote não vazio, estado pendente e concessão de `payroll.batch.approve` **e** `payroll.batch.close` no adaptador de autorização.

## RBAC, MFA e isolamento

Permissões: `payroll.batch.read`, `payroll.batch.prepare`, `payroll.batch.adjust`, `payroll.batch.approve`, `payroll.batch.close`, `payroll.stub.read`, `payroll.rubric.manage`, `payroll.table.manage`. Dados RESTRICTED. Leitura de metadados de lote: risco HIGH; demais permissões: CRITICAL com autenticação Nível 3. Escopo corporativo autorizado pelo contrato público M1 com `company_id`; grant de filial sozinho não abre os salários da empresa inteira. Default deny. Dev Auth continua desligado por padrão e seu nível não é elevado implicitamente.

Valores salariais e eventos ficam fora de `repr`. APIs posteriores deverão aplicar `Cache-Control: no-store`, RBAC/MFA, anti-enumeração, logs sem dados salariais e token somente em memória. Nenhuma rota HTTP é entregue neste slice.

## Fronteiras M20 / MDM / M12

- RH fornece identidade, contrato e apuração fechada por contrato público enriquecido; o DP não altera batidas brutas nem reabre espelho.
- MDM continua proprietário de titularidade, conta e PIX. Não há cópia de regras bancárias ou consulta a seus modelos privados. O snapshot de favorecido validado será capturado pelo futuro adaptador de pagamento antes da execução, evitando drift silencioso.
- O fechamento produz apenas `PayrollPaymentInstruction` puro: empresa, lote, holerite, empregado, competência, data, líquido, autores de preparação, fechador e fingerprint. O consumidor M12 deverá preservar estes dados e validar elegibilidade/RBAC/SoD da tesouraria. Preparadores e fechador não devem aprovar/liberar seu próprio pagamento na cadeia de execução.
- M12/Tesouraria é proprietário de provisão, lote bancário, remessa, confirmação e liquidação. `CLOSED` não significa `PAID`. Não existe execução bancária, geração CNAB ou escrita em títulos neste commit.

`PayrollBatchClosed` e `PayrollPayableRequested` são nomes reservados para a futura integração transacional. Ao introduzir persistência, estado + Audit + Outbox devem compartilhar a transação, Inbox deduplica por empresa/lote/versão e falha deve reverter todo o fechamento. Aqui há somente valores puros de saída, sem publicação simulada ou promessa de entrega.

## Validação e evolução

Testes devem impedir fechamento por criador, calculista, autor de verba variável e ajustadores de versões antigas; bloquear escopos cruzados; validar determinismo e imutabilidade; verificar MFA/default deny no contrato M1. Cobertura de linhas e branches do domínio 100%, Ruff/Mypy sem pendências. Evoluções: persistência tenant-bound, consumer RH, serviços/APIs, fechamento Outbox/Inbox e integração M12, cada qual com testes transacionais reais. eSocial, homologação DP e pagamentos reais seguem fora do escopo da fundação.
# Adendo operacional do Commit 232

Vínculo explícito RH/CPF/MDM com titularidade e aprovação independente autorizado pelo
responsável do projeto. A Folha conserva revisões append-only e valida versões no cálculo
e fechamento. Pendências de TimePeriodClosed são classificadas em evidência suplementar,
sem reescrever o evento legado. Histórico tributário e dias remunerados são declarações
obrigatórias da DP. Atribuição única empresa/colaborador/competência impede duplicação.

PayrollPayableRequested entrega um contrato salarial próprio ao Inbox M12, sem simular
origem de compras ou matching. O recebimento M12 é PENDING_APPROVAL e não liquidação;
execução bancária salarial requer evolução posterior da Tesouraria. Uma pendência pode
retornar de PENDING_APPROVAL para DRAFT com justificativa; CLOSED continua irreversível.
