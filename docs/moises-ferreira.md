# Relatório de Moisés Ferreira

**Papel no projeto** — Integrante 7, responsável pelo integrador e saneamento dos dados. O Git registra seu nome como `Moises Protazio` (`Mokekinho`).

## Contribuições

### Carga inicial

- **29/11/2026 · `54a0522`** — Implementou a carga inicial do SQLite para o Elasticsearch. O integrador monta um documento por nota fiscal, recria o índice e grava os documentos em lote com `id_nota` como `_id` estável. Também preparou o ponto de entrada para a normalização e documentou o fluxo do Elasticsearch para o SQLite. [Integrador](../src/integracao/integrador.py)

### Infraestrutura de mensageria (03/12/2026)

Preparou o ambiente para a integração orientada a eventos (RabbitMQ + FastStream).

- **`8dcc376`** — Adicionou o container do RabbitMQ (com painel de gerenciamento) ao Docker Compose. [Docker Compose](../infra/docker-compose.yml)
- **`e83077c`** — Adicionou o FastStream ao `requirements.txt`. [Requirements](../requirements.txt)
- **`9ca33d8`** — Adicionou as variáveis de conexão do RabbitMQ em `src/config.py`. [Config](../src/config.py)
- **`f0f7caa`** — Incluiu o RabbitMQ no script de iniciação. [iniciar.sh](../infra/iniciar.sh)

### Integração orientada a eventos (04/12/2026)

- **`634aae2`** — Fixou a versão mínima do FastStream nos requisitos.
- **`0e37d0b`** — Criou as configurações de mensageria: exchange, fila durável, Dead Letter Queue e parâmetros de retry. [Config de mensageria](../src/integracao/config_mensageria.py)
- **`1a9beac`** — Criou as funções de normalização das notas: CPF/CNPJ (máscaras, prefixos, zeros à esquerda, PF/PJ), GTIN, texto, números e datas. [Normalizador na revisão histórica](https://github.com/SPD-ES-2026-2/grupo2/blob/1a9beacfb08e0da0b7aae23f98449dfc898f793f/src/integracao/normalizador.py)
- **`4fa1599`** — Ligou a normalização ao integrador: `normalizar_nota` com `desativar_normalizacao=False` deixou de lançar `NotImplementedError`. [Integrador](../src/integracao/integrador.py)
- **`6e9c9ac`** — Criou a etapa de publicação de eventos: tabela e triggers de Transactional Outbox no SQLite e o publicador que envia os eventos pendentes ao RabbitMQ. [Outbox](../src/integracao/outbox.py) · [Publicador](../src/integracao/publicador.py)
- **`488118e`** — Adicionou o consumidor FastStream: valida o evento, normaliza, grava no Elasticsearch e confirma a mensagem só após o sucesso, com retentativas e envio à DLQ em caso de falha. Inclui a proteção contra duplicatas e eventos fora de ordem (`event_id` e versão externa do Elasticsearch). [Consumidor](../src/integracao/consumidor.py)
- **`9892d0e`** — Disponibilizou `sincronizar_elastic_para_relacional`: importa para o SQLite as notas com `origem="elastico"`, em uma única transação com rollback, resolvendo participantes e produtos por chave natural e sem duplicar em reexecuções. [Integrador](../src/integracao/integrador.py)
- **`ed4d2ce`** — Adicionou o bootstrap seguro (a carga inicial recusa apagar um índice que já tem documentos, salvo com `--forcar`) e a reconciliação entre SQLite e Elasticsearch, que enfileira eventos no outbox para corrigir divergências. [Integrador](../src/integracao/integrador.py)
- **`bc89a97`** — Criou o contrato dos eventos (`nota.criada`, `nota.atualizada`, `nota.excluida`) com `event_id`, `occurred_at`, `source`, `aggregate_id`, `version` e `payload`, validado com Pydantic. [Eventos](../src/integracao/eventos.py)
- **`8d93122`** — Criou os testes da integração: normalização, outbox, publicador, consumidor, sincronização inversa, bootstrap e reconciliação. [Testes](../tests/test_integracao.py)

## Validação e pontos levantados na Entrega 1

Os testes de `tests/test_integracao.py` rodam sem Docker, com um Elasticsearch simulado e o `TestRabbitBroker` do FastStream. Eles cobrem criação, atualização e exclusão chegando ao Elasticsearch, RabbitMQ e Elasticsearch indisponíveis, mensagem duplicada, evento antigo após um novo, dados sujos, importação do Elasticsearch para o SQLite e reexecução sem duplicar. Na versão validada, a suíte do projeto passou (32 aprovados e 3 ignorados). A normalização foi aplicada às 33.699 notas do `db_relacional` sem erro. O outbox foi exercitado com o `orm.py` real em uma cópia do banco, sem alterar o `orm.py` nem o Desktop MVC.

A Entrega 1 incluiu normalização, sincronização nos dois sentidos, prevenção de duplicatas e integração orientada a eventos. Os pontos abaixo descrevem a revisão daquela versão. O fechamento da Entrega 2 registra a arquitetura adotada.

- **Validação com serviços reais.** Na Entrega 1, a revisão registrou a topologia da DLQ e o versionamento externo como casos a validar com RabbitMQ e Elasticsearch ativos. Essa validação foi concluída na Entrega 2.
- **Reprocessamento da DLQ.** Mensagens que esgotam as tentativas (indisponibilidade do Elasticsearch por mais de cerca de 15 segundos com a configuração padrão) vão para a DLQ e não voltam sozinhas. A reconciliação com `--corrigir` as recoloca no fluxo.
- **Triggers no banco versionado.** Na Entrega 1, o instalador de outbox alterava o banco versionado. Na Entrega 2, as triggers são instaladas na cópia local criada a partir da carga compactada.
- **Proteção por `event_id`.** A memória dos eventos vistos não sobrevive a reinício do consumidor. A proteção durável é a versão externa do Elasticsearch, que pode deixar um documento reaparecer se um evento de criação antigo chegar depois da janela de retenção de exclusões do Elasticsearch (cerca de 60 segundos por padrão). A reconciliação cobre esse caso.
- **Script de inicialização.** O bootstrap e a opção `--popular` faziam parte do fluxo da Entrega 1. Na Entrega 2, o servidor coordena a carga.

[Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)

## Entrega 2 — Integração contínua (T7.1 a T7.11)

- 08/12/2026 · commit `ee3ea67` — Adições relacionadas à entrega 2, no escopo do Integrante 7.
- O SQLite gera os eventos do outbox. O publicador e o consumidor mantêm o Elasticsearch atualizado via RabbitMQ. As falhas podem ser consultadas e reenviadas. A carga em massa usa o snapshot SQLite e fecha os eventos cobertos por ele.
- O código mantém a restauração de `database/db_relacional` a partir de `database/carga_inicial.sql.gz`. A leitura de estado usa as tabelas já presentes na base da entrega 2.
- Os testes em `tests/test_integracao.py` usam um Elasticsearch simulado e o `TestRabbitBroker`. O servidor e as páginas foram integrados nas tarefas T2.1, T2.2 e T5.3. T6.3 registrou a validação com serviços ativos.
- Os comandos para rodar a integração estão no [README](../README.md#como-rodar).

**08/12/2026 · Ajustes de T7.1 e T7.11**

- O commit `54d0278` removeu o módulo legado de normalização. Na carga em massa, a conferência de leitura e contagem passou a ocorrer antes de marcar o outbox como aplicado. Quando a leitura ou a contagem fica incompleta, o marcador de carga permanece ativo e o próximo ciclo pode retomá-la. [Carga em massa](../src/integracao/carga_massa.py)
- A suíte cobre uma contagem menor que a esperada, a preservação dos eventos pendentes e a conclusão após a retomada. A validação com Elasticsearch e RabbitMQ reais foi concluída na T6.3. [Testes da integração](../tests/test_integracao.py)

**10/12/2026 · `21d88c7` · Fechamento de T7.1 a T7.11**

- Mateus de Almeida Souza adicionou o aviso para contagem acima da esperada. Uma contagem abaixo do mínimo interrompe a carga. Uma contagem acima permite concluí-la.
- A carga em massa cobre criação e recriação do índice, `--forcar` e retomada de carga interrompida. A equipe manteve a reconciliação para um índice existente e vazio com o `banco_id` atual quando não existe marcador de carga. [Fechamento da entrega](../guia_de_responsabilidades_da_equipe.md#encerramento-da-entrega-2)
