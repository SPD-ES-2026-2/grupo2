<!-- [E2 T2.3 · ATUALIZAR ESTE ARQUIVO NO FIM DA ENTREGA] Seções que ficam desatualizadas e o que fazer (REF-A tem o README parcialmente atualizado; confira o texto de lá):
       "3. Carga inicial" e "5. Sincronização contínua": deixam de ser passos manuais; o servidor cria a cópia local, a carga em massa e a integração. Remover `‑‑popular`, `‑‑instalar`, `‑‑sentido`, `‑‑normalizar`.
       "Integração entre os bancos": reescrever (SQLite é a única origem; sem normalização; estados; /integracao; `‑‑forcar`; carga em massa).
       "Estrutura do repositório": sai `normalizador.py`; entram `controle.py`, `api_integracao.py`, `integracao_web/`.
       Tabela "Divisão por integrante": atualizar estado e pendências junto com o guia, na MESMA alteração (regra do AGENTS.md). -->
# Auditoria de Notas Fiscais — Software para Persistência de Dados

Sistema híbrido de persistência (**SQLite + Elasticsearch**) para auditoria e busca por similaridade em notas fiscais com dados não padronizados. Os dois bancos são mantidos em sincronia por um middleware orientado a eventos (**Outbox → RabbitMQ → Elasticsearch**).

## Sumário

1. [Visão geral](#visão-geral)
2. [Pré-requisitos](#pré-requisitos)
3. [Como rodar](#como-rodar)
4. [Como acessar cada funcionalidade](#como-acessar-cada-funcionalidade)
5. [Testes](#testes)
6. [Problemas comuns](#problemas-comuns)
7. [Estrutura do repositório](#estrutura-do-repositório)
8. [Divisão por integrante e contribuições](#divisão-por-integrante-e-contribuições)
9. [Banco de dados SQLite](#banco-de-dados-sqlite)
10. [Mapping do Elasticsearch](#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
11. [Integração entre os bancos](#integração-entre-os-bancos)
12. [Busca de auditoria (integrante 8)](#busca-de-auditoria-integrante-8)

---

## Visão geral

| Componente | Tecnologia | Onde |
| :--- | :--- | :--- |
| Banco relacional | SQLite (`db_relacional`, arquivo sem extensão) | `database/` |
| Banco documental | Elasticsearch 8.13.4 (Docker) | `infra/docker-compose.yml` |
| Fila de mensagens | RabbitMQ 3 + FastStream (Docker) | `infra/docker-compose.yml` |
| CRUD relacional | SQLAlchemy | `src/persistencia/orm.py` |
| CRUD documental | `elasticsearch-dsl` | `src/persistencia/odm.py` |
| Desktop | Tkinter (MVC) | `src/aplicacao/desktop/` |
| Web | FastAPI: `/crud` e `/busca` | `src/aplicacao/servidor.py` |
| Integração | Outbox, publicador, consumidor, normalizador | `src/integracao/` |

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

Em uma cópia nova, crie e popule o SQLite antes de usar o desktop, a carga do Elasticsearch ou o outbox:

```bash
python -m database.scripts.inicializar_banco
```

Este passo manual é opcional: `python -m src.aplicacao.servidor` e `python -m src.aplicacao.desktop_mvc` criam `database/db_relacional` sozinhos na primeira execução (alguns segundos). O comando restaura os registros de demonstração em `database/db_relacional`. Se o arquivo já existe, use a base existente ou configure `DB_RELACIONAL_PATH` para recriá-la em outro caminho.

### 2. Subir a infraestrutura (Docker)

Escolha **uma** das opções.

**Opção A — só o Elasticsearch.** É o suficiente para `/busca`, `/crud` e a carga inicial.

```bash
docker compose -f infra/docker-compose.yml up -d elasticsearch
```

**Opção B — Elasticsearch + RabbitMQ.** Necessária para a sincronização por eventos (publicador e consumidor).

```bash
docker compose -f infra/docker-compose.yml up -d elasticsearch rabbitmq
```

Acrescente `kibana` à lista se quiser o Kibana em `http://localhost:5601`. Para ele, use `docker compose -f infra/docker-compose.yml --profile kibana up -d elasticsearch rabbitmq kibana`.

Espere o Elasticsearch ficar pronto (leva de 30 a 60 segundos):

```bash
curl http://localhost:9200
```

> **Alternativa com script.** `infra/iniciar.sh` (Linux/macOS) sobe o Elasticsearch e o RabbitMQ. O `infra/iniciar.bat` (Windows) sobe o Elasticsearch. A opção `--popular` carrega o Elasticsearch a partir do SQLite já inicializado. Use os comandos `docker compose` acima para selecionar os mesmos serviços em qualquer sistema.

<!-- [E2 T2.1 T2.3] Reescrever: não há passo manual. `python -m src.aplicacao.servidor` cria `database/db_relacional` (se faltar), sobe a integração e, com o índice novo, executa a CARGA EM MASSA. Informe o tempo medido (T6.3). -->
### 3. Carga inicial: SQLite → Elasticsearch

```bash
python -m src.integracao.integrador
```

Esse é o modo **`bootstrap`** (padrão): normaliza os dados e indexa as notas do SQLite no Elasticsearch, usando `id_nota` como `_id`.

- Se o índice **já tiver documentos**, o comando se recusa a rodar (`RuntimeError`), porque a carga apaga e recria o índice.
- Para refazer a carga mesmo assim, use `--forcar`. Antes de apagar o índice, ele importa para o SQLite as notas que existem só no Elasticsearch.

```bash
python -m src.integracao.integrador --forcar
```

### 4. Subir o servidor web

```bash
python -m src.aplicacao.servidor
```

O servidor escuta em `0.0.0.0:8000`, com recarga automática. Para acessar de outra máquina da rede, use `http://<ip-da-máquina>:8000`.

<!-- [E2 T2.3] Deixa de ser opcional: o servidor inicia publicador e consumidor. Os comandos `python -m src.integracao.publicador` e `consumidor` só servem para depuração isolada. -->
### 5. (Opcional) Sincronização contínua por eventos

Exige o RabbitMQ (opção B do passo 2). Abra **um terminal para cada processo**:

```bash
# uma única vez: cria a tabela outbox_evento e os triggers no SQLite
python -m src.integracao.outbox --instalar

# terminal 1: lê o outbox do SQLite e publica no RabbitMQ
python -m src.integracao.publicador

# terminal 2: consome do RabbitMQ, normaliza e grava no Elasticsearch
python -m src.integracao.consumidor
```

> `outbox --instalar` instala os gatilhos no banco local. Para testar a sincronização com outra base, configure `DB_RELACIONAL_PATH` com um caminho novo, inicialize a cópia e use esse mesmo caminho no desktop, no integrador e no publicador.

Utilitários do integrador:

```bash
python -m src.integracao.integrador --sentido elastic-para-relacional   # importa para o SQLite as notas criadas só no Elastic
python -m src.integracao.integrador --sentido reconciliar               # compara SQLite x Elastic e lista divergências
python -m src.integracao.integrador --sentido reconciliar --corrigir    # enfileira eventos no outbox para corrigir
python -m src.integracao.outbox --status                                # quantos eventos estão pendentes
```

### 6. (Opcional) Desktop MVC

Não precisa de Docker. Usa direto o SQLite local.

```bash
python -m src.aplicacao.desktop_mvc
```

### Variáveis de ambiente

Todas são opcionais e estão definidas em `src/config.py`.

| Variável | Padrão |
| :--- | :--- |
| `DB_RELACIONAL_PATH` | `database/db_relacional` |
| `SQLITE_TIMEOUT_S` | `30` (espera por bloqueio do SQLite, em segundos) |
| `ES_URL` | `http://localhost:9200` |
| `ES_INDEX` | `notas_fiscais_auditoria` |
| `RABBITMQ_HOST` / `RABBITMQ_PORT` | `localhost` / `5672` |
| `RABBITMQ_USER` / `RABBITMQ_PASS` | `admin` / `admin123` |
| `RABBITMQ_URL` | montada a partir das variáveis acima |
| `SERVIDOR_HOST` / `SERVIDOR_PORTA` | `0.0.0.0` / `8000` |

## Como acessar cada funcionalidade

| Funcionalidade | Responsável | Como acessar | Precisa de |
| :--- | :--- | :--- | :--- |
| **Busca do auditor** | Integrante 8 | `http://localhost:8000/busca` | Servidor + Elasticsearch **com a carga inicial feita** |
| **CRUD de notas (Elasticsearch)** | Integrante 5 | `http://localhost:8000/crud` | Servidor + Elasticsearch |
| **API REST** | Integrante 5 | `http://localhost:8000/crud/api/notas` (documentação interativa em `/docs`) | Servidor + Elasticsearch |
| **Desktop (CRUD relacional)** | Integrante 3 | `python -m src.aplicacao.desktop_mvc` | Tkinter + SQLite |
| **Sincronização por eventos** | Integrante 7 | publicador e consumidor (passo 5) | Elasticsearch + RabbitMQ |
| **Painel do RabbitMQ** | Integrante 7 | `http://localhost:15672` (usuário `admin`, senha `admin123`) | RabbitMQ |
| **Kibana** (opcional) | Integrante 2 | `http://localhost:5601` | Perfil `kibana` |

Página inicial com links: `http://localhost:8000/`.

## Testes

```bash
python -m pytest
```

| Arquivo | Responsável | O que cobre | Precisa de |
| :--- | :--- | :--- | :--- |
| `tests/test_persistencia.py` | Integrante 6 | classes de domínio (`models.py`), CRUD e integridade do `orm.py`, validação, mapping e CRUD do `odm.py`, `montar_documentos` e a carga relacional → Elastic | SQLite temporário; as classes `TestOdmComElasticsearch` e `TestIntegradorComElasticsearch` precisam do Elasticsearch |
| `tests/test_busca.py` | Integrante 6 | `rapidfuzz`, consultas, serviço e validação da API `/busca` | nada (dublês) |
| `tests/test_integracao.py` | Integrante 7 | normalização, outbox, publicador, consumidor, sincronização inversa, bootstrap e reconciliação | nada (Elasticsearch simulado e `TestRabbitBroker`) |
| `tests/test_api_rest.py` | Integrante 5 | API REST `/crud/api/notas` | Elasticsearch (pulado se estiver fora do ar) |
| `tests/test_desktop_mvc.py` | Integrante 3 | desktop MVC e CRUD relacional | SQLite temporário; os testes de janela precisam do Tkinter |

- Nenhum teste grava em `database/db_relacional` nem no índice real: o relacional usa um SQLite em `tmp_path` e o Elasticsearch, um índice temporário apagado ao final.
- Para rodar com o Elasticsearch ativo, suba o container (passo 2 de [Como rodar](#como-rodar)) e execute `python -m pytest tests/test_persistencia.py -v`. Sem ele, esses testes aparecem como **pulados**.
- Para validar só o desktop em um SQLite temporário: `python -m pytest tests/test_desktop_mvc.py`.
- Dois testes de `tests/test_persistencia.py` aparecem como `xfail`. Eles documentam uma lacuna do `orm.py` (`quantidade` e `valor_unitario` com `None` viravam o texto `"None"`). O T4.1 fechou a lacuna: `calcular_total_item` recusa `None` com `ErroRegra`. Quando os testes forem adaptados aos contratos novos (T6.1), eles passarão a falhar por `XPASS(strict)`, o sinal de que o `xfail` deve ser removido.

## Problemas comuns

| Sintoma | Causa provável | Solução |
| :--- | :--- | :--- |
| `/busca` ou `/crud` respondem **503** "Elasticsearch indisponível" | Container parado ou porta 9200 ocupada | `docker ps`; `docker logs es_auditoria_nf` |
| `/busca` não retorna nenhum candidato | Índice vazio | Rode a carga inicial (passo 3) |
| `RuntimeError: O índice ... já tem documentos` | O bootstrap não apaga índice populado | Use o índice como está, ou `--forcar` |
| Elasticsearch cai ao iniciar no Linux | `vm.max_map_count` baixo | `sudo sysctl -w vm.max_map_count=262144` |
| Requisições ao Elasticsearch expiram e os índices não são criados | Disco acima de 85% de uso | Libere espaço em disco |
| Docker não inicia containers no Windows | Virtualização desativada no firmware | Ative a virtualização na BIOS/UEFI |
| `ModuleNotFoundError: No module named 'src'` | Comando rodado fora da raiz | Rode da raiz, com `python -m ...` |
| `No module named 'tkinter'` | Tkinter ausente | `sudo apt install python3-tk` (Linux) |

## Estrutura do repositório

```
database/
  carga_inicial.sql.gz           dados e esquema da base de demonstração
  scripts/inicializar_banco.py  restaura o SQLite em database/db_relacional
  scripts/conferir_base.py      confere a base contra RN01, RN03 e RN08
  scripts/popular_banco.py      geração original a partir do JSON de entrada
infra/
  docker-compose.yml         Elasticsearch, RabbitMQ e Kibana (opcional)
  iniciar.sh / iniciar.bat   scripts de inicialização
src/
  config.py                  configurações compartilhadas
  persistencia/
    models.py                modelos SQLAlchemy
    orm.py                   CRUD relacional (SQLAlchemy)
    odm.py                   mapping + CRUD documental (elasticsearch-dsl)
  integracao/
    integrador.py            carga inicial, sincronização nos dois sentidos, reconciliação
    normalizador.py          limpeza de CPF/CNPJ, GTIN, texto, números e datas
    outbox.py                Transactional Outbox (tabela e triggers no SQLite)
    publicador.py            outbox -> RabbitMQ
    consumidor.py            RabbitMQ -> normalização -> Elasticsearch
    eventos.py               contrato dos eventos (Pydantic)
    config_mensageria.py     exchange, fila, DLQ e retentativas
  aplicacao/
    servidor.py              FastAPI único: junta /crud e /busca
    api_rest.py + crud_web/  API REST e página /crud
    busca_auditoria.py + busca/  página /busca
    desktop_mvc.py + desktop/    desktop Tkinter (MVC)
tests/                       test_persistencia, test_busca, test_integracao, test_api_rest, test_desktop_mvc, schema_teste.sql
docs/                        relatório individual de cada integrante
guia_de_responsabilidades_da_equipe.md
AGENTS.md                    protocolo de conferência das entregas
```

## Divisão por integrante e contribuições

Atualize esta seção, o [guia de responsabilidades](guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante) e o relatório em [`docs/`](docs/) sempre que o responsável ou o estado de uma entrega mudar. O [AGENTS.md](AGENTS.md) descreve o protocolo de conferência.

### Resumo

| # | Responsável | Papel | Estado |
| :--- | :--- | :--- | :--- |
| 1 | Deivison Oliveira da Silva | Banco SQLite e dados de demonstração | **Pronto** — carga reproduzível; entrega 2 (cópia local automática, WAL, tabelas de controle, conferência da base) implementada. Pendente: commit e `git status` do CA15. |
| 2 | Mateus Almeida | Docker, carga inicial, servidor HTTP e documentação do mapping | **Pronto** |
| 3 | Thiago Nascente Borges | Desktop MVC (Tkinter) sobre o CRUD relacional | **Pronto** |
| 4 | Amanda Soares | Migração do CRUD para SQLAlchemy e `elasticsearch-dsl` | **Pronto** — entrega 2 (T4.1 a T4.4: totais calculados, nota completa em uma transação, ordem e filtro por id, mapping sem `origem` e `tipo_pessoa`) implementada em `orm.py` e `odm.py`. Pendente: adaptar os chamadores e os testes aos contratos novos (integrantes 3, 5, 6 e 7). |
| 5 | Mateus Silva | API REST e página `/crud` | **Pronto** |
| 6 | Mateus Almeida | Testes unitários: classes de domínio, repositórios ORM/ODM, integrador e busca | **Pronto**|
| 7 | Moisés Ferreira | Normalização, sincronização bidirecional, outbox e mensageria | **Pronto** |
| 8 | Mateus Almeida | Busca `/busca` | **Pronto** |
| — | Marcelo Akira Inuzuka | Inicialização do repositório | Registrado |

### Detalhe por pessoa

#### Deivison Oliveira da Silva — Integrante 1 (banco relacional)
- `ab88024` (25/11): estrutura inicial do projeto, banco `db_relacional` populado, script de geração dos dados e guia de responsabilidades. O Git registra o commit como `sicdavyd`.
- `c4f1a4c` (25/11): registro do responsável pela criação e pela carga inicial do banco.
- **Validação:** a carga versionada deriva da base ampliada em `dedefb8`. A restauração preserva as quatro tabelas e suas chaves estrangeiras. [Inicialização do SQLite](#banco-de-dados-sqlite)
- 07/12 (commit **A confirmar**), **entrega 2:** cópia local criada automaticamente, WAL, espera de 30 s por bloqueio, tabelas de controle e conferência da base (RN01, RN03, RN08). [Resultado da conferência](docs/conferencia-da-base.md)
- **Relatório:** [docs/deivison-oliveira-da-silva.md](docs/deivison-oliveira-da-silva.md)

#### Mateus Almeida — Integrantes 2, 6 e 8 (infraestrutura, testes unitários e busca)
- `8e46051` (29/11), **infraestrutura (integrante 2):** Docker Compose com verificação de saúde do Elasticsearch e perfil opcional do Kibana, scripts de inicialização para Windows e Bash, `src/config.py`, servidor HTTP que reúne `/busca` e `/crud` e documentação do mapping.
- `8e46051` (29/11), **busca (integrante 8):** página `/busca` com busca por similaridade, filtro por data, seleção de resultados, resumo e exportação em JSON.
- `8e46051` (29/11), **base para os demais:** CRUD em SQL puro e com chamadas diretas ao Elasticsearch, estrutura inicial do desktop, página-base de `/crud` e esquema e roteiro de testes de persistência. Essas partes foram reaproveitadas por Thiago, Mateus Silva e Amanda, e o roteiro de testes serviu de base para a suíte do integrante 6.
- 05/12 (alterações ainda sem commit), `tests/test_persistencia.py`: suíte de persistência com 180 testes (134 rodam sem Elasticsearch e 46 exigem Elasticsearch ativo), seguindo o roteiro do arquivo.
  - **Classes de domínio (`models.py`):** colunas, chaves (inclusive a PK composta de `item_nota`), `NOT NULL`, chaves estrangeiras, tipos, relacionamentos e cascata. O `tests/schema_teste.sql` é comparado com os modelos e com o esquema do banco real (somente leitura), para não divergir.
  - **Repositório relacional (`orm.py`):** CRUD das quatro entidades, filtros, paginação, `ErroIntegridade` (`NOT NULL`, FK, PK duplicada, exclusão de registro referenciado), nota e itens na mesma transação (tudo ou nada), exclusão em cascata, relação N:N e tipos.
  - **Repositório documental (`odm.py`):** validação, mapping, consultas e CRUD com cliente simulado (sem Elasticsearch) e, com Elasticsearch ativo, mapping `strict`, `nested`, busca sem acento, filtros e carga em lote em índice temporário.
  - **Integrador:** `montar_documentos`, `normalizar_nota` e a carga relacional → Elastic.
- 05/12, `tests/test_busca.py`: testes da busca do integrante 8, também de sua autoria (`rapidfuzz`, consultas, serviço e validação da API `/busca`), sem Elasticsearch.
- **Validação (integrante 6):** `python -m pytest` passou com 244 testes aprovados, 53 pulados (sem Elasticsearch nem Tkinter) e 2 `xfail`. Três defeitos plantados de propósito no `orm.py` e no `odm.py` foram detectados pelos testes.
- **Pendências (integrante 6):** executar os 46 testes que exigem Elasticsearch ativo (eles são pulados se ele estiver fora do ar) e corrigir a lacuna do `orm.py` registrada nos testes `xfail`: `create_item_nota` converte `None` em `"None"` e não dispara o `NOT NULL` de `quantidade` e `valor_unitario`.
- **Validação (integrantes 2 e 8):** a base restaurada indexou 33.699 notas no Elasticsearch 8.13.4 e retornou a nota consultada em `/busca`.
- **Relatório:** [docs/mateus-almeida.md](docs/mateus-almeida.md)

#### Thiago Nascente Borges — Integrante 3 (desktop MVC)
- Branch `codex/integrante-3-desktop` (29/11): aplicativo Tkinter com quatro cadastros (participantes, produtos, notas e itens), no padrão MVC.
- Filtros, paginação, formulários de criação e edição, confirmação antes de excluir, navegação da nota para seus itens e uso da chave composta nos itens.
- Testes do desktop com SQLite temporário e pelos controles Tkinter, em `tests/test_desktop_mvc.py`.
- **Validação:** 16 testes aprovados no Windows com Tkinter; o desktop abriu as quatro abas com o banco do projeto sem alterá-lo.
- **Relatório:** [docs/thiago-nascente-borges.md](docs/thiago-nascente-borges.md)

#### Amanda Soares — Integrante 4 (ORM/ODM)
- `e91ea25` (02/12), **integrante 4:** migrou `orm.py` para o SQLAlchemy (`SessionLocal`, commit/rollback por operação, `PRAGMA foreign_keys`, `ErroIntegridade`) e `odm.py` para o ODM (`NotaFiscalDoc`, `Search`, `Q`), mantendo nomes, parâmetros e retornos das funções.
- **Pendência:** validar o `odm.py` com um Elasticsearch ativo.
- 07/12 **entrega 2 (T4.1 a T4.4):** `orm.py` calcula os totais do item e da nota (RN08) e recusa `valor_total` e `None` no lugar de gravar o texto `"None"`; cria, altera e exclui a nota completa em uma única transação, com ids existentes ou cadastros novos, regras RN01 a RN07 em `ErroRegra` (com o `campo`) e consulta de cadastros parecidos; as listagens ganharam ordem (`ordem`) e filtro por id. `odm.py` não tem mais `origem` nem `tipo_pessoa`, exige `id_nota` e o texto só com dígitos também procura o `id_nota`.
- **Validação (entrega 2):** verificações provisórias do ORM e do ODM passaram, inclusive sobre a base de 33.699 notas (o cálculo coincide com `conferir_base` nos 101.308 itens). `python -m pytest` ficou com falhas esperadas nos testes que ainda usam os contratos antigos. [Detalhes](docs/amanda-soares.md)
- **Relatório:** [docs/amanda-soares.md](docs/amanda-soares.md)

#### Mateus Silva — Integrante 5 (API REST e `/crud`)
- `b3ec654` (03/12): API REST em `/crud/api/notas` (listagem com filtros e paginação, consulta, cadastro, atualização e exclusão), validação com Pydantic (422/404/503), primeira versão da página `/crud` e testes com `TestClient`.
- `dcc6b36` (03/12): modernização da interface `/crud` no estilo de painel administrativo, com menu lateral, indicadores, formulários modais, notificações, responsividade e acessibilidade, sem mudanças no backend.
- `7b731a5` (04/12): integração da branch com a `main` na branch `fix/integrante-5-merge-main`; o único conflito foi na tabela do README.
- **Validação:** 30 testes aprovados antes da integração, contra Elasticsearch 8.13.4 real, e 61 verificações funcionais da interface no Chrome. A auditoria posterior ao merge foi somente estática.
- **Pendências:** reexecutar `tests/test_api_rest.py` com o `odm.py` migrado, confirmar que o merge chegou à `main` remota e alinhar com o integrante 7 a edição de notas de `origem="relacional"` pelo `/crud`.
- **Relatório:** [docs/mateus-silva.md](docs/mateus-silva.md)

#### Moisés Ferreira — Integrante 7 (integrador e mensageria)
- `54a0522` (29/11): carga inicial SQLite → Elasticsearch, com `id_nota` como `_id` estável. O Git registra o autor como `Moises Protazio` (`Mokekinho`).
- 03/12 (`8dcc376`, `e83077c`, `9ca33d8`, `f0f7caa`): RabbitMQ no Docker Compose, FastStream no `requirements.txt`, variáveis de conexão em `src/config.py` e RabbitMQ no `iniciar.sh`.
- 04/12: `0e37d0b` (configuração de mensageria, fila durável, DLQ e retentativas), `1a9beac` (normalizador de CPF/CNPJ, GTIN, texto, números e datas), `4fa1599` (normalização ligada ao integrador), `6e9c9ac` (outbox e publicador), `488118e` (consumidor com retentativas, DLQ e idempotência), `9892d0e` (sincronização Elasticsearch → SQLite), `ed4d2ce` (bootstrap seguro e reconciliação), `bc89a97` (contrato dos eventos) e `8d93122` (testes de integração).
- **Validação:** testes sem Docker, com Elasticsearch simulado e `TestRabbitBroker`; normalização aplicada às 33.699 notas sem erro.
- **Pendências:** validar com RabbitMQ e Elasticsearch reais, definir o reprocessamento da DLQ e tornar a proteção por `event_id` durável entre reinícios. Os triggers são instalados na base local.
- **Relatório:** [docs/moises-ferreira.md](docs/moises-ferreira.md)

#### Marcelo Akira Inuzuka — inicialização do repositório
- `cbb584d` (25/11): primeiro commit, com o README de identificação do Grupo 2 e o `.gitignore` inicial.
- **Relatório:** [docs/marcelo-akira-inuzuka.md](docs/marcelo-akira-inuzuka.md)

## Banco de dados SQLite

O Git guarda o esquema e os registros de demonstração em `database/carga_inicial.sql.gz`, exportados da base ampliada por Deivison em `dedefb8`. Registros, identificadores e sequências são restaurados pelo comando `python -m database.scripts.inicializar_banco`. O SQLite resultante é gerado localmente e ignorado pelo Git. O servidor liga o modo WAL (`controle.preparar_banco`), por isso aparecem `db_relacional-wal` e `db_relacional-shm`, também ignorados. Para conferir a base: `python -m database.scripts.conferir_base` ([resultado](docs/conferencia-da-base.md)).

| Tabela | Registros |
| :--- | ---: |
| `nota_fiscal` | 33.699 |
| `participante` | 33.699 |
| `produto` | 235 |
| `item_nota` | 101.308 |

Para reproduzir o processo original de geração de dados sintéticos, `database/scripts/popular_banco.py` ainda requer `resultado_distintos_limpo.json`, com a chave `valores_distintos`. Esse insumo está ausente do Git. O caminho de restauração a partir do SQL já contém os dados prontos e pode ser usado em qualquer cópia do projeto.

## Mapping do Elasticsearch (índice `notas_fiscais_auditoria`)

Definido em `src/persistencia/odm.py` (`NotaFiscalDoc`, `ParticipanteDoc`, `ItemNotaDoc`). Um documento por nota fiscal, com `"dynamic": "strict"`.

```
id_nota        keyword      (sempre o id gerado pelo SQLite)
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
- Os campos `origem` e `tipo_pessoa` foram removidos (RN20). Um índice criado antes disso mantém o mapping antigo até ser recriado (apague o índice uma vez e deixe a carga recriá-lo).

<!-- [E2 T2.3 RN17 RN19] Todo o texto desta seção descreve o desenho anterior (sentido inverso, `origem`, normalização, `bootstrap`). Reescreva a partir da especificação da entrega 2. -->
## Integração entre os bancos

```
SQLite ──triggers──> outbox_evento ──publicador──> RabbitMQ ──consumidor──> Elasticsearch
                                                      │
                                                      └─(falha/esgotou tentativas)─> DLQ
```

- **Carga inicial (`bootstrap`):** copia as notas do SQLite para o Elasticsearch **já normalizadas**, com `_id` = `id_nota`. Recusa-se a apagar um índice que já tem documentos, salvo com `--forcar`.
- **Sincronização contínua:** `INSERT`, `UPDATE` e `DELETE` em `nota_fiscal` e `item_nota`, e `UPDATE` em `participante` e `produto`, gravam um evento (`nota.criada`, `nota.atualizada`, `nota.excluida`) no outbox, na mesma transação. O publicador envia os eventos pendentes ao RabbitMQ, e o consumidor normaliza e grava no Elasticsearch.
- **Garantias do consumidor:** confirma a mensagem só depois de gravar; erros transitórios são repetidos com espera crescente (1 s, 2 s, 4 s…); erros permanentes e tentativas esgotadas vão para a DLQ `notas.elasticsearch.dlq`; duplicatas e eventos fora de ordem são tratados por `event_id` e pela versão externa do Elasticsearch.
- **Sentido inverso:** `--sentido elastic-para-relacional` importa para o SQLite as notas com `origem="elastico"`, em uma transação, sem duplicar em reexecuções.
- **Reconciliação:** `--sentido reconciliar` aponta notas faltando, sobrando ou divergentes; com `--corrigir`, enfileira eventos no outbox. É uma rede de segurança, não o mecanismo principal.
- **Fonte da verdade:** para notas com `origem="relacional"`, é o SQLite. Edições dessas notas feitas pelo `/crud` podem ser revertidas pelos eventos ou pela reconciliação.

## Busca de auditoria (integrante 8)

Página `http://localhost:8000/busca`: responde "quem, quanto e quando".

- **Colunas pesquisadas:** definidas em `src/aplicacao/busca/config_busca.py` (`COLUNAS_BUSCA`: nome do participante, documento, nome do produto e GTIN). Para adicionar ou retirar colunas, edite esse arquivo.
- **Etapa 1 (candidatos):** o Elasticsearch devolve os valores distintos mais próximos do termo (match fuzzy, frase, ngram, termo exato e wildcard) e o `rapidfuzz` ranqueia, mantendo os de score ≥ 60 (`busca/fuzzy.py`). Documento e GTIN só são buscados se o termo for numérico. As datas são opcionais; datas iguais significam um único dia.
- **Etapa 2 (refinamento):** o auditor remove os candidatos que não interessam e avança. Os itens mantidos combinam com **OU**; documentos e GTIN são comparados só pelos dígitos, em qualquer máscara.
- **Etapa 3 (resultado):** a página mostra os documentos, o resumo (participantes, valor total e período) e o botão de download em JSON.
- **Endpoints:** `POST /busca/api/candidatos` e `POST /busca/api/documentos`. Retornam 422 para entrada inválida e 503 se o Elasticsearch estiver fora do ar.
