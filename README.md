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
8. [Divisão por integrante e contribuições](#divisão-por-integrante-e-contribuições)
9. [Banco de dados SQLite](#banco-de-dados-sqlite)
10. [Mapping do Elasticsearch](#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
11. [Integração entre os bancos](#integração-entre-os-bancos)
12. [Busca de auditoria (integrante 8)](#busca-de-auditoria-integrante-8)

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
- Na validação desta revisão: 352 testes. Sem `database/db_relacional` e com display, 351 passam e 1 é pulado (o do banco real); depois de o servidor ou o desktop criarem o banco, os 352 passam. Sem display, 2 testes de janela do Tkinter também são pulados (em Linux sem tela, use `xvfb-run python -m pytest`).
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
  scripts/popular_banco.py   gerador antigo, a partir de resultado_distintos_limpo.json (arquivo ausente)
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
    consumidor.py            RabbitMQ -> Elasticsearch (único que grava documentos)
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

## Divisão por integrante e contribuições

Atualize esta seção, o [guia de responsabilidades](guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante) e o relatório em [`docs/`](docs/) sempre que o responsável ou o estado de uma entrega mudar. O [AGENTS.md](AGENTS.md) descreve o protocolo de conferência.

### Resumo

| # | Responsável | Papel | Estado |
| :--- | :--- | :--- | :--- |
| 1 | Deivison Oliveira da Silva | Banco SQLite | **Pronto** |
| 2 | Mateus Almeida | Docker, carga inicial, servidor HTTP e documentação do mapping | **Pronto** |
| 3 | Thiago Nascente Borges | Desktop MVC (Tkinter) sobre o CRUD relacional | **Pronto** |
| 4 | Amanda Soares | Migração do CRUD para SQLAlchemy e `elasticsearch-dsl` | **Pronto** |
| 5 | Mateus Silva | API REST e página `/crud` | **Pronto** |
| 6 | Mateus Almeida | Testes unitários: classes de domínio, repositórios ORM/ODM, integrador e busca | **Pronto**|
| 7 | Moisés Ferreira | Integração contínua (controle de estado, outbox, mensageria, reconciliação, `/integracao`) | **Pronto** |
| 8 | Mateus Almeida | Busca `/busca` | **Pronto** |
| — | Marcelo Akira Inuzuka | Inicialização do repositório | Registrado |

### Detalhe por pessoa

#### Deivison Oliveira da Silva — Integrante 1 (banco relacional)
- `ab88024` (25/11): estrutura inicial do projeto, banco `db_relacional` populado, script de geração dos dados e guia de responsabilidades. O Git registra o commit como `sicdavyd`.
- `c4f1a4c` (25/11): registro do responsável pela criação e pela carga inicial do banco.
- **Validação:** integridade e chaves estrangeiras verificadas.
- `dedefb8`: ampliou a base para 33.699 notas, 33.699 participantes, 235 produtos e 101.308 itens e a exportou em `database/carga_inicial.sql.gz`.
- 07/12 (entrega 2, ainda sem commit; autor **A confirmar**): **T1.1** cópia local automática (`garantir_banco`, atômica e sem sobrescrever); **T1.2** tabelas de controle, modo WAL e espera de 30 s por bloqueio (`SQLITE_TIMEOUT_S`); **T1.3** conferência RN01/RN03/RN08 (`conferir_base`). Testes: `tests/test_inicializacao_banco.py`, `tests/test_controle.py` e `tests/test_conferencia_base.py`.
- **Relatório:** [docs/deivison-oliveira-da-silva.md](docs/deivison-oliveira-da-silva.md)

#### Mateus Almeida — Integrantes 2, 6 e 8 (infraestrutura, testes unitários e busca)
- `8e46051` (29/11), **infraestrutura (integrante 2):** Docker Compose com verificação de saúde do Elasticsearch e perfil opcional do Kibana, scripts de inicialização para Windows e Bash, `src/config.py`, servidor HTTP que reúne `/busca` e `/crud` e documentação do mapping.
- `8e46051` (29/11), **busca (integrante 8):** página `/busca` com busca por similaridade, filtro por data, seleção de resultados, resumo e exportação em JSON.
- `8e46051` (29/11), **base para os demais:** CRUD em SQL puro e com chamadas diretas ao Elasticsearch, estrutura inicial do desktop, página-base de `/crud` e esquema e roteiro de testes de persistência. Essas partes foram reaproveitadas por Thiago, Mateus Silva e Amanda, e o roteiro de testes serviu de base para a suíte do integrante 6.
- 05/12 (alterações ainda sem commit), `tests/test_persistencia.py`: suíte de persistência com 180 testes (134 rodam sem Elasticsearch e 46 exigem Elasticsearch ativo), seguindo o roteiro do arquivo.
  - **Classes de domínio (`models.py`):** colunas, chaves (inclusive a PK composta de `item_nota`), `NOT NULL`, chaves estrangeiras, tipos, relacionamentos e cascata. O `tests/schema_teste.sql` é comparado com os modelos e com o esquema do banco real (somente leitura), para não divergir.
  - **Repositório relacional (`orm.py`):** CRUD das quatro entidades, filtros, paginação, `ErroIntegridade` (`NOT NULL`, FK, PK duplicada, exclusão de registro referenciado), nota e itens na mesma transação (tudo ou nada), exclusão em cascata, relação N:N e tipos.
  - **Repositório documental (`odm.py`):** validação, mapping, consultas e CRUD com cliente simulado (sem Elasticsearch) e, com Elasticsearch ativo, mapping `strict`, `nested`, busca sem acento, filtros e carga em lote em índice temporário.
  - **Integrador:** `montar_documentos` e a carga relacional → Elastic (versão original; a suíte foi reescrita na revisão para o novo contrato, sem normalização).
- 05/12, `tests/test_busca.py`: testes da busca do integrante 8, também de sua autoria (`rapidfuzz`, consultas, serviço e validação da API `/busca`), sem Elasticsearch.
- **Validação (integrante 6):** `python -m pytest` passou com 244 testes aprovados, 53 pulados (sem Elasticsearch nem Tkinter) e 2 `xfail`. Três defeitos plantados de propósito no `orm.py` e no `odm.py` foram detectados pelos testes.
- **Pendências (integrante 6):** executar os 46 testes que exigem Elasticsearch ativo (eles são pulados se ele estiver fora do ar) e corrigir a lacuna do `orm.py` registrada nos testes `xfail`: `create_item_nota` converte `None` em `"None"` e não dispara o `NOT NULL` de `quantidade` e `valor_unitario`.
- **Revisão para a entrega seguinte:** `tests/test_persistencia.py` reescrito (115 testes sem Elasticsearch: regras, totais calculados, odm sem `origem`/`tipo_pessoa`, `montar_documentos`); os testes dependentes de Elasticsearch real e os `xfail` foram removidos. Suíte completa: 273 testes aprovados.
- **Validação (integrantes 2 e 8):** o Compose passou na validação e a carga preparou 15.000 documentos com cliente Elasticsearch simulado.
- **Relatório:** [docs/mateus-almeida.md](docs/mateus-almeida.md)

#### Thiago Nascente Borges — Integrante 3 (desktop MVC)
- Branch `codex/integrante-3-desktop` (29/11): aplicativo Tkinter com quatro cadastros (participantes, produtos, notas e itens), no padrão MVC.
- Filtros, paginação, formulários de criação e edição, confirmação antes de excluir, navegação da nota para seus itens e uso da chave composta nos itens.
- Testes do desktop com SQLite temporário e pelos controles Tkinter, em `tests/test_desktop_mvc.py`.
- **Validação:** 16 testes aprovados no Windows com Tkinter; o desktop abriu as quatro abas com o banco do projeto sem alterá-lo.
- **Revisão para a entrega seguinte:** editor de nota com itens (total calculado e não exibido), último item protegido, exclusão de participante/produto só se não usados; 17 testes aprovados.
- **Relatório:** [docs/thiago-nascente-borges.md](docs/thiago-nascente-borges.md)

#### Amanda Soares — Integrante 4 (ORM/ODM)
- `e91ea25` (02/12), **integrante 4:** migrou `orm.py` para o SQLAlchemy (`SessionLocal`, commit/rollback por operação, `PRAGMA foreign_keys`, `ErroIntegridade`) e `odm.py` para o ODM (`NotaFiscalDoc`, `Search`, `Q`), mantendo nomes, parâmetros e retornos das funções.
- **Pendência:** validar o `odm.py` com um Elasticsearch ativo.
- **Relatório:** [docs/amanda-soares.md](docs/amanda-soares.md)

#### Mateus Silva — Integrante 5 (API REST e `/crud`)
- `b3ec654` (03/12): API REST em `/crud/api/notas` (listagem com filtros e paginação, consulta, cadastro, atualização e exclusão), validação com Pydantic (422/404/503), primeira versão da página `/crud` e testes com `TestClient`.
- `dcc6b36` (03/12): modernização da interface `/crud` no estilo de painel administrativo, com menu lateral, indicadores, formulários modais, notificações, responsividade e acessibilidade, sem mudanças no backend.
- `7b731a5` (04/12): integração da branch com a `main` na branch `fix/integrante-5-merge-main`; o único conflito foi na tabela do README.
- **Validação:** 30 testes aprovados antes da integração, contra Elasticsearch 8.13.4 real, e 61 verificações funcionais da interface no Chrome. A auditoria posterior ao merge foi somente estática.
- **Revisão para a entrega seguinte:** o `/crud` passou a escrever no SQLite (ids gerados pelo banco, totais calculados, bloqueio sem integração ativa), com modos "existentes" e "tudo do zero", aviso de parecidos, formulário de alteração lido do SQLite e aviso "sincronizando". `tests/test_api_rest.py` reescrito (34 testes).
- **Pendências:** validar a página `/crud` no navegador com Elasticsearch e RabbitMQ reais.
- **Relatório:** [docs/mateus-silva.md](docs/mateus-silva.md)

#### Moisés Ferreira — Integrante 7 (integrador e mensageria)
- `54a0522` (29/11): carga inicial SQLite → Elasticsearch, com `id_nota` como `_id` estável. O Git registra o autor como `Moises Protazio` (`Mokekinho`).
- 03/12 (`8dcc376`, `e83077c`, `9ca33d8`, `f0f7caa`): RabbitMQ no Docker Compose, FastStream no `requirements.txt`, variáveis de conexão em `src/config.py` e RabbitMQ no `iniciar.sh`.
- 04/12: `0e37d0b` (configuração de mensageria, fila durável, DLQ e retentativas), `1a9beac` (normalizador de CPF/CNPJ, GTIN, texto, números e datas), `4fa1599` (normalização ligada ao integrador), `6e9c9ac` (outbox e publicador), `488118e` (consumidor com retentativas, DLQ e idempotência), `9892d0e` (sincronização Elasticsearch → SQLite), `ed4d2ce` (bootstrap seguro e reconciliação), `bc89a97` (contrato dos eventos) e `8d93122` (testes de integração).
- **Validação:** testes sem Docker, com Elasticsearch simulado e `TestRabbitBroker`; normalização aplicada às 33.699 notas sem erro.
- **Revisão para a entrega seguinte:** integração contínua como único método; SQLite como única origem de escrita; sem normalização, sem `origem`/`tipo_pessoa`, sem sentido Elastic → relacional; estados e sinais de vida; página `/integracao`; DLQ listada e reenviável; `--forcar` com o novo significado; `database/db_local` fora do Git (nome depois substituído por `database/db_relacional`, restaurado de `carga_inicial.sql.gz`). Validação: `tests/test_integracao.py` (34 testes simulados) e execução de ponta a ponta com um serviço compatível com o Elasticsearch e RabbitMQ locais.
- **Pendências:** repetir a validação com Elasticsearch 8.13.4 e RabbitMQ reais via Docker.
- **Relatório:** [docs/moises-ferreira.md](docs/moises-ferreira.md)

#### Marcelo Akira Inuzuka — inicialização do repositório
- `cbb584d` (25/11): primeiro commit, com o README de identificação do Grupo 2 e o `.gitignore` inicial.
- **Relatório:** [docs/marcelo-akira-inuzuka.md](docs/marcelo-akira-inuzuka.md)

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
- **Gerador antigo:** `database/scripts/popular_banco.py` gera uma base de 15.000 notas a partir de `resultado_distintos_limpo.json` (chave `valores_distintos`), arquivo que **ainda precisa ser recuperado**. Ele não reproduz a base atual (33.699 notas) e recria as quatro tabelas no diretório em que é executado; rode-o em uma pasta separada.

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

- **Origem única:** toda escrita acontece no SQLite (desktop ou `/crud`, de forma síncrona, devolvendo os ids). O Elasticsearch só recebe documentos pelo canal assíncrono, **como estão no SQLite** (sem normalização). Os analyzers do mapping continuam.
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
