# Auditoria de Notas Fiscais — Entrega da Etapa 1

**Grupo 2 · Software para Persistência de Dados · 05/12/2026**

A Etapa 1 é uma entrega parcial. O enunciado prevê apresentar cerca de 70% a 80% do projeto até **05/12/2026, às 23h59**, com código e documentação no repositório do grupo, o ZIP da branch `main` e relatórios individuais. A Etapa 2 tem prazo em **10/12/2026**. O marco técnico deste documento é o commit [`f29a90f`](https://github.com/SPD-ES-2026-2/grupo2/commit/f29a90f). [Enunciado no fórum da disciplina](https://turing.inf.ufg.br/mod/forum/view.php?id=76852)

## 1. Introdução

A auditoria de notas fiscais precisa responder quem participou de uma transação, quanto foi gasto e quando ela ocorreu. Variações de grafia, acentos e máscaras de CPF, CNPJ ou GTIN dificultam localizar registros por igualdade exata. Também é preciso preservar os vínculos entre notas, participantes e produtos durante os cadastros e as alterações.

O sistema usa o SQLite para persistir os cadastros relacionais e o Elasticsearch para consultar documentos de notas fiscais. O modelo relacional aplica as restrições de integridade. O índice reúne as informações da nota em um documento pesquisável, com os dados do vendedor, do comprador e dos itens. A interface de auditoria encontra candidatos por similaridade e permite refinar a seleção antes de consultar ou exportar as notas. [Base SQLite](../database/db_relacional) · [Busca de auditoria](../src/aplicacao/busca_auditoria.py)

## 2. Plano

**Objetivo geral.** Implementar um sistema híbrido de persistência que permita gerenciar notas fiscais e recuperar documentos úteis para auditoria.

| Objetivo específico | Evidência na Etapa 1 |
| --- | --- |
| Manter participantes, produtos, notas e itens no SQLite | Base populada, modelos SQLAlchemy e CRUD desktop em MVC. [Modelos](../src/persistencia/models.py) · [Desktop](../src/aplicacao/desktop_mvc.py) |
| Gerenciar documentos de notas no Elasticsearch | API REST e página `/crud`, com consulta, cadastro, edição, exclusão, filtros e paginação. [API](../src/aplicacao/api_rest.py) · [Interface](../src/aplicacao/crud_web/templates/crud.html) |
| Apoiar a auditoria por similaridade e por período | Página `/busca`, com seleção de candidatos, resumo de participantes, total, período e exportação JSON. [Regras da busca](../src/aplicacao/busca/servico.py) |
| Popular o índice e integrar os dois bancos | Carga inicial normalizada, atualização do índice por eventos do SQLite e importação comandada de notas criadas no Elasticsearch. [Integrador](../src/integracao/integrador.py) · [Consumidor](../src/integracao/consumidor.py) |
| Verificar o contrato das camadas de persistência | Testes de modelos, repositórios, integrador e aplicações, com bancos e índices de teste. [Testes](#6-testes-unitários-e-de-integração) |

### Tecnologias e ferramentas

| Componente | Arquitetura de referência do enunciado | Implementação do Grupo 2 |
| --- | --- | --- |
| Desktop MVC e ORM | JavaFX, ORMLite e SQLite | Python, Tkinter, SQLAlchemy e SQLite |
| API REST e ODM | Spring Boot e MongoDB | FastAPI, Pydantic, Elasticsearch 8.13.4 e `elasticsearch-dsl` |
| Integração por eventos | Redis Pub/Sub e Lettuce, a explorar na Etapa 2 | Transactional Outbox no SQLite, RabbitMQ e FastStream |
| Testes | JUnit | `pytest`, `TestClient` e `TestRabbitBroker` |
| Documentação e modelagem | JavaDoc, Markdown e exemplos em PlantUML | Docstrings Python, OpenAPI, Markdown e diagramas Mermaid |

O tutorial apresenta publicação assíncrona de operações CRUD, transformação entre os modelos ORM e ODM e reprocessamento de falhas. Nesta implementação, os gatilhos registram o evento no outbox na mesma transação da alteração relacional. O publicador envia a mensagem JSON ao RabbitMQ e o consumidor transforma e atualiza o índice. A adequação das substituições tecnológicas aos critérios da disciplina fica por confirmar. [Tutorial do integrador](https://github.com/marceloakira/tutorials/blob/main/integrador-redis/README.md) · [Dependências do projeto](../requirements.txt) · [Docker Compose](../infra/docker-compose.yml)

### Escopo para a Etapa 2

- Revisar as garantias de entrega e reprocessamento da mensageria. O consumidor faz retentativas e encaminha falhas definitivas à DLQ. O reprocessamento automático da DLQ segue em aberto.
- Definir a política de edição e exclusão pelo CRUD web para notas de origem relacional. Hoje o SQLite é a fonte da verdade dessas notas. A importação inversa roda sob comando e cobre notas criadas no Elasticsearch.
- Fechar as lacunas de validação registradas na suíte e revisar os cenários de recuperação após indisponibilidade ou reinício. [Relatório da integração](moises-ferreira.md) · [Integração entre os bancos](../README.md#integração-entre-os-bancos) · [Testes de persistência](../tests/test_persistencia.py)

## 3. Divisão de tarefas e cronograma

As atribuições vêm do guia da equipe. A tabela registra as tarefas e as evidências no Git. A consulta ao GitHub em 05/12 não encontrou issues para vincular a essas tarefas. [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante) · [Issues do Grupo 2](https://github.com/SPD-ES-2026-2/grupo2/issues)

| Integrante | Responsável | Tarefa e evidência |
| --- | --- | --- |
| 1 | Deivison Oliveira da Silva | Modelagem, criação e população do SQLite. [Estrutura inicial](https://github.com/SPD-ES-2026-2/grupo2/commit/ab88024) · [Ampliação da base](https://github.com/SPD-ES-2026-2/grupo2/commit/dedefb8) |
| 2 | Mateus de Almeida | Docker Compose, configuração compartilhada, servidor HTTP e documentação do mapping. Moisés contribuiu com o código da carga inicial. [Infraestrutura](https://github.com/SPD-ES-2026-2/grupo2/commit/8e46051) · [Carga inicial](https://github.com/SPD-ES-2026-2/grupo2/commit/54a0522) |
| 3 | Thiago Nascente Borges | Aplicação desktop MVC, cadastros relacionais e testes do desktop. [Entrega do desktop](https://github.com/SPD-ES-2026-2/grupo2/commit/e95b03f) |
| 4 | Amanda Soares Souza | Migração dos repositórios para SQLAlchemy e `elasticsearch-dsl`, com preservação dos contratos das funções. [Migração ORM e ODM](https://github.com/SPD-ES-2026-2/grupo2/commit/e91ea25) |
| 5 | Mateus Silva de Sousa | API REST de notas fiscais, página `/crud` e testes da API. [API e CRUD](https://github.com/SPD-ES-2026-2/grupo2/commit/b3ec654) · [Integração na main](https://github.com/SPD-ES-2026-2/grupo2/pull/2) |
| 6 | Mateus de Almeida e Amanda Soares Souza | Testes de modelos, persistência, integrador e busca. O guia e o Git registram Mateus como responsável pela suíte publicada. A equipe também informa a atuação de Amanda em todo esse escopo. [Suíte publicada](https://github.com/SPD-ES-2026-2/grupo2/commit/05d61ac) · [Atribuição inicial](https://github.com/SPD-ES-2026-2/grupo2/blob/14a1e35/README.md#divisão-por-integrante) |
| 7 | Moisés Ferreira | Normalização, outbox, publicação e consumo no RabbitMQ, importação inversa e reconciliação. [Relatório e commits](moises-ferreira.md) |
| 8 | Mateus de Almeida | Busca aproximada, filtro temporal, refinamento, resumo e exportação das notas. [Entrega da busca](https://github.com/SPD-ES-2026-2/grupo2/commit/8e46051) |

| Data | Marco |
| --- | --- |
| 25–29/11/2026 | Estrutura inicial, base SQLite, configuração do Elasticsearch, primeira carga, desktop e busca. |
| 03–04/12/2026 | Migração ORM/ODM, API e CRUD web, normalização e integração por eventos. |
| 05/12/2026 | Integração do CRUD na `main`, ampliação da suíte de persistência e busca, fechamento da entrega parcial e dos relatórios individuais da Etapa 1. |
| Até 10/12/2026 | Revisar as pendências delimitadas para a Etapa 2 e registrar os commits e validações efetivamente realizados no período. |

## 4. Modelagem inicial

### Diagrama de classes e cardinalidades

```mermaid
classDiagram
    direction LR
    class Participante {
        +int id_participante
        +str nome
        +str documento
    }
    class Produto {
        +int id_produto
        +str nome_produto
        +str gtin
        +str unidade
    }
    class NotaFiscal {
        +int id_nota
        +date data_emissao
        +float valor_total
        +int id_vendedor
        +int id_comprador
    }
    class ItemNota {
        +int id_nota
        +int id_produto
        +str quantidade
        +str valor_unitario
        +float valor_total
    }
    class NotaFiscalDoc {
        +keyword id_nota
        +keyword origem
        +date data_emissao
        +double valor_total
    }
    class ParticipanteDoc {
        +keyword id_participante
        +text nome
        +keyword documento
        +keyword tipo_pessoa
    }
    class ItemNotaDoc {
        +keyword id_produto
        +text nome_produto
        +keyword gtin
        +keyword unidade
        +double quantidade
        +double valor_unitario
        +double valor_total
    }
    Participante "1" <-- "0..*" NotaFiscal : vendedor
    Participante "1" <-- "0..*" NotaFiscal : comprador
    NotaFiscal "1" *-- "0..*" ItemNota : itens da nota
    Produto "1" <-- "0..*" ItemNota : produto do item
    NotaFiscal "0..1" .. "0..1" NotaFiscalDoc : correspondencia por id_nota
    NotaFiscalDoc "1" *-- "1" ParticipanteDoc : vendedor
    NotaFiscalDoc "1" *-- "1" ParticipanteDoc : comprador
    NotaFiscalDoc "1" *-- "0..*" ItemNotaDoc : itens nested
```

- **1:N.** Uma nota tem exatamente um vendedor e um comprador, ambos registrados em `participante`. Cada participante pode aparecer em muitas notas, em ambos os papéis.
- **N:M.** Uma nota pode conter vários produtos e um produto pode aparecer em várias notas. `item_nota` representa esse vínculo, com chave primária composta por `(id_nota, id_produto)`.
- **1:1 por papel no documento.** Cada documento de nota contém um objeto de vendedor e um de comprador. Entre bancos, uma nota relacional sincronizada corresponde a um único documento, identificado por `_id = id_nota`. Antes da carga ou da importação, pode haver uma nota em apenas um dos bancos.

O índice `notas_fiscais_auditoria` tem mapping `strict`, datas no formato `yyyy-MM-dd` e itens `nested`. Os campos textuais permitem buscas sem acento e os subcampos de códigos permitem pesquisar pelos dígitos de CPF, CNPJ ou GTIN. [Modelos relacionais](../src/persistencia/models.py) · [Mapping do ODM](../src/persistencia/odm.py) · [Esquema de referência](../tests/schema_teste.sql)

### Diagrama de componentes

```mermaid
flowchart TB
    subgraph APP [Aplicações]
        Desktop[Desktop MVC / Tkinter]
        Web[Servidor FastAPI]
        Crud[API REST e página /crud]
        Busca[Página /busca e RapidFuzz]
        Web --> Crud
        Web --> Busca
    end
    subgraph DADOS [Persistência]
        ORM[ORM / SQLAlchemy]
        SQLite[(SQLite)]
        ODM[ODM / elasticsearch-dsl]
        Elastic[(Elasticsearch)]
        ORM --> SQLite
        ODM --> Elastic
    end
    subgraph INTEGRACAO [Middleware integrador]
        Outbox[Outbox no SQLite]
        Pub[Publicador FastStream]
        Fila[RabbitMQ / fila de notas]
        Cons[Consumidor e normalizador]
        DLQ[Fila de mensagens rejeitadas]
        Integrador[CLI do integrador]
        Outbox --> Pub --> Fila --> Cons
        Fila -->|mensagem rejeitada| DLQ
    end
    Desktop --> ORM
    Crud --> ODM
    Busca -->|consultas com cliente Elasticsearch| Elastic
    SQLite -->|gatilhos na transação| Outbox
    Cons -->|escrita versionada| Elastic
    Integrador -->|carga inicial ou reconciliação| Elastic
    Integrador -->|importação comandada| SQLite
```

O desktop opera sobre o SQLite mesmo sem RabbitMQ. O CRUD web grava no Elasticsearch e a busca consulta o índice já preenchido. Para entradas de origem relacional, a fila mantém o índice atualizado depois que a transação local é confirmada. [Servidor](../src/aplicacao/servidor.py) · [Outbox](../src/integracao/outbox.py) · [Topologia do RabbitMQ](../src/integracao/config_mensageria.py)

### Diagrama de sequência — inclusão de nota no ORM

```mermaid
sequenceDiagram
    actor Operador
    participant MVC as Desktop MVC
    participant ORM as SQLAlchemy
    participant DB as SQLite e outbox
    participant Pub as Publicador
    participant MQ as RabbitMQ
    participant Cons as Consumidor
    participant ES as Elasticsearch

    Operador->>MVC: Cadastra nota fiscal
    MVC->>ORM: Solicita a gravação
    ORM->>DB: Insere a nota e seus itens na mesma transação
    Note over DB: Gatilhos registram as mudanças no outbox
    DB-->>ORM: Commit confirmado
    ORM-->>MVC: Retorna o ID da nota
    MVC-->>Operador: Confirma o cadastro local
    Pub->>DB: Lê pendências e monta o documento atual
    Pub->>MQ: Publica nota.criada em JSON
    par Confirmação ao publicador
        MQ-->>Pub: Confirma a publicação
        Pub->>DB: Marca o evento como publicado
    and Consumo da mensagem
        MQ->>Cons: Entrega a mensagem
        Cons->>Cons: Valida o evento e normaliza o documento
        Cons->>ES: Indexa com _id da nota e versão externa
        alt Gravação confirmada
            ES-->>Cons: Documento gravado
            Cons-->>MQ: Confirma a mensagem
        else Falha de gravação
            ES-->>Cons: Retorna erro
            Note over Cons: Retenta erros transitórios com espera crescente
            Cons-->>MQ: Rejeita se o erro persistir ou for permanente
            Note over MQ: Encaminha a mensagem rejeitada à DLQ
        end
    end
```

O evento contém `event_id`, `event_type`, `occurred_at`, `source`, `aggregate_id`, `version` e `payload`. Inclusão e atualização enviam o documento da nota. Exclusão identifica a nota por `aggregate_id`. Um rollback no SQLite também descarta o registro de outbox gerado na transação. [Contrato dos eventos](../src/integracao/eventos.py) · [Publicador](../src/integracao/publicador.py) · [Consumidor](../src/integracao/consumidor.py)

## 5. Documentação do código inicial

### Instalar e executar

Os comandos partem da raiz do repositório. O desktop precisa de Python 3.10+ e Tkinter. A execução web e a carga inicial também precisam do Elasticsearch. O RabbitMQ é necessário para a demonstração da sincronização contínua. [Pré-requisitos e variáveis](../README.md#pré-requisitos)

1. Crie o ambiente virtual e instale as dependências. No PowerShell, execute:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

   No Linux/macOS, a ativação é feita com `source .venv/bin/activate`.

2. Suba o Elasticsearch e confirme que ele responde em `http://localhost:9200`. No Windows, use `curl.exe` para verificar o serviço. Execute a carga inicial uma vez em um índice vazio. O bootstrap recusa um índice já populado para preservar as notas existentes.

   ```text
   docker compose -f infra/docker-compose.yml up -d elasticsearch
   curl http://localhost:9200
   python -m src.integracao.integrador
   ```

3. Abra o servidor e acesse `/crud`, `/busca` ou `/docs` na porta 8000. Para demonstrar o desktop, execute o segundo comando em outro terminal com o mesmo ambiente virtual ativado.

   ```text
   python -m src.aplicacao.servidor
   python -m src.aplicacao.desktop_mvc
   ```

4. Para demonstrar a sincronização, suba o RabbitMQ e use `DB_RELACIONAL_PATH` para apontar para **uma cópia do SQLite** e `ES_INDEX` para selecionar um índice de teste. Use os mesmos valores em todos os processos, carregue a cópia no índice e instale o outbox na cópia. Execute publicador e consumidor em terminais separados e altere uma nota pelo desktop para verificar a atualização no índice. [Comandos completos de sincronização](../README.md#5-opcional-sincronização-contínua-por-eventos)

### Onde consultar o código

| Camada | Referência |
| --- | --- |
| Modelo, transações, CRUD e tratamento de integridade | [Classes de domínio](../src/persistencia/models.py) · [Docstrings e funções do ORM](../src/persistencia/orm.py) |
| Mapping, CRUD documental e carga em lote | [Docstrings e funções do ODM](../src/persistencia/odm.py) |
| Contratos REST e validação de entrada | [Rotas e modelos Pydantic](../src/aplicacao/api_rest.py) · Swagger/OpenAPI em `http://localhost:8000/docs` |
| Carga, sincronização inversa e reconciliação | [Comandos e funções do integrador](../src/integracao/integrador.py) · `python -m src.integracao.integrador --help` |
| Geração de outra cópia da base SQLite | [Script de população](../database/scripts/popular_banco.py). O insumo `resultado_distintos_limpo.json` precisa ser recuperado para regenerar a base. A cópia populada está versionada. |

## 6. Testes unitários e de integração

Execute `python -m pytest -ra` na raiz. Para verificar persistência e busca, use `python -m pytest tests/test_persistencia.py tests/test_busca.py -ra`. A suíte pula os cenários do Elasticsearch quando o serviço está indisponível. Os testes de janela dependem do Tkinter e de uma sessão com interface gráfica.

| Suíte | Cenários verificados | Isolamento |
| --- | --- | --- |
| [Persistência](../tests/test_persistencia.py) | Modelos, esquema, CRUD de participantes, produtos, notas e itens, FKs, PK composta, `NOT NULL`, transações, validação documental, mapping e carga. | SQLite temporário, cliente Elasticsearch simulado e índices descartáveis para os casos reais. |
| [Busca](../tests/test_busca.py) | Pontuação por similaridade, consultas, filtro temporal, candidatos, resumo e validação da API. | Dublês para o acesso ao índice. |
| [Desktop](../tests/test_desktop_mvc.py) | Cadastros das quatro entidades, paginação, filtros, vínculos e comandos da interface. | SQLite temporário e Tkinter nos testes da janela. |
| [API REST](../tests/test_api_rest.py) | Ciclo do CRUD, filtros, paginação, preservação de vínculos e retornos de erro. | `TestClient` e índices temporários no Elasticsearch. |
| [Integração](../tests/test_integracao.py) | Normalização, outbox, publicação, consumo, duplicatas, sincronização inversa, bootstrap e reconciliação. | SQLite temporário, Elasticsearch simulado e `TestRabbitBroker`. |

Em 05/12/2026, `python -m pytest -ra` foi executado no Windows com Python 3.14.6, Tkinter e Elasticsearch 8.13.4 em um container temporário. Resultado de **297 testes aprovados e 2 falhas esperadas (`xfail`)**, sem casos pulados.

Dois testes estão marcados como `xfail` por uma limitação conhecida do ORM. Ao cadastrar um item, `None` em `quantidade` ou `valor_unitario` vira o texto `"None"`, o que impede a restrição `NOT NULL` de detectar a entrada inválida. [Casos e marcações da suíte](../tests/test_persistencia.py)

## Relatórios individuais e envio

O enunciado atribui **40% à nota do grupo** e prevê um relatório de produção por integrante para avaliar a parte individual. Cada pessoa deve descrever o que efetivamente produziu e referenciar seus commits no repositório do grupo. Links para arquivos, testes, PRs e evidências de validação ajudam a demonstrar autoria e escopo. O enunciado não fixa um modelo ou formato de arquivo para o relatório individual. [Enunciado no fórum da disciplina](https://turing.inf.ufg.br/mod/forum/view.php?id=76852)

Os relatórios preparados para Deivison, Mateus de Almeida, Thiago, Amanda, Mateus Silva de Sousa e Moisés seguem esse propósito. Antes do envio, cada integrante deve conferir suas atribuições e identificar como contribuição de equipe o que não tiver um commit individual correspondente. Para Amanda, o histórico do Git evidencia a migração ORM/ODM e identifica a autoria do commit que publicou a suíte. A participação dela nos testes pode ser descrita com a evidência específica de sua atuação e o registro da equipe. [Relatórios individuais no repositório](./)

Após a documentação entrar na `main`, o grupo pode baixar o **ZIP dessa branch** e entregar a produção do grupo no fórum, junto aos relatórios individuais. O enunciado orienta que a entrega ocorra nesse fórum. [Repositório do Grupo 2](https://github.com/SPD-ES-2026-2/grupo2) · [Fórum de entrega](https://turing.inf.ufg.br/mod/forum/view.php?id=76852)
