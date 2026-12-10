# Auditoria de Notas Fiscais — Software para Persistência de Dados

Sistema híbrido de persistência (**SQLite + Elasticsearch**) para auditoria e busca por similaridade em notas fiscais com dados não padronizados. O **SQLite é a única origem de escrita**; o Elasticsearch é uma visão de leitura mantida em sincronia por um middleware orientado a eventos (**Outbox → RabbitMQ → Elasticsearch**), a integração contínua.

## Sumário

1. [Visão geral](#visão-geral)
2. [Pré-requisitos](#pré-requisitos)
3. [Como rodar](#como-rodar)
4. [Como acessar cada funcionalidade](#como-acessar-cada-funcionalidade)
5. [Testes](#testes)
6. [Problemas comuns](#problemas-comuns)
7. [Estrutura do repositório](#estrutura-do-repositório)
8. [Estado da Entrega 2](#estado-da-entrega-2)
9. [Divisão por integrante e contribuições](#divisão-por-integrante-e-contribuições)
10. [Banco de dados SQLite](#banco-de-dados-sqlite)
11. [Mapping do Elasticsearch](#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
12. [Integração entre os bancos](#integração-entre-os-bancos)
13. [Busca de auditoria (integrante 8)](#busca-de-auditoria-integrante-8)

---

## Visão geral

| Componente | Tecnologia | Onde |
| :--- | :--- | :--- |
| Banco relacional | SQLite: a base de demonstração é versionada como `database/carga_inicial.sql.gz` (somente leitura); a cópia de trabalho `database/db_relacional` é criada a partir dela na primeira execução e fica fora do Git | `database/` |
| Banco documental | Elasticsearch 8.13.4 (Docker) | `infra/docker-compose.yml` |
| Fila de mensagens | RabbitMQ 3 + FastStream (Docker) | `infra/docker-compose.yml` |
| CRUD relacional | SQLAlchemy | `src/persistencia/orm.py` |
| CRUD documental | `elasticsearch-dsl` | `src/persistencia/odm.py` |
| Desktop | Tkinter (MVC) | `src/aplicacao/desktop/` |
| Web | FastAPI: `/crud` e `/busca` | `src/aplicacao/servidor.py` |
| Integração | Controle de estado, outbox, publicador, consumidor, reconciliação | `src/integracao/` |

## Pré-requisitos

- **Python 3.10 ou superior** (o código usa a sintaxe `str | None`).
- **Docker** com Docker Compose, aberto e funcionando (para Elasticsearch e RabbitMQ).
- **Tkinter**, apenas para o desktop. No Windows e no macOS ele já vem com o Python. No Linux: `sudo apt install python3-tk`.
- Portas livres: `8000` (servidor), `9200` (Elasticsearch), `5672` e `15672` (RabbitMQ), `5601` (Kibana, opcional).

## Como rodar

Todos os comandos são executados **na raiz do repositório**.

### 1. Ambiente Python

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Subir a infraestrutura (Docker)

Escolha **uma** das opções.

**Opção A — só o Elasticsearch.** Só serve para consultar (`/busca` e a leitura do `/crud`): sem RabbitMQ a integração fica em `falha` e o `/crud` não grava.

```bash
docker compose -f infra/docker-compose.yml up -d elasticsearch
```

**Opção B — Elasticsearch + RabbitMQ (recomendada).** Necessária para a integração contínua (publicador e consumidor), que habilita a escrita no `/crud`.

```bash
docker compose -f infra/docker-compose.yml up -d elasticsearch rabbitmq
```

Acrescente `kibana` à lista se quiser o Kibana em `http://localhost:5601`. Para ele, use `docker compose -f infra/docker-compose.yml --profile kibana up -d elasticsearch rabbitmq kibana`.

Espere o Elasticsearch ficar pronto (leva de 30 a 60 segundos):

```bash
curl http://localhost:9200
```

> **Alternativa com script.** `infra/iniciar.sh` (Linux/macOS) e `infra/iniciar.bat` (Windows) sobem o Elasticsearch e o RabbitMQ e esperam os dois ficarem prontos; `--kibana` sobe o Kibana junto. Depois, rode o servidor (passo 3).

### 3. Subir o servidor (e a integração contínua)

```bash
python -m src.aplicacao.servidor
```

Na primeira execução o servidor restaura `database/carga_inicial.sql.gz` (versionado, **nunca alterado**) em `database/db_relacional` (ignorado pelo Git; leva alguns segundos), instala nele o outbox e as tabelas de controle, liga o modo WAL e passa a usar essa cópia. Nas execuções seguintes a cópia existente é preservada. O mesmo processo inicia o **publicador** e o **consumidor** da integração contínua; não existe mais carga manual nem processos separados. Na ativação, o índice é preparado e o Elasticsearch é conferido contra o SQLite (o SQLite sempre prevalece). Se o índice acabou de ser criado (primeira execução), a **carga em massa** grava as notas direto do SQLite no Elasticsearch, em lotes e em paralelo, sem passar pela fila (veja [Integração entre os bancos](#integração-entre-os-bancos)); depois disso, tudo é incremental. O servidor escuta em `0.0.0.0:8000`, sem recarga automática. Para acessar de outra máquina da rede, use `http://<ip-da-máquina>:8000`.

Para **apagar tudo no Elasticsearch e sincronizar do zero** com o banco relacional, inicie com:

```bash
python -m src.aplicacao.servidor --forcar
```

O `--forcar` é recusado se a integração estiver desativada (ative-a antes em `/integracao`). Ele nunca altera o SQLite e refaz a carga pela carga em massa.

### 4. Integração contínua: estados e `/integracao`

A página `http://localhost:8000/integracao` liga e desliga a integração (o estado fica gravado no banco), mostra cada componente (SQLite, publicador, RabbitMQ, consumidor, Elasticsearch), as pendências e as notas que caíram na DLQ, com o botão **Reenviar falhas**.

| Estado | Significado | `/crud` |
| :--- | :--- | :--- |
| `ativa` | tudo no ar e sincronizado | lê e **escreve** |
| `sincronizando` | tudo no ar, conferência em andamento | somente leitura |
| `falha` | algum componente fora do ar | somente leitura |
| `desativada` | desligada pelo usuário | somente leitura |

Sem integração ativa o Elasticsearch fica **somente leitura** (a `/busca` continua funcionando) e não existe escrita offline nele. O desktop continua gravando no SQLite; os eventos se acumulam no outbox e seguem quando a integração volta. Consulta rápida do outbox: `python -m src.integracao.outbox --status`.

> O `database/db_relacional` é recriado a partir da carga versionada se for apagado (as alterações locais se perdem). Para criá-lo sem subir o servidor: `python -m database.scripts.inicializar_banco`. Para usar outro arquivo, aponte `DB_RELACIONAL_PATH` para um SQLite que já exista: fora do caminho padrão nada é criado automaticamente e o sistema responde com `FileNotFoundError`.
>
> Para conferir a base contra as regras RN01, RN03 e RN08 (somente leitura): `python -m database.scripts.conferir_base` (código de saída 0 = conforme, 1 = violações, 2 = banco ausente; resultado em [docs/conferencia-da-base.md](docs/conferencia-da-base.md)).

### 5. (Opcional) Desktop MVC

Não precisa de Docker. Usa direto o SQLite local (`database/db_relacional`), que é criado na primeira execução se ainda não existir; as gravações do desktop já entram no outbox.

```bash
python -m src.aplicacao.desktop_mvc
```

Em cada aba:
- **Filtro "ID"** (igualdade exata) em Participantes, Produtos e Notas; em Itens, filtros por ID da nota e por ID do produto. Combina com os demais filtros da aba.
- **Botão de ordem** (à direita, acima da tabela): um clique passa para a próxima ordem. Participantes e Produtos alternam entre "mais antigos primeiro" (ID crescente, padrão) e "mais recentes primeiro" (ID decrescente). Notas alternam entre o padrão (data e ID crescentes), "data mais recente" e "ID mais recente". A ordem vale antes da paginação e, ao mudar, a lista volta à primeira página.

### Variáveis de ambiente

Todas são opcionais e estão definidas em `src/config.py`.

| Variável | Padrão |
| :--- | :--- |
| `DB_RELACIONAL_PATH` | `database/db_relacional` (cópia criada de `database/carga_inicial.sql.gz`; só o caminho padrão é criado automaticamente) |
| `ES_URL` | `http://localhost:9200` |
| `ES_INDEX` | `notas_fiscais_auditoria` |
| `RABBITMQ_HOST` / `RABBITMQ_PORT` | `localhost` / `5672` |
| `RABBITMQ_USER` / `RABBITMQ_PASS` | `admin` / `admin123` |
| `RABBITMQ_URL` | montada a partir das variáveis acima |
| `SERVIDOR_HOST` / `SERVIDOR_PORTA` | `0.0.0.0` / `8000` |
| `CARGA_LOTE` / `CARGA_THREADS` | `2000` / `4` (notas por requisição bulk e requisições simultâneas na carga em massa) |

## Como acessar cada funcionalidade

| Funcionalidade | Responsável | Como acessar | Precisa de |
| :--- | :--- | :--- | :--- |
| **Busca do auditor** | Integrante 8 | `http://localhost:8000/busca` | Servidor + Elasticsearch (integração já sincronizada) |
| **CRUD de notas** | Integrante 5 | `http://localhost:8000/crud` | Servidor + Elasticsearch (escrita só com a integração ativa) |
| **API REST** | Integrante 5 | `http://localhost:8000/crud/api/notas` (documentação interativa em `/docs`) | Servidor + Elasticsearch |
| **Integração contínua** | Integrante 7 | `http://localhost:8000/integracao` | Servidor |
| **Desktop (CRUD relacional)** | Integrante 3 | `python -m src.aplicacao.desktop_mvc` | Tkinter + SQLite |
| **Sincronização por eventos** | Integrante 7 | iniciada pelo servidor (passo 3) | Elasticsearch + RabbitMQ |
| **Painel do RabbitMQ** | Integrante 7 | `http://localhost:15672` (usuário `admin`, senha `admin123`) | RabbitMQ |
| **Kibana** (opcional) | Integrante 2 | `http://localhost:5601` | Perfil `kibana` |

Página inicial com links: `http://localhost:8000/`.

## Testes

```bash
python -m pytest
```

| Arquivo | Responsável | O que cobre | Precisa de |
| :--- | :--- | :--- | :--- |
| `tests/test_persistencia.py` | Integrante 6 | classes de domínio (`models.py`), regras e totais calculados do `orm.py`, validação e mapping do `odm.py` (sem `origem` nem `tipo_pessoa`), `montar_documentos` sem normalização | SQLite temporário |
| `tests/test_busca.py` | Integrante 6 | `rapidfuzz`, consultas, serviço e validação da API `/busca` (inclui busca numérica por id/GTIN) | nada (dublês) |
| `tests/test_integracao.py` | Integrante 7 | outbox, estados da integração, coordenador, consumidor, falhas/DLQ, reconciliação, `--forcar` e carga em massa | nada (Elasticsearch simulado e `TestRabbitBroker`) |
| `tests/test_api_rest.py` | Integrante 5 | API REST `/crud`: escrita no SQLite, bloqueio sem integração ativa, 422 para totais, parecidos, leitura simulada do Elastic | nada (SQLite temporário) |
| `tests/test_desktop_mvc.py` | Integrante 3 | desktop MVC: cadastros, nota com itens e totais calculados, último item, janelas | SQLite temporário; os testes de janela precisam do Tkinter (e de um display; sem ele são pulados) |
| `tests/test_inicializacao_banco.py` | Integrante 1 | restauração de `carga_inicial.sql.gz`, `garantir_banco` (cópia local automática, atômica, sem sobrescrever, dois processos ao mesmo tempo), caminho padrão | SQLite temporário |
| `tests/test_controle.py` | Integrante 1 | `controle.preparar_banco`, tabelas de controle e sinais, WAL, espera por bloqueio (30 s), servidor e desktop criando a cópia local | SQLite temporário |
| `tests/test_conferencia_base.py` | Integrante 1 | conferência de RN01, RN03 e RN08 (`conferir_base`), inclusive na base completa | SQLite temporário |

- Nenhum teste grava em `database/db_relacional` nem no índice real: o relacional usa um SQLite em `tmp_path` e o Elasticsearch é simulado. Só `test_schema_teste_espelha_o_banco_real` lê (em modo somente leitura) o `database/db_relacional` local, e é pulado enquanto ele não existir.
- Os testes que restauram a base completa (33.699 notas) levam alguns segundos cada.
- Crie a cópia local do banco para incluir a conferência do esquema no teste. Os testes de janela precisam de um display. Em Linux sem tela, use `xvfb-run python -m pytest`.
- Na conferência local do commit `21d88c7`, com a cópia do SQLite restaurada, a suíte automatizada passou com 459 testes.
- A validação de ponta a ponta com Elasticsearch e RabbitMQ ativos foi concluída em 10/12/2026. O registro está no [relatório de Mateus de Almeida Souza](docs/mateus-almeida.md#entrega-2).
- Para validar só o desktop em um SQLite temporário: `python -m pytest tests/test_desktop_mvc.py`.

## Problemas comuns

| Sintoma | Causa provável | Solução |
| :--- | :--- | :--- |
| `/busca` ou `/crud` respondem **503** "Elasticsearch indisponível" | Container parado ou porta 9200 ocupada | `docker ps`; `docker logs es_auditoria_nf` |
| `/busca` não retorna nenhum candidato | Índice vazio ou ainda sincronizando | Aguarde o estado `ativa` em `/integracao` ou use `--forcar` |
| `/crud` responde 503 "integração desativada/em falha/sincronizando" | Integração desligada ou componente fora do ar | Abra `/integracao` e confira os componentes; ative a integração |
| `--forcar recusado` | Integração desativada | Ative-a em `/integracao` e rode de novo |
| Elasticsearch cai ao iniciar no Linux | `vm.max_map_count` baixo | `sudo sysctl -w vm.max_map_count=262144` |
| Requisições ao Elasticsearch expiram e os índices não são criados | Disco acima de 85% de uso | Libere espaço em disco |
| Docker não inicia containers no Windows | Virtualização desativada no firmware | Ative a virtualização na BIOS/UEFI |
| `ModuleNotFoundError: No module named 'src'` (ou `'database'`) | Comando rodado fora da raiz | Rode da raiz, com `python -m ...` |
| `FileNotFoundError: Banco relacional não encontrado` | `DB_RELACIONAL_PATH` aponta para um arquivo que não existe (só o caminho padrão é criado sozinho) | Crie-o com `python -m database.scripts.inicializar_banco` ou corrija a variável |
| `O banco já existe em ...` ao rodar `inicializar_banco` | A cópia local já foi criada (ela nunca é sobrescrita) | Apague `database/db_relacional` para recomeçar da carga versionada, ou aponte `DB_RELACIONAL_PATH` para outro caminho |
| `database is locked` | Outro processo segura uma gravação por mais de 30 s | Feche o processo travado; leituras não são bloqueadas (modo WAL) |
| `No module named 'tkinter'` | Tkinter ausente | `sudo apt install python3-tk` (Linux) |

## Estrutura do repositório

```
database/
  carga_inicial.sql.gz       base de demonstração versionada (SQL compactado; somente leitura)
  db_relacional              cópia de trabalho criada na primeira execução (fora do Git)
  scripts/inicializar_banco.py  restaura a carga em database/db_relacional (`garantir_banco` roda a cada start)
  scripts/conferir_base.py   confere RN01, RN03 e RN08 (somente leitura)
  scripts/popular_banco.py   gerador histórico da primeira base
infra/
  docker-compose.yml         Elasticsearch, RabbitMQ e Kibana (opcional)
  iniciar.sh / iniciar.bat   scripts de inicialização
src/
  config.py                  configurações compartilhadas (caminho do banco, timeout do SQLite, Elasticsearch, RabbitMQ)
  persistencia/
    models.py                modelos SQLAlchemy
    orm.py                   CRUD relacional (SQLAlchemy)
    odm.py                   mapping + CRUD documental (elasticsearch-dsl)
  integracao/
    controle.py              preparo do banco (cópia local, WAL, tabelas de controle), estado da integração (ativa/falha/sincronizando/desativada) e sinais de vida
    integrador.py            preparo do índice e reconciliação SQLite -> Elasticsearch
    outbox.py                Transactional Outbox (tabela e triggers no SQLite)
    publicador.py            coordenador + outbox -> RabbitMQ
    consumidor.py            RabbitMQ -> Elasticsearch (atualizações incrementais)
    carga_massa.py           carga inicial e recarga forçada SQLite -> Elasticsearch
    eventos.py               contrato dos eventos (Pydantic)
    config_mensageria.py     exchange, fila, DLQ e retentativas
  aplicacao/
    servidor.py              FastAPI único: junta /crud e /busca
    api_rest.py + crud_web/  API REST e página /crud
    api_integracao.py + integracao_web/  página /integracao
    busca_auditoria.py + busca/  página /busca
    desktop_mvc.py + desktop/    desktop Tkinter (MVC)
tests/                       test_persistencia, test_busca, test_integracao, test_api_rest, test_desktop_mvc,
                             test_inicializacao_banco, test_controle, test_conferencia_base, schema_teste.sql
docs/                        relatório individual de cada integrante e conferência da base
guia_de_responsabilidades_da_equipe.md
AGENTS.md                    protocolo de conferência das entregas
```

## Estado da Entrega 2

**Entrega 2 concluída em 10/12/2026, sem tarefas em aberto.** Mateus de Almeida Souza validou CA01 a CA22 com o projeto rodando com Elasticsearch e RabbitMQ e registrou o fechamento no commit `21d88c7`.

- O servidor roda sem recarga automática e processa o `--forcar` uma vez. O comando recria o índice antes da carga em massa.
- O SQLite grava `NULL` quando o GTIN vem vazio ou só com espaços.
- A carga em massa grava lotes diretamente no Elasticsearch, conforme aprovado pela equipe e pelo avaliador. Uma contagem abaixo da esperada interrompe a carga. Uma contagem acima da esperada gera um aviso e permite concluí-la.
- As decisões de escopo, incluindo os ajustes dispensados pela equipe, estão registradas no [guia de responsabilidades](guia_de_responsabilidades_da_equipe.md#encerramento-da-entrega-2).

## Divisão por integrante e contribuições

### Resumo

| # | Responsável | Papel | Estado |
| :--- | :--- | :--- | :--- |
| 1 | Deivison Oliveira da Silva | Banco SQLite | **Pronto** |
| 2 | Mateus de Almeida Souza | Docker, servidor HTTP, painel de integração e documentação | **Pronto** |
| 3 | Thiago Nascente Borges | Desktop MVC (Tkinter) sobre o CRUD relacional | **Pronto** |
| 4 | Amanda Soares | Migração do CRUD para SQLAlchemy e `elasticsearch-dsl` | **Pronto** |
| 5 | Mateus Silva | API REST e página `/crud` | **Pronto** |
| 6 | Mateus de Almeida Souza | Testes de persistência e busca, validação de ponta a ponta | **Pronto** |
| 7 | Moisés Ferreira | Integração contínua (controle de estado, outbox, mensageria, reconciliação, `/integracao`) | **Pronto** |
| 8 | Mateus de Almeida Souza | Busca `/busca` | **Pronto** |
| — | Marcelo Akira Inuzuka | Inicialização do repositório | Registrado |

## Banco de dados SQLite

O Git guarda a base de demonstração em `database/carga_inicial.sql.gz` (SQL compactado). O sistema nunca a altera: na primeira execução ela é restaurada em `database/db_relacional`, a cópia de trabalho (ignorada pelo Git, junto com os arquivos `-wal`, `-shm` e a pasta temporária `.restaurando_*`). Depois de rodar o sistema, o `git status` não deve mostrar alteração em `carga_inicial.sql.gz`. Conteúdo conferido na versão atual:

| Tabela | Registros |
| :--- | ---: |
| `nota_fiscal` | 33.699 |
| `participante` | 33.699 |
| `produto` | 235 |
| `item_nota` | 101.308 |

- **Restauração:** acontece sozinha ao subir o servidor ou o desktop (`garantir_banco`) e também pode ser pedida com `python -m database.scripts.inicializar_banco`. É atômica (um banco temporário é validado com `integrity_check` e `foreign_key_check` antes de ser publicado), nunca sobrescreve uma cópia existente e é segura se dois processos subirem juntos. Vale só no caminho padrão; com `DB_RELACIONAL_PATH` em outro arquivo, nada é criado.
- **Regras conferidas:** `python -m database.scripts.conferir_base` verifica RN01 (vendedor, comprador e ao menos 1 item), RN03 (um produto por nota) e RN08 (totais calculados). A base versionada está de acordo com as três; veja [docs/conferencia-da-base.md](docs/conferencia-da-base.md).
- **Gerador antigo:** `database/scripts/popular_banco.py` fica como referência histórica. A restauração das 33.699 notas da entrega usa `database/carga_inicial.sql.gz`.

## Mapping do Elasticsearch (índice `notas_fiscais_auditoria`)

Definido em `src/persistencia/odm.py` (`NotaFiscalDoc`, `ParticipanteDoc`, `ItemNotaDoc`). Um documento por nota fiscal, com `"dynamic": "strict"`.

```
id_nota        keyword      (id da nota no SQLite; é o _id do documento)
data_emissao   date         yyyy-MM-dd
valor_total    double
vendedor       object  { id_participante: keyword,
                         nome: text[texto_sem_acento] + .keyword + .ngram,
                         documento: keyword + .digitos + .ngram }
comprador      object  (idem vendedor)
itens          nested  { id_produto: keyword,
                         nome_produto: text[texto_sem_acento] + .keyword + .ngram,
                         gtin: keyword + .digitos + .ngram,
                         unidade: keyword,
                         quantidade: double, valor_unitario: double, valor_total: double }
```

- **Analyzers:** `texto_sem_acento` (standard + lowercase + asciifolding), `ngram_sem_acento` (ngram 3–4) e `ngram_digitos` (só dígitos + ngram 3–4).
- **Normalizer** `digitos_norm` (só dígitos): por isso "CNPJ: 21.667.453/0001-46" e "21667453000146" casam entre si.
- `vendedor` e `comprador` são `Object` (não `Nested`); valores monetários são `Double`; o nome original fica em `nome.keyword`.

## Integração entre os bancos

```
SQLite ──triggers──> outbox_evento ──publicador──> RabbitMQ ──consumidor──> Elasticsearch
                                                      │
                                                      └─(falha/esgotou tentativas)─> DLQ
```

- **Origem única.** O desktop e o `/crud` gravam no SQLite e retornam os IDs gerados. A integração envia ao Elasticsearch os dados originais do SQLite, tanto nas atualizações incrementais quanto na carga em massa. Os analyzers do mapping são aplicados na indexação e na busca.
- **Sincronização contínua:** `INSERT`, `UPDATE` e `DELETE` em `nota_fiscal` e `item_nota`, e `UPDATE` em `participante` e `produto`, gravam um evento (`nota.criada`, `nota.atualizada`, `nota.excluida`) no outbox, na mesma transação. O publicador envia os eventos pendentes ao RabbitMQ e o consumidor grava no Elasticsearch, devolvendo o resultado ao outbox (`aplicado_em` ou `falhou_em`), que alimenta o aviso "sincronizando" do `/crud`.
- **Garantias do consumidor:** confirma a mensagem só depois de gravar; erros transitórios são repetidos com espera crescente (1 s, 2 s, 4 s…); erros permanentes e tentativas esgotadas vão para a DLQ `notas.elasticsearch.dlq`, listada em `/integracao` e reenviável; duplicatas e eventos fora de ordem são tratados por `event_id` e pela versão externa do Elasticsearch (id da linha do outbox).
- **Conferência ao (re)ativar:** o índice guarda o `banco_id` do banco que o originou; se for outro, é recriado. Depois a reconciliação compara SQLite × Elasticsearch (faltando, sobrando, divergentes) e enfileira eventos de correção: o SQLite sempre prevalece.
- **Carga em massa (só a carga inicial):** quando o índice foi criado ou recriado agora, no `--forcar` ou se uma carga anterior foi interrompida (marcador `carga_em_andamento`), `src/integracao/carga_massa.py` lê o SQLite em lotes e grava direto no Elasticsearch com bulk paralelo, sem passar pelo RabbitMQ. Numa única transação de leitura ele obtém `V0` (maior id já usado no outbox, mínimo 1) e as notas daquele instante; todos os documentos recebem `version = V0` (`version_type=external`). O desktop pode continuar gravando: os eventos novos têm id maior que `V0`, seguem pela fila e nunca são sobrescritos. No fim, o outbox até `V0` é marcado como aplicado, as notas rejeitadas pelo Elasticsearch voltam como eventos `nota.criada` e o índice recupera `refresh_interval` e réplicas (que ficam em `-1` e `0` durante a carga). Durante a carga o estado é `sincronizando`. Depois dela, só o consumidor escreve.
- **`--forcar`:** apaga o índice, descarta as filas e refaz a carga em massa a partir do banco relacional.
- **Sem integração:** o Elasticsearch fica somente leitura e o `/crud` não grava; o desktop segue gravando no SQLite e os eventos se acumulam no outbox.
- **Regras de negócio (no `orm.py`):** nota com vendedor, comprador e pelo menos 1 item (vendedor pode ser igual ao comprador); um produto aparece uma vez por nota; o último item não pode ser excluído; totais são sempre calculados (item = quantidade × valor unitário, 2 casas, arredondamento meio para cima; nota = soma dos itens) e a API os rejeita; participante e produto só são excluídos, no desktop, se não estiverem em uso. Excluir uma nota no `/crud` apaga a nota e seus itens no SQLite e o evento remove o documento.

## Busca de auditoria (integrante 8)

Página `http://localhost:8000/busca`: responde "quem, quanto e quando".

- **Colunas pesquisadas:** definidas em `src/aplicacao/busca/config_busca.py` (`COLUNAS_BUSCA`: nome do participante, documento, nome do produto e GTIN). Para adicionar ou retirar colunas, edite esse arquivo.
- **Etapa 1 (candidatos):** o Elasticsearch devolve os valores distintos mais próximos do termo (match fuzzy, frase, ngram, termo exato e wildcard) e o `rapidfuzz` ranqueia, mantendo os de score ≥ 60 (`busca/fuzzy.py`). Com termo só numérico, a busca também procura o id de participante/produto (exato) e o GTIN, exibidos como `id/gtin : nome`; o id da nota não é pesquisado. Documento e GTIN só são buscados se o termo for numérico. As datas são opcionais; datas iguais significam um único dia.
- **Etapa 2 (refinamento):** o auditor remove os candidatos que não interessam e avança. Os itens mantidos combinam com **OU**; documentos e GTIN são comparados só pelos dígitos, em qualquer máscara.
- **Etapa 3 (resultado):** a página mostra os documentos, o resumo (participantes, valor total e período) e o botão de download em JSON.
- **Endpoints:** `POST /busca/api/candidatos` e `POST /busca/api/documentos`. Retornam 422 para entrada inválida e 503 se o Elasticsearch estiver fora do ar.
