# Guia de Execução e Responsabilidades da Equipe

Este documento registra o escopo técnico, os arquivos, as dependências e o andamento de cada entrega no projeto **Auditoria de Notas Fiscais**.

> **Versionamento.** Trabalhe nos arquivos da sua função e coordene as alterações nos arquivos compartilhados conforme a ordem de execução. Crie uma branch própria a partir da `main` (por exemplo, `feat/integrante-3-desktop`) e abra um pull request ao finalizar.

Registre mudanças de responsável, estado ou pendências na seção do integrante abaixo e na [tabela do README](README.md#divisão-por-integrante-e-contribuições). Siga o protocolo do [AGENTS.md](AGENTS.md).

## Encerramento da Entrega 2

**Concluída em 10/12/2026.** Os oito papéis estão com estado **Pronto** e todos os tickets da entrega estão encerrados. Mateus de Almeida Souza registrou a validação de CA01 a CA22 com Elasticsearch e RabbitMQ ativos no commit `21d88c7`. [Relatório da validação](docs/mateus-almeida.md#entrega-2)

A equipe confirmou as atribuições e prioridades das tarefas de desktop, ORM, testes e carga em massa. O servidor roda sem recarga automática, a aba Itens mantém a ordenação padrão e o `--forcar` recria o índice. A equipe e o avaliador aprovaram a gravação direta em lotes durante a carga em massa, que usa os dados do SQLite sem chamar `odm.validar_nota` para cada documento. Um índice existente e vazio com o `banco_id` atual segue pela reconciliação caso não haja marcador de carga. A equipe aceitou esse comportamento e manteve o formato atual dos erros de validação de produto novo. Esses ajustes estão encerrados por decisão de escopo.

---

## 1. Visão Geral da Arquitetura e Ordem de Execução

O planejamento inicial organizou o desenvolvimento em **três ondas**.

* **Onda 1 (Base e Infraestrutura):** Integrante 1 (Banco SQLite) $\rightarrow$ Integrante 2 (Container Elasticsearch + Carga inicial).
* **Onda 2 (Desenvolvimento Paralelo):** Integrante 3 (SQL puro + Desktop MVC), Integrante 5 (Queries ES + API REST), Integrante 7 (Middleware Integrador) e Integrante 8 (Busca Auditoria + RapidFuzz).
* **Onda 3 (Refatoração ORM/ODM e Validação):** Integrante 4 (Migração de `orm.py` e `odm.py` para SQLAlchemy e `elasticsearch-dsl`) e Integrante 6 (Testes Unitários com `pytest`).

---

## 2. Detalhamento por Integrante

### Integrante 1 — Banco de Dados Relacional

* **Responsável** — Deivison Oliveira da Silva.
* **Estado** — **Pronto**. Deivison incluiu o banco e o gerador em `ab88024`, registrou a responsabilidade em `c4f1a4c` e ampliou a base em `dedefb8`. A exportação `database/carga_inicial.sql.gz` permite restaurar as 33.699 notas e suas relações com `python -m database.scripts.inicializar_banco`. O teste `tests/test_inicializacao_banco.py` verifica a restauração e a preservação dos dados locais.
* **Entrega 2 (T1.1 a T1.3)** — **Pronto**. A criação automática, o controle de concorrência e a conferência da base entraram em `d02d992` e `8607518`. O CA15 foi conferido em uma cópia limpa com `git status` e SHA-256 da carga versionada. [Relatório de Deivison Oliveira da Silva](docs/deivison-oliveira-da-silva.md)
* **Arquivos** — `database/carga_inicial.sql.gz`, `database/scripts/inicializar_banco.py`, `database/scripts/popular_banco.py` e o arquivo local `database/db_relacional`. Entrega 2: `src/config.py`, `.gitignore`, `src/integracao/controle.py`, `database/scripts/conferir_base.py`, `docs/conferencia-da-base.md` e, para a espera por bloqueio, `models.py`, `orm.py`, `outbox.py` e `integrador.py`.
* **Responsabilidades:**
  * Criar e popular o banco SQLite chamado exatamente **`db_relacional`** (sem extensão) antes do início das demais tarefas.
  * Garantir a estrutura física das 4 tabelas (`participante`, `produto`, `nota_fiscal`, `item_nota`) e a injeção controlada de inconsistências nas colunas suscetíveis a erro (`participante.nome`, `participante.documento`, `produto.nome_produto` e `produto.gtin`).
  * **T1.1 — Cópia local automática:** `garantir_banco()` cria `database/db_relacional` a partir de `carga_inicial.sql.gz` na primeira execução (servidor, desktop e `controle.preparar_banco`). A criação é atômica, nunca sobrescreve a cópia e só vale no caminho padrão; a base versionada nunca é alterada (CA15).
  * **T1.2 — Controle e concorrência:** tabelas `integracao_estado` e `processo_sinal`, colunas de falha no outbox, modo WAL ligado em todo start (`controle.preparar_banco`) e espera de 30 s por bloqueio em todas as conexões.
  * **T1.3 — Conferência:** `python -m database.scripts.conferir_base` confere RN01, RN03 e RN08. Resultado em [docs/conferencia-da-base.md](docs/conferencia-da-base.md).

---

### Integrante 2 — Infraestrutura Docker e Carga Inicial no Elasticsearch

* **Responsável** — Mateus de Almeida Souza.
* **Estado** — **Pronto**. Mateus Almeida (que também é o responsável pelos integrantes 6 e 8) entregou a infraestrutura, os scripts de inicialização, a configuração compartilhada, o servidor HTTP e a documentação do mapping em `8e46051`. Moisés Ferreira implementou a carga inicial no integrador em `54a0522`. Em 05/12/2026, `python -m src.integracao.integrador` indexou as 33.699 notas restauradas em um Elasticsearch 8.13.4 e a consulta em `/busca` encontrou a nota testada.
* **Entrega 2 (T2.1 a T2.3)** — **Pronto**. Os scripts sobem e aguardam Elasticsearch e RabbitMQ. O servidor inicia o publicador e o consumidor e roda sem recarga automática. O `--forcar` é processado uma vez e exige integração ativa. O painel `/integracao` permite acompanhar o estado e reenviar falhas. O README e o guia descrevem a operação atual. [Relatório de Mateus de Almeida Souza](docs/mateus-almeida.md#entrega-2)
* **Arquivos:** `infra/`, `src/config.py`, `src/aplicacao/servidor.py` e `src/integracao/integrador.py` (carga inicial SQLite → Elasticsearch)
* **Responsabilidades:**
  1. **Subir o Elasticsearch:** Configurar e executar o `infra/docker-compose.yml` para disponibilizar o Elasticsearch na rede local (`http://localhost:9200`).
  2. **Carga inicial.** Iniciar o servidor para restaurar a cópia local do SQLite e coordenar a carga em massa no Elasticsearch.
  3. **Documentar o Mapping:** Garantir que a estrutura de mapeamento (`NotaFiscalDoc`, `ParticipanteDoc` e `ItemNotaDoc` definidos em `src/persistencia/odm.py`) esteja explicitamente documentada no `README.md` para consulta dos demais integrantes.
* **Comandos de referência:**
  ```bash
  docker compose -f infra/docker-compose.yml up -d elasticsearch rabbitmq
  python -m src.aplicacao.servidor
  ```

---

### Integrante 3 — Interface Desktop MVC e CRUD Relacional

* **Responsável** — Thiago Nascente Borges.
* **Estado** — **Pronto**. Na entrega 2 (T3.1 a T3.5), a interface Tkinter usa o ORM da `main` para salvar nota e itens juntos e exibir os totais calculados. Os [testes do desktop](tests/test_desktop_mvc.py) cobrem o editor, as recusas de exclusão, a ordenação antes da paginação e os filtros exatos por ID. [Relatório de Thiago Nascente Borges](docs/thiago-nascente-borges.md)
* **Arquivos** — `src/persistencia/orm.py`, `src/aplicacao/desktop_mvc.py`, `src/aplicacao/desktop/` e `tests/test_desktop_mvc.py`.
* **Responsabilidades:**
  1. **Camada de persistência (`src/persistencia/orm.py`).** A Entrega 1 apresentou o CRUD em SQL puro. O Integrante 4 migrou a camada para SQLAlchemy.
  2. **Interface desktop (`src/aplicacao/desktop_mvc.py`).** A aplicação usa Tkinter e segue o padrão MVC. Os cadastros gravam no SQLite pelas funções do ORM.
  3. **Entrega 2** — Editar a nota e seus itens em uma tela, explicar recusas de exclusão e manter os totais calculados nas listagens. Na listagem de notas, alternar entre a ordem padrão, data mais recente e ID mais recente. Em participantes e produtos, alternar entre IDs crescentes e decrescentes. Nas quatro abas, combinar o filtro por ID com os demais filtros.
* **Execução** — `python -m src.aplicacao.desktop_mvc`.
* **Testes do desktop** — `python -m pytest tests/test_desktop_mvc.py`.

---

### Integrante 4 — Migração para ORM (SQLAlchemy) e ODM (`elasticsearch-dsl`)

* **Responsável** — Amanda Soares.
* **Estado** — **Pronto**. O SQLAlchemy implementa o CRUD relacional e o `elasticsearch-dsl` define o mapping e as consultas documentais. [Relatório de Amanda Soares](docs/amanda-soares.md)
* **Entrega 2 (T4.1 a T4.4)** — **Pronto**. O ORM calcula totais com `Decimal`, aplica as regras de exclusão, grava notas completas em uma transação e oferece consulta de cadastros semelhantes, ordenação e filtros por ID. O ODM exige `id_nota` e o mapping foi atualizado conforme a RN20. O cálculo dos totais dos itens foi conferido nos 101.308 itens da base.
* **Ajuste da T4.2** — Mateus de Almeida Souza corrigiu o GTIN em branco em `21d88c7`. Criar um produto com GTIN em branco ou limpar o campo na alteração grava `NULL` (RN07). Há cobertura nos testes da API, da persistência e do desktop.
* **Histórico** — A migração sucedeu as implementações iniciais dos integrantes 3 e 5.
* **Responsabilidades:**
  1. **Refatoração Relacional (`src/persistencia/orm.py`):** Substituir todos os comandos SQL puros (`sqlite3`) pelas operações equivalentes usando o **ORM SQLAlchemy** (`SessionLocal` e as classes `Participante`, `Produto`, `NotaFiscal`, `ItemNota` já mapeadas em `src/persistencia/models.py`).
  2. **Refatoração Documental (`src/persistencia/odm.py`):** Substituir todas as queries brutas do Elasticsearch pelas operações equivalentes usando o **ODM `elasticsearch-dsl`** (`NotaFiscalDoc`, `Search`, `.save()`, `.update()`, `.delete()`).
  3. **Contrato de Interface:** Manter exatamente os mesmos nomes de funções, parâmetros e tipos de retorno em `orm.py` e `odm.py` para não quebrar a interface Desktop (Integrante 3), a API REST (Integrante 5) nem os testes (Integrante 6). Contrato mantido: as datas continuam entrando e saindo como `AAAA-MM-DD`, `quantidade` e `valor_unitario` como `str`, e os erros de integridade como `ErroIntegridade`. Falhas de acesso ao SQLite continuam como `sqlite3.Error`, que o desktop já trata.

---

### Integrante 5 — Backend API REST JSON e Camada CRUD Documental

* **Responsável** — Mateus Silva.
* **Estado** — **Pronto**. Mateus Silva entregou T5.1 a T5.4 em `c7055eb`, integrado à `main` em `483e18c`. A API grava no SQLite, consulta a listagem no Elasticsearch e carrega do SQLite os dados de edição. O `/crud` oferece os modos por ID e do zero, acompanha a sincronização da nota e limita o acesso à consulta quando a integração está indisponível. Os testes da API foram atualizados e a correção do GTIN entrou em `21d88c7`. [Relatório de Mateus Silva](docs/mateus-silva.md)
* **Arquivos:** `src/persistencia/odm.py`, `src/aplicacao/api_rest.py`, `src/aplicacao/crud_web/` e `tests/test_api_rest.py`
* **Execução** — `python -m src.aplicacao.servidor` e acesse `http://localhost:8000/crud`. A documentação interativa da API fica em `http://localhost:8000/docs`.
* **Testes da API** — `python -m pytest tests/test_api_rest.py` usa SQLite temporário e Elasticsearch simulado. A validação com serviços ativos foi registrada em T6.3.
* **Responsabilidades:**
  1. **Camada de Persistência Documental (`src/persistencia/odm.py`):** Implementar as funções CRUD (`create_nota_doc`, `read_notas_doc`, `update_nota_doc`, `delete_nota_doc`) escrevendo inicialmente as queries de busca, inserção, atualização e remoção no Elasticsearch (que serão posteriormente convertidas para ODM pelo Integrante 4).
  2. **API REST JSON (`src/aplicacao/api_rest.py`).** Os endpoints da Entrega 2 usam o ORM para gravação e edição no SQLite e o ODM para leitura da listagem e dos detalhes no Elasticsearch.

---

### Integrante 6 — Testes Unitários das Camadas de Persistência

* **Responsável** — Mateus de Almeida Souza.
* **Estado** — **Pronto**. As tarefas T6.1, T6.2 e T6.4 cobrem persistência, totais, integridade, ordenação, filtros por ID e busca numérica. Em T6.3, Mateus de Almeida Souza validou CA01 a CA22 em 10/12/2026 com Elasticsearch e RabbitMQ ativos, conforme o registro do commit `21d88c7`. [Relatório de Mateus de Almeida Souza](docs/mateus-almeida.md#entrega-2)
* **Arquivos:** `tests/test_persistencia.py`, `tests/test_busca.py` e `tests/schema_teste.sql`
* **Responsabilidades:**
  1. Escrever uma suíte de testes unitários automatizados utilizando **`pytest`** para comprovar que `src/persistencia/orm.py` e `src/persistencia/odm.py` respeitam a modelagem e as restrições do banco.
  2. Como os contratos das funções (`create`, `read`, `update`, `delete`) já estão definidos em `orm.py` e `odm.py`, os testes podem ser escritos imediatamente e executados tanto sobre a versão SQL/Query pura quanto após a refatoração ORM/ODM do Integrante 4.
  3. **Cenários mínimos obrigatórios:**
     * Ciclo completo (`create` $\rightarrow$ `read` $\rightarrow$ `update` $\rightarrow$ `delete`) para entidades relacionais e documentos.
     * Validação de chaves estrangeiras (`id_vendedor`, `id_comprador` e chave composta `(id_nota, id_produto)` em `item_nota`).
     * Conformidade de tipos e obrigatoriedade de campos (`NOT NULL`).
* **Comando de execução:**
  ```bash
  pytest
  ```

---

### Integrante 7 — Middleware Integrador e Integração Contínua

* **Responsável** — Moisés Ferreira.
* **Estado** — **Pronto**. T7.1 a T7.11 estão encerradas. A implementação entrou em `ee3ea67`, com ajustes em `54d0278`, `de81673` e `21d88c7`. A validação com Elasticsearch e RabbitMQ ativos foi concluída em T6.3.
* **T7.1 e T7.2** — Documentos no formato do SQLite, módulo legado de normalização removido, outbox instalado automaticamente e versões crescentes baseadas no id do evento.
* **T7.3 a T7.7** — Estados persistidos, sinais de vida, reativação com reconciliação, recarga forçada, reenvio de falhas e acompanhamento por nota.
* **T7.8 a T7.11** — Testes de integração, leitura em lotes e carga paralela com a versão do snapshot. A conferência de leitura e contagem antecede o fechamento do outbox. Uma carga incompleta conserva o marcador para retomada.
* **Fechamento da T7.11** — Uma contagem menor que a esperada interrompe a carga. Uma contagem maior gera um aviso e permite concluir a carga. Um índice já existente com o `banco_id` atual passa pela reconciliação caso não haja marcador de carga ou pedido de recarga forçada.
* **Dependências da equipe** — A execução pelo servidor e a página `/integracao` são de T2.1 e T2.2. O aviso de sincronização na tela é de T5.3. A validação de ponta a ponta com serviços reais é de T6.3.
* **Relatório** — [docs/moises-ferreira.md](docs/moises-ferreira.md).

---

### Integrante 8 — Interface de Busca do Auditor (`RapidFuzz` + Filtros + Exportação)

* **Responsável** — Mateus de Almeida Souza.
* **Estado** — **Pronto**. O commit `8e46051` introduziu `/busca`, filtro temporal, refinamento, resumo e exportação JSON. T8.1 e T8.2 acrescentaram busca por ID e GTIN e recuperação dos documentos pelos pares selecionados em `1628d8b`. A busca com Elasticsearch ativo foi validada em T6.3.
* **Arquivos:** `src/aplicacao/busca_auditoria.py` e `src/aplicacao/busca/`
* **Objetivo:** Responder às perguntas-chave da auditoria: **"Quem"** (vendedor/comprador), **"Quanto"** (valor total) e **"Quando"** (data da transação).
* **Responsabilidades:**
  * **Etapa A — Busca por Similaridade e Filtro Temporal:**
    1. Fornecer um campo de entrada onde o auditor digita um termo de busca.
    2. Consultar os documentos no Elasticsearch via cláusula `match` e aplicar `from rapidfuzz import process` utilizando **`_weighted_scorer`** para ranquear e retornar apenas os termos mais semelhantes.
    3. **Colunas de busca configuráveis:** A busca deve ocorrer exclusivamente nas colunas de texto curto: `nome` (`participante`), `documento` (`participante`), `nome_produto` (`produto`) e `gtin` (`produto`). Mantenha a lista em `COLUNAS_BUSCA`, no arquivo `src/aplicacao/busca/config_busca.py`.
    4. **Filtro de data opcional:** Permitir informar um intervalo entre data inicial $x$ e data final $y$. Caso $x = y$, filtrar apenas os documentos daquela data exata.
  * **Etapa B — Refinamento, Resumo e Download:**
    1. Exibir na tela os termos/itens recuperados na Etapa A para que o auditor possa **desmarcar/remover** aqueles que não lhe interessam.
    2. Ao clicar em **Avançar**, buscar no Elasticsearch todos os documentos compatíveis com os itens mantidos (respeitando o filtro de data $x..y$, caso tenha sido preenchido).
    3. Exibir na interface uma **string de resumo** contendo:
       * Lista dos **participantes** presentes nos documentos retornados;
       * **Valor total gasto** (soma dos valores dos documentos recuperados);
       * **Intervalo (range) de datas** em que os documentos ocorreram.
    4. Disponibilizar um botão para **download** dos documentos filtrados (ex.: formato `.json` ou `.csv`).

---

## 3. Referência Rápida do Esquema Relacional (`db_relacional`)

| Tabela | Colunas | Observações de Qualidade |
| :--- | :--- | :--- |
| **`participante`** | `id_participante` (PK), `nome` (VARCHAR 255), `documento` (VARCHAR 30) | Alta incidência de erros em `nome`; baixa/média em `documento`. |
| **`produto`** | `id_produto` (PK), `nome_produto` (VARCHAR 100), `gtin` (VARCHAR 20), `unidade` (VARCHAR 20) | Alta incidência de erros em `nome_produto`; baixa em `gtin` (8, 12, 13 ou 14 dígitos); `unidade` sem erros. |
| **`nota_fiscal`** | `id_nota` (PK), `data_emissao` (DATE), `valor_total` (FLOAT), `id_vendedor` (FK), `id_comprador` (FK) | Todos os campos sem erros. `id_vendedor` e `id_comprador` referenciam `participante`. |
| **`item_nota`** | `id_nota` (PK/FK), `id_produto` (PK/FK), `quantidade` (VARCHAR 50), `valor_unitario` (VARCHAR 50), `valor_total` (FLOAT) | Todos os campos sem erros. Resolve a relação N:N entre `nota_fiscal` e `produto`. |

---

## 4. Atualizações da versão mesclada (leia antes de começar)

* **Comando atual** — `python -m src.aplicacao.servidor` abre as interfaces web e inicia publicador e consumidor.
* **Configuração:** `src/config.py` (banco, URL/índice do Elastic, porta). Os módulos leem `config.X` na hora da chamada.
* **Carga relacional → Elasticsearch** — A carga em massa roda para índice criado ou recriado, recarga forçada ou recuperação de uma carga incompleta.
* **`orm.py` e `odm.py`** — o desktop e o `/crud` adotam o contrato da Entrega 2, com totais calculados, nota completa em uma transação e erros de validação por campo. O ODM exige `id_nota` e usa o mapping da RN20.
* **Páginas web** — `src/aplicacao/servidor.py` serve `/crud`, `/busca` e `/integracao`.
* **Mapping:** documentado no `README.md` e no topo de `src/persistencia/odm.py`.
