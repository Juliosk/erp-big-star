# Master Data Management

Owner da nova identidade canônica de parceiros, papéis, endereços e vínculos
bancários/PIX por `company_id`. Não substitui cadastros operacionais legados nem
executa pagamentos, folha ou decisões fiscais.

| Camada | Responsabilidade |
| --- | --- |
| `domain` | Agregados imutáveis, validação de CPF/CNPJ/exterior, endereço, banco e PIX |
| `application` | Casos de uso, RBAC/MFA, portas de persistência/transação e snapshots mínimos |
| `infrastructure` | Repositórios PostgreSQL e unidade de trabalho com Audit/Outbox |
| `api` | DTOs estritos, Error Contract, ETag/If-Match e no-store |

O domínio usa apenas biblioteca padrão e seu próprio pacote. Serviços não
importam HTTP/ORM/adaptadores. Autorização usa contratos públicos M1;
composição de dependências fica em `erp/apps/api/app.py`. Outros owners não
devem importar entidades ou adaptadores privados MDM. A futura integração
exige contratos públicos explícitos e preservação de snapshots históricos.

Persistência: migration `0064`, schema `master_data`, PKs/FKs compostas com
`company_id`. Repositórios não controlam transações. Cada mutação efetiva da
aplicação grava estado, Audit e evento Outbox no mesmo boundary PostgreSQL.
Papéis iniciais também exigem `mdm.partner.role_manage` e nível 3.

API: `/api/v1/master-data/*`. UI: `/ui/master-data/cockpit`.

- [Runbook operacional](../../../docs/master-data-runbook.md)
- [Contrato de persistência](../../../docs/master-data-persistence.md)
- [Relatório de encerramento](../../../docs/master-data-closure.md)
- [ADR de parceiros](../../../docs/adr/0201-mdm-business-partners.md)
- [ADR de banco e PIX](../../../docs/adr/0202-mdm-banking-and-pix.md)
