# Guia de Execução e Responsabilidades da Equipe

Este documento registra o escopo técnico, os arquivos, as dependências e o andamento de cada entrega no projeto **Auditoria de Notas Fiscais**.

> **Versionamento.** Trabalhe nos arquivos da sua função e coordene as alterações nos arquivos compartilhados conforme a ordem de execução. Crie uma branch própria a partir da `main` (por exemplo, `feat/integrante-3-desktop`) e abra um pull request ao finalizar.

Registre mudanças de responsável, estado ou pendências na seção do integrante abaixo e na [tabela do README](README.md#divisão-por-integrante). Siga o protocolo do [AGENTS.md](AGENTS.md).

---

## 1. Visão Geral da Arquitetura e Ordem de Execução

Para que ninguém fique bloqueado, o desenvolvimento ocorre em **3 ondas**:

* **Onda 1 (Base e Infraestrutura):** Integrante 1 (Banco SQLite) $\rightarrow$ Integrante 2 (Container Elasticsearch + Carga inicial).
* **Onda 2 (Desenvolvimento Paralelo):** Integrante 3 (SQL puro + Desktop MVC), Integrante 5 (Queries ES + API REST), Integrante 7 (Middleware Integrador) e Integrante 8 (Busca Auditoria + RapidFuzz).
* **Onda 3 (Refatoração ORM/ODM e Validação):** Integrante 4 (Migração de `orm.py` e `odm.py` para SQLAlchemy e `elasticsearch-dsl`) e Integrante 6 (Testes Unitários com `pytest`).

---

## 2. Detalhamento por Integrante

### Integrante 1 — Banco de Dados Relacional

* **Responsável** — Deivison Oliveira da Silva.
* **Estado** — **Pronto**. Deivison incluiu o banco e o gerador em `ab88024`, registrou a responsabilidade em `c4f1a4c` e ampliou a base em `dedefb8`. A exportação `database/carga_inicial.sql.gz` permite restaurar as 33.699 notas e suas relações com `python -m database.scripts.inicializar_banco`. O teste `tests/test_inicializacao_banco.py` verifica a restauração e a preservação dos dados locais.
* **Entrega 2 (T1.1 a T1.3)** — **Pronto**, sem commit ainda (autor **A confirmar**). Evidências: `tests/test_inicializacao_banco.py`, `tests/test_controle.py` e `tests/test_conferencia_base.py` (295 testes passando na suíte, 51 pulados por exigirem Elasticsearch real) e clones limpos abertos pelo servidor e pelo desktop. **Pendências:** conferir o CA15 com `git status` após o commit; o integrante 2 (T2.1) move a chamada de `controle.preparar_banco` do `__main__` do servidor para o `lifespan`; o integrante 7 (T7.3) acrescenta a lógica de estado (`ativar`, `desativar`, `componentes`, `situacao`), troca `outbox.instalar` por `controle.preparar_banco` no publicador e no consumidor e reserva o id 1 do outbox (T7.2); o integrante 4 (T4.1) reaproveita `conferir_base.calcular_total_item` ou testa a equivalência.
* **Arquivos** — `database/carga_inicial.sql.gz`, `database/scripts/inicializar_banco.py`, `database/scripts/popular_banco.py` e o arquivo local `database/db_relacional`. Entrega 2: `src/config.py`, `.gitignore`, `src/integracao/controle.py`, `database/scripts/conferir_base.py`, `docs/conferencia-da-base.md` e, para a espera por bloqueio, `models.py`, `orm.py`, `outbox.py` e `integrador.py`.
* **Responsabilidades:**
  * Criar e popular o banco SQLite chamado exatamente **`db_relacional`** (sem extensão) antes do início das demais tarefas.
  * Garantir a estrutura física das 4 tabelas (`participante`, `produto`, `nota_fiscal`, `item_nota`) e a injeção controlada de inconsistências nas colunas suscetíveis a erro (`participante.nome`, `participante.documento`, `produto.nome_produto` e `produto.gtin`).
  * **T1.1 — Cópia local automática:** `garantir_banco()` cria `database/db_relacional` a partir de `carga_inicial.sql.gz` na primeira execução (servidor, desktop e `controle.preparar_banco`). A criação é atômica, nunca sobrescreve a cópia e só vale no caminho padrão; a base versionada nunca é alterada (CA15).
  * **T1.2 — Controle e concorrência:** tabelas `integracao_estado` e `processo_sinal`, colunas de falha no outbox, modo WAL ligado em todo start (`controle.preparar_banco`) e espera de 30 s por bloqueio em todas as conexões.
  * **T1.3 — Conferência:** `python -m database.scripts.conferir_base` confere RN01, RN03 e RN08. Resultado em [docs/conferencia-da-base.md](docs/conferencia-da-base.md).

---

### Integrante 2 — Infraestrutura Docker e Carga Inicial no Elasticsearch

* **Responsável** — Mateus Almeida.
* **Estado** — **Pronto**. Mateus Almeida (que também é o responsável pelos integrantes 6 e 8) entregou a infraestrutura, os scripts de inicialização, a configuração compartilhada, o servidor HTTP e a documentação do mapping em `8e46051`. Moisés Ferreira implementou a carga inicial no integrador em `54a0522`. Em 05/12/2026, `python -m src.integracao.integrador` indexou as 33.699 notas restauradas em um Elasticsearch 8.13.4 e a consulta em `/busca` encontrou a nota testada.
* **Entrega 2 (T2.1 a T2.3, T6.3)** — **Pronto**. T2.1: o servidor roda **sem recarga automática** (`uvicorn.run(app, ...)` sem `reload`), então o `--forcar` (que só marca `forcar_carga` e é recusado com a integração desativada) executa uma única vez. T2.2: página `/integracao`. T2.3: README e este guia atualizados. T6.3: CA01 a CA22 validados com Elasticsearch e RabbitMQ reais.
* **Arquivos:** `infra/`, `src/config.py`, `src/aplicacao/servidor.py` e `src/integracao/integrador.py` (carga inicial SQLite → Elasticsearch)
* **Responsabilidades:**
  1. **Subir o Elasticsearch:** Configurar e executar o `infra/docker-compose.yml` para disponibilizar o Elasticsearch na rede local (`http://localhost:9200`).
  2. **Carga Inicial:** Gerar o SQLite com `python -m database.scripts.inicializar_banco` e executar `python -m src.integracao.integrador` para indexar as notas no Elasticsearch.
  3. **Documentar o Mapping:** Garantir que a estrutura de mapeamento (`NotaFiscalDoc`, `ParticipanteDoc` e `ItemNotaDoc` definidos em `src/persistencia/odm.py`) esteja explicitamente documentada no `README.md` para consulta dos demais integrantes.
* **Comandos de referência:**
  ```bash
  python -m database.scripts.inicializar_banco
  docker compose -f infra/docker-compose.yml up -d
  python -m src.integracao.integrador
  ```

---

### Integrante 3 — Interface Desktop MVC e Camada CRUD Relacional (SQL Puro)

* **Responsável** — Thiago Nascente Borges.
* **Estado** — **Pronto**. Na entrega 2 (T3.1 a T3.5), a interface Tkinter usa o ORM da `main` para salvar nota e itens juntos e exibir os totais calculados. Os [testes do desktop](tests/test_desktop_mvc.py) cobrem o editor, as recusas de exclusão, a ordenação antes da paginação e os filtros exatos por ID. [Relatório de Thiago Nascente Borges](docs/thiago-nascente-borges.md)
* **Arquivos** — `src/persistencia/orm.py`, `src/aplicacao/desktop_mvc.py`, `src/aplicacao/desktop/` e `tests/test_desktop_mvc.py`.
* **Responsabilidades:**
  1. **Camada de Persistência (`src/persistencia/orm.py`):** Implementar as funções `create`, `read`, `update` e `delete` para `Participante`, `Produto`, `NotaFiscal` e `ItemNota`.
     * **Restrição obrigatória:** Nesta etapa, **não utilize ORM (SQLAlchemy)**. Escreva cada consulta em **SQL puro** usando `sqlite3` (a conversão para ORM será feita posteriormente pelo Integrante 4).
  2. **Interface Desktop (`src/aplicacao/desktop_mvc.py`):** Construir uma aplicação desktop (Tkinter ou PyQt) seguindo rigorosamente o padrão arquitetural **MVC (Model-View-Controller)** que consuma exclusivamente as funções de `src/persistencia/orm.py` para realizar o CRUD no `db_relacional`.
  3. **Entrega 2** — Editar a nota e seus itens em uma tela, explicar recusas de exclusão e manter os totais calculados nas listagens. Na listagem de notas, alternar entre a ordem padrão, data mais recente e ID mais recente. Em participantes e produtos, alternar entre IDs crescentes e decrescentes. Nas quatro abas, combinar o filtro por ID com os demais filtros.
* **Execução** — `python -m src.aplicacao.desktop_mvc`.
* **Testes do desktop** — `python -m pytest tests/test_desktop_mvc.py`.

---

### Integrante 4 — Migração para ORM (SQLAlchemy) e ODM (`elasticsearch-dsl`)

* **Responsável** — Amanda Soares.
* **Estado** — **Pronto**. `src/persistencia/orm.py` executa todo o CRUD pelo ORM SQLAlchemy (`SessionLocal` e as classes de `models.py`) e `src/persistencia/odm.py` executa o CRUD documental pelo ODM (`NotaFiscalDoc.save/get/update/delete`, `Search` e `Q`). Os nomes, parâmetros e retornos das funções, o `orm.DB_PATH` e o `ErroIntegridade` foram preservados. Verificação: os dois módulos compilam e os consumidores (`modelo_base.py`, integrador e busca) usam apenas funções que continuam existentes. A suíte (`pytest`) e a execução do `odm.py` com um Elasticsearch ativo ficam por validar.
* **Entrega 2 (T4.1 a T4.4) — **Pronto**.** `orm.py`: totais do item e da nota calculados com `Decimal` (RN08), sem `valor_total` nos parâmetros e com `None` recusado (`ErroRegra`); `create_nota_fiscal` e `update_nota_fiscal` gravam a nota completa em **uma transação**, com ids existentes ou cadastros novos, e `ErroRegra` (subclasse de `ErroIntegridade`, com `campo`) para as regras RN01 a RN07; `parecidos_participante` e `parecidos_produto`; exclusão de participante, produto e último item com mensagem clara (RN03, RN04); `ordem` e filtros por id em `read_participantes`, `read_produtos`, `read_notas_fiscais` e `read_itens_nota` (RN27, RN28). `odm.py`: sem `origem` e `tipo_pessoa` (mapping, `_preparar`, filtros), `id_nota` obrigatório e o texto só com dígitos também procura o `id_nota`. Verificação: 48 verificações provisórias do ORM e do ODM passaram, e o cálculo de `calcular_total_item` coincidiu com `database/scripts/conferir_base.py` nos 101.308 itens da base. **Pendências:** `python -m pytest` está com 55 falhas e 19 erros nos testes que usam os contratos antigos (adaptação dos integrantes 3, 5, 6 e 7);
* **Ajuste da T4.2** — GTIN vazio ou só com espaços é gravado como `NULL` na criação e na alteração do produto (`gtin=""` limpa o GTIN), conforme a RN07.
* **Dependência:** Atua após os Integrantes 3 e 5 implementarem as operações CRUD iniciais com SQL e queries em *hardcode*.
* **Responsabilidades:**
  1. **Refatoração Relacional (`src/persistencia/orm.py`):** Substituir todos os comandos SQL puros (`sqlite3`) pelas operações equivalentes usando o **ORM SQLAlchemy** (`SessionLocal` e as classes `Participante`, `Produto`, `NotaFiscal`, `ItemNota` já mapeadas em `src/persistencia/models.py`).
  2. **Refatoração Documental (`src/persistencia/odm.py`):** Substituir todas as queries brutas do Elasticsearch pelas operações equivalentes usando o **ODM `elasticsearch-dsl`** (`NotaFiscalDoc`, `Search`, `.save()`, `.update()`, `.delete()`).
  3. **Contrato de Interface:** Manter exatamente os mesmos nomes de funções, parâmetros e tipos de retorno em `orm.py` e `odm.py` para não quebrar a interface Desktop (Integrante 3), a API REST (Integrante 5) nem os testes (Integrante 6). Contrato mantido: as datas continuam entrando e saindo como `AAAA-MM-DD`, `quantidade` e `valor_unitario` como `str`, e os erros de integridade como `ErroIntegridade`. Falhas de acesso ao SQLite continuam como `sqlite3.Error`, que o desktop já trata.

---

### Integrante 5 — Backend API REST JSON e Camada CRUD Documental

* **Responsável** — Mateus Silva.
* **Estado** — **Pronto**. O CRUD documental em `odm.py` e a página-base vieram de `8e46051` (Mateus Almeida). Na branch `feat/integrante-5-crud-web`, Mateus Silva implementou em `api_rest.py` os endpoints `GET`, `POST`, `PUT` e `DELETE` de `/crud/api/notas`, com validação Pydantic, e a página `/crud` em `crud_web/` com cadastro, listagem filtrada e paginada, consulta, edição e exclusão. `python -m pytest` passou com 30 testes, 14 deles em `tests/test_api_rest.py`, contra um Elasticsearch 8.13.4 ativo, em índices temporários apagados ao final. As 33.699 notas da carga inicial passaram na validação de edição. Fica pendente repetir a validação pelo Docker Compose, que não iniciou containers na máquina de teste por falha de virtualização. [Relatório de Mateus Silva](docs/mateus-silva.md)
* **Arquivos:** `src/persistencia/odm.py`, `src/aplicacao/api_rest.py`, `src/aplicacao/crud_web/` e `tests/test_api_rest.py`
* **Execução** — `python -m src.aplicacao.servidor` e acesse `http://localhost:8000/crud`. A documentação interativa da API fica em `http://localhost:8000/docs`.
* **Testes da API** — `python -m pytest tests/test_api_rest.py`, com o Elasticsearch ativo. Sem ele, os testes de integração são pulados.
* **Responsabilidades:**
  1. **Camada de Persistência Documental (`src/persistencia/odm.py`):** Implementar as funções CRUD (`create_nota_doc`, `read_notas_doc`, `update_nota_doc`, `delete_nota_doc`) escrevendo inicialmente as queries de busca, inserção, atualização e remoção no Elasticsearch (que serão posteriormente convertidas para ODM pelo Integrante 4).
  2. **API REST JSON (`src/aplicacao/api_rest.py`):** Criar uma API HTTP (ex.: FastAPI) acessível na rede local que exponha endpoints REST (`POST`, `GET`, `PUT`, `DELETE`) para manipulação das notas fiscais no Elasticsearch, utilizando **obrigatoriamente** as funções de `src/persistencia/odm.py`.

---

### Integrante 6 — Testes Unitários das Camadas de Persistência

* **Responsável** — Mateus Almeida.
* **Estado** — **Pronto**. Mateus Almeida (também responsável pelos integrantes 2 e 8) implementou em `tests/test_persistencia.py` os casos do roteiro: classes de domínio (`models.py`), CRUD, integridade (`NOT NULL`, chaves estrangeiras, PK composta) e transação tudo-ou-nada do `orm.py`, e validação, mapping, consultas e CRUD do `odm.py` (com cliente simulado e, quando há Elasticsearch ativo, em um índice temporário), além do integrador sobre um SQLite de teste. `tests/test_busca.py` cobre a busca do integrante 8, também de sua autoria. Verificação: `python -m pytest` passou com 244 testes aprovados, 53 pulados (sem Elasticsearch nem Tkinter) e 2 `xfail`. Pendências: executar os 46 testes que exigem Elasticsearch ativo e corrigir em `orm.py` a lacuna registrada nos `xfail` (`quantidade`/`valor_unitario` `None` viram o texto `"None"`). [Relatório de Mateus Almeida](docs/mateus-almeida.md)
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
* **Estado** — **Pronto** no escopo T7. A implementação da entrega 2 foi portada da versão finalizada para `5f06b13`. Evidências em `src/integracao/` e `tests/test_integracao.py`. Validação com Elasticsearch e RabbitMQ reais concluída (T6.3).
* **T7.1 e T7.2** — Documentos no formato do SQLite, módulo legado de normalização removido, outbox instalado automaticamente e versões crescentes baseadas no id do evento.
* **T7.3 a T7.7** — Estados persistidos, sinais de vida, reativação com reconciliação, recarga forçada, reenvio de falhas e acompanhamento por nota.
* **T7.8 a T7.11** — Testes de integração, leitura em lotes e carga paralela com a versão do snapshot. A conferência de leitura e contagem antecede o fechamento do outbox. Uma carga incompleta conserva o marcador para retomada.
* **Fechamento da T7.11** — Só contagem **menor** que a esperada faz a carga falhar; contagem **maior** é aceita, com aviso no log (o consumidor pode gravar eventos posteriores a `V0`). Índice existente porém vazio, havendo notas no SQLite, dispara a carga em massa como o índice inexistente (RN21).
* **Dependências da equipe** — A execução pelo servidor e a página `/integracao` são de T2.1 e T2.2. O aviso de sincronização na tela é de T5.3. A validação de ponta a ponta com serviços reais é de T6.3.
* **Relatório** — [docs/moises-ferreira.md](docs/moises-ferreira.md).

---

### Integrante 8 — Interface de Busca do Auditor (`RapidFuzz` + Filtros + Exportação)

* **Responsável** — Mateus Almeida.
* **Estado** — **Pronto**. Mateus Almeida (também responsável pelos integrantes 2 e 6) implementou a página `/busca`, o filtro temporal, o refinamento, o resumo e a exportação JSON em `8e46051`. A execução com um Elasticsearch ativo segue por verificar.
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

* **Comandos atuais** — A carga inicial é coordenada por `python -m src.integracao.publicador` com `python -m src.integracao.consumidor` em execução. O servidor abre as interfaces web.
* **Configuração:** `src/config.py` (banco, URL/índice do Elastic, porta). Os módulos leem `config.X` na hora da chamada.
* **Carga relacional → Elasticsearch** — A carga em massa roda para índice criado ou recriado, recarga forçada ou recuperação de uma carga incompleta.
* **`orm.py` e `odm.py`** — o CRUD usa SQLAlchemy e `elasticsearch-dsl`. Na entrega 2 o contrato do `orm.py` mudou (totais calculados, nota completa em uma transação, `ErroRegra`, `ordem` e filtros por id) e o `odm.py` perdeu `origem` e `tipo_pessoa` e passou a exigir `id_nota`; as interfaces dos integrantes 3 e 5 precisam acompanhar. O `odm.py` expõe `create_nota_doc`, `read_nota_doc`, `read_notas_doc`, `count_notas_doc`, `update_nota_doc`, `delete_nota_doc` e `create_notas_doc_em_lote`.
* **Páginas web:** `/crud` (integrante 5) e `/busca` (integrante 8) são URLs distintas servidas por `src/aplicacao/servidor.py`.
* **Mapping:** documentado no `README.md` e no topo de `src/persistencia/odm.py`.
