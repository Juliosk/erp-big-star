# ADR 0199 — Batidas de REP e apuração de jornada

- **Status:** Accepted
- **Decisão:** Commit 222

## Implementação de ingestão no Commit 224

`AfdParser` recebe os bytes originais ISO-8859-1 com CRLF, cabeçalho,
registros em ordem crescente de NSR, trailer e registro de assinatura.
Valida larguras, tipos, datas, identificação da fonte, contagens e CRC dos
registros 1–5. Para REP-A/P usa CRC-16/KERMIT. Para REP-C a configuração
do modelo informa KERMIT ou CCITT-FALSE. As marcações tipo 7 verificam
a cadeia SHA-256, com hash anterior explícito para fragmentos que dele
dependam. O arquivo original é preservado em `hr.rep_import` com SHA-256.
A validação criptográfica da assinatura, incluindo P7S destacado, é
registrada como `NOT_PERFORMED` neste slice.

O cadastro confiável `RepSource` deve vir da configuração da integração.
O de/para de CPF para vínculo é específico da empresa, sequência REP e
vigência. Registros de vínculos sobrepostos são rejeitados. A ingestão
rejeita o lote inteiro quando encontra identidade sem de/para ou NSR
conflitante. Replays preservam a marcação original e sua autoria.

`ControlIdApiAdapter` usa HTTPS, sessão efêmera, `mode=671` e
`headerTop=true` em `get_afd.fcgi`. O transporte TLS pertence ao chamador
e deve confiar no certificado do equipamento. Sessões e senhas ficam
excluídas dos logs do adaptador. `ControlIdPushAdapter` recebe AFD original
repassado por um gateway autenticado e valida sua sequência REP. Para
notificações específicas de firmware, o gateway pode disparar o download
pela API documentada. A compatibilidade com equipamento real requer
arquivos e testes do modelo e firmware instalados.

A apuração usa um limite de dia operacional explícito. Por exemplo, um
turno 22h–6h pode usar 12h como limite para manter entrada e saída na mesma
data de trabalho. Cada dia coberto pelo vínculo precisa de uma escala,
inclusive descanso. Ocorrências de marcação incompleta, escala ausente ou
prorrogação noturna pendente bloqueiam o fechamento. Alterações nos dados
de origem invalidam a apuração antes do fechamento. Batidas recebidas após
o fechamento são preservadas e sinalizadas na auditoria da ingestão.

## Decisão

O subdomínio `time_attendance` recebe batidas imutáveis de REP-C, REP-A ou
REP-P regular para o estabelecimento. A fronteira de integração aceita
adaptadores de AFD e de transporte, inclusive Control iD via Push quando o
modelo e o firmware fornecerem a identidade fiscal da mesma batida. AFD e
Push devem resolver o mesmo identificador de sequência e o NSR original.
Identificadores de requisições, de usuários e de logs de acesso são
insuficientes para substituir o NSR.

`rep_serial` identifica a sequência fiscal cadastrada. É o serial do
equipamento quando ele delimita a sequência. Para REP-P ou REP-A com
sequências por estabelecimento, o cadastro deve qualificar a identidade do
registrador com o estabelecimento. O domínio usa `(rep_serial, nsr)` e a
persistência deve garantir unicidade em `(company_id, rep_serial, nsr)`.
Replays com os mesmos fatos são deduplicados. Reuso da chave com fatos
divergentes exige revisão.

A integração futura deverá guardar o AFD original, os metadados de
proveniência, fuso e as evidências de integridade aplicáveis ao tipo de REP.
`RawClockPunch` conserva o instante canônico em UTC. A normalização
de transporte deve ser explícita e a resolução de empregado deve ocorrer
antes de criar o objeto. Registros recebidos fora da jornada são
preservados. Ajustes de apuração devem ter trilha própria com autor, motivo
e origem, preservando as batidas originais. Espelho, AEJ e validação do AFD
pertencem às etapas de adaptação e tratamento.

## Apuração inicial

- `WorkSchedule` é o recorte diário do horário contratual com fuso explícito
  e intervalos de trabalho ordenados. Uma escala sem intervalos representa
  um dia sem trabalho programado.
- O cálculo exige marcas pareáveis e coerentes com a estrutura do dia
  programado. Marcas incompletas, extras em um dia programado ou com
  horários simultâneos exigem tratamento. Jornada cruzando meia-noite
  mantém a data operacional informada no horário contratual.
- O art. 58, § 1º, da CLT é aplicado aos desvios absolutos entre marcas e
  horários previstos, com limites inclusivos de 5 minutos por marca e
  10 minutos no total diário. Dentro dos dois limites, o saldo usa a
  jornada prevista. Fora deles, usa a duração efetiva integral. O motor
  conserva o tempo físico e a base de saldo como valores separados.
- A faixa noturna urbana do art. 73 é calculada no fuso da jornada,
  entre 22h e 5h, descontando os intervalos sem trabalho. A duração
  equivalente usa a proporção exata de 3.600 para 3.150 segundos. As
  horas após 5h no mesmo turno são sinalizadas quando houve trabalho
  noturno. A elegibilidade da prorrogação depende de decisão expressa
  baseada no regime e nas normas aplicáveis, inclusive para jornadas
  mistas. A política de revisão bloqueia o fechamento enquanto houver
  prorrogação pendente.

O saldo diário é uma diferença de duração para conferência. A camada de
folha será responsável pelo adicional monetário, banco de horas e regras
específicas, como jornada rural, 12x36, ponto por exceção e tratamentos de
intervalo. A homologação da integração depende do modelo, do
estabelecimento e de testes com arquivos reais.

## Referências

- [CLT, arts. 58, 73 e 74](https://www2.camara.leg.br/legin/fed/declei/1940-1949/decreto-lei-5452-1-maio-1943-415500-normaatualizada-pe.html)
- [Portaria MTP nº 671/2021, arts. 74, 75, 81 e 82](https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/legislacao/portarias-1/portarias-vigentes-3/PDFPortarian671de8denovembrode2021compilada08.07.2025.pdf)
- [Portal REP do MTE, leiautes e orientação oficial](https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/inspecao-do-trabalho/fiscalizacao-do-trabalho/rep)
- [Perguntas e respostas do MTE, inclusive sequência de NSR por estabelecimento](https://www.gov.br/trabalho-e-emprego/pt-br/assuntos/inspecao-do-trabalho/fiscalizacao-do-trabalho/Perguntas%20e%20Respostas%20REP)
- [TST, Tema 92 sobre prorrogação em jornada mista](https://www.tst.jus.br/documents/10157/0/IRR092.pdf/ff6271f8-d3bd-8309-0809-150bd906207b)
- [Control iD, API do REP iDClass](https://www.controlid.com.br/suporte/api_idclass_latest.html) e [importação de AFD no RHiD](https://www.controlid.com.br/suporte/manual_rhid/rep/comunicacoes/)
