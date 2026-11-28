# ADR 0202 — Dados bancários e PIX vinculados ao parceiro

- Status: Accepted.
- Entrega: Commit 227 — domínio puro, RBAC e testes.
- Continuação: Commit 228 — contas/PIX tenant-bound, conforme [contrato de persistência](../master-data-persistence.md).
- Continuação: Commit 229 — projeções mascaradas, MFA e manutenção transacional conforme [runbook MDM](../master-data-runbook.md).
- Decisão de DoR do usuário: **validação estrutural agora; DVs por banco depois**.

## Modelo e vínculo

`BankAccount` é um agregado imutável com IDs de conta, empresa e parceiro,
identidade fiscal do titular, coordenadas bancárias, tipo, estado, versão e
chaves `PixKey`. Contas corrente, poupança e pagamento são representadas.
`BankCoordinates` e `PixKey` são VOs; o parceiro e a conta são agregados separados.

`BankAccount.create` recebe o parceiro validado e deriva seu tenant, ID e titular.
`validate_partner` verifica novamente empresa, parceiro, identidade e estado
ativo antes de uso. A futura aplicação deve chamar essa validação com o parceiro
atual, sem confiar em IDs enviados pelo cliente. Contas de terceiros exigem um
processo de exceção próprio e não são liberadas por este slice.

CPF/CNPJ usados como chave PIX devem coincidir com a identidade do titular da
conta. E-mail, telefone e EVP são apenas estruturalmente validados; não provam
titularidade. Uma conta inativa não recebe novas chaves e sua desativação preserva
os dados anteriores. Alterações efetivas retornam nova versão.

## Validação estrutural

- Exigir COMPE ou ISPB; COMPE tem três dígitos ASCII e ISPB tem oito caracteres
  ASCII canônicos, conforme o formato de participante do DICT consultado.
  O formato não verifica existência, autorização ou correspondência COMPE/ISPB.
- Agência preserva de um a cinco dígitos; número de conta preserva de um a vinte
  dígitos. Zeros à esquerda não são removidos e números não viram inteiros.
- DV de agência admite até uma posição e DV de conta até duas, alfanuméricas
  canônicas. Ausência de DV não é preenchida com um dígito inventado.
- `require_cnab240_compatible` exige COMPE e conta de até doze dígitos. A
  estrutura mais ampla do cadastro não autoriza truncamento na remessa.
- O layout FEBRABAN define campos de agência, conta e seus verificadores;
  verificadores de duas posições têm posições próprias no layout. Não há neste
  lote um algoritmo universal de DV, geração de remessa ou adapter bancário.

As políticas de DV por instituição, catálogo oficial de bancos/participantes,
confirmação de conta/titular e homologação bancária ficam para evolução própria.
A escolha do usuário evita apresentar uma checagem de largura como comprovação
de autenticidade bancária. Nenhuma conta é marcada como homologada pelo domínio.

## Chaves PIX

Tipos: `CPF`, `CNPJ`, `PHONE`, `EMAIL`, `EVP`. Os documentos reutilizam o VO fiscal
puro do próprio MDM. Telefone exige formato E.164 com sinal `+`; e-mail é
normalizado para minúsculas e respeita sintaxe DICT e limite de 77 caracteres.
EVP mantém a estrutura hexadecimal canônica do UUID, sem exigir uma versão
arbitrária nem gerar uma chave que se anuncie como registrada no DICT.

A normalização produz valores estáveis; duplicidades normalizadas na mesma
conta são rejeitadas. A unicidade entre contas da mesma empresa depende do futuro
repositório transacional e de restrição tenant-bound; o domínio isolado não
afirma verificar registros que não carregou. Empresas diferentes mantêm escopos
independentes. O vínculo/portabilidade e a prova de posse no DICT não são simulados
por um bool `verified` fornecido pelo cliente.

## Proteção e RBAC

| Permissão | Finalidade | Step-up |
| --- | --- | --- |
| `mdm.banking.read` | Consultas futuras mascaradas | Permissão e escopo |
| `mdm.banking.manage` | Manutenção de dados bancários/PIX | Nível 3 |
| `mdm.banking.read_sensitive` | Leitura futura de dados sem máscara | Nível 3 |

Todas são RESTRICTED. O M1 exporta `AuthenticationLevel` por seu contrato público
para que a política seja declarada sem importar seus detalhes privados. A
autorização MDM impõe default deny, tenant e step-up. Permissões não substituem
aprovação de pagamento ou SoD da Tesouraria/M22.

Valores de documentos, nomes, agência/conta, logradouro/CEP e chaves são omitidos
dos `repr` dos agregados/VOs sensíveis. Cidade, UF, país e códigos de instituição
podem aparecer. `TaxIdentity.reference` oferece somente referência
mascarada. APIs futuras devem aplicar projeções/field-level security: omitir um
campo de `repr` não é sanitizar `asdict` ou autorizar JSON completo.

M12 permanece owner da execução e liquidação financeira. Seus snapshots de
favorecido não são substituídos retroativamente por esta fundação. A integração
futura usará contratos públicos, Audit, Outbox e versionamento, com a transação
na aplicação. Não se implementam banco, HTTP, DICT real, migrations ou pagamento
neste commit. Folha/DP permanece no bloco de roadmap posterior.

## Referências oficiais

- [FEBRABAN CNAB 240, versão 10.11](https://cmsarquivos.febraban.org.br/Arquivos/documentos/PDF/Layout%20padrao%20CNAB240%20V%2010%2011%20-%2021_08_2023.pdf), campos G001/G008–G012.
- [Banco Central — API DICT](https://www.bcb.gov.br/content/estabilidadefinanceira/pix/API-DICT.html), tipos/formato de chaves e participante.

As fontes foram conferidas em 28/11/2026. Testes de domínio exigem cobertura
integral de linhas/branches e não realizam consultas à rede.
