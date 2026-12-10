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

## Validação e pendências

Os testes de `tests/test_integracao.py` rodam sem Docker, com um Elasticsearch simulado e o `TestRabbitBroker` do FastStream. Eles cobrem criação, atualização e exclusão chegando ao Elasticsearch, RabbitMQ e Elasticsearch indisponíveis, mensagem duplicada, evento antigo após um novo, dados sujos, importação do Elasticsearch para o SQLite e reexecução sem duplicar. Na versão validada, a suíte do projeto passou (32 aprovados e 3 ignorados). A normalização foi aplicada às 33.699 notas do `db_relacional` sem erro. O outbox foi exercitado com o `orm.py` real em uma cópia do banco, sem alterar o `orm.py` nem o Desktop MVC.

A entrega do integrante 7 está **pronta**: normalização, sincronização nos dois sentidos, prevenção de duplicatas e integração orientada a eventos estão implementadas. Ficam as pendências abaixo.

- **Validação com serviços reais.** Falta rodar o fluxo completo com RabbitMQ e Elasticsearch ativos. Os pontos de maior risco são a topologia da DLQ e o versionamento externo em documentos já carregados pelo bootstrap.
- **Reprocessamento da DLQ.** Mensagens que esgotam as tentativas (indisponibilidade do Elasticsearch por mais de cerca de 15 segundos com a configuração padrão) vão para a DLQ e não voltam sozinhas. A reconciliação com `--corrigir` as recoloca no fluxo.
- **Triggers no banco versionado.** O comando `python -m src.integracao.outbox --instalar` altera `database/db_relacional`, que está no Git. O grupo precisa decidir se o banco instalado será versionado.
- **Proteção por `event_id`.** A memória dos eventos vistos não sobrevive a reinício do consumidor. A proteção durável é a versão externa do Elasticsearch, que pode deixar um documento reaparecer se um evento de criação antigo chegar depois da janela de retenção de exclusões do Elasticsearch (cerca de 60 segundos por padrão). A reconciliação cobre esse caso.
- **Script de iniciação.** O comportamento padrão de `python -m src.integracao.integrador` passou a ser o bootstrap seguro, que se recusa a rodar sobre um índice populado. Isso afeta `infra/iniciar.sh --popular`, que o integrante 2 precisa conhecer.

[Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)

## Entrega 2 — Integração contínua (T7.1 a T7.11)

- 08/12/2026 · commit `ee3ea67` — Adições relacionadas à entrega 2, no escopo do Integrante 7.
- O SQLite gera os eventos do outbox. O publicador e o consumidor mantêm o Elasticsearch atualizado via RabbitMQ. As falhas podem ser consultadas e reenviadas. A carga em massa usa o snapshot SQLite e fecha os eventos cobertos por ele.
- O código mantém a restauração de `database/db_relacional` a partir de `database/carga_inicial.sql.gz`. A leitura de estado usa as tabelas já presentes na base da entrega 2.
- Os testes em `tests/test_integracao.py` usam um Elasticsearch simulado e o `TestRabbitBroker`. A validação com serviços reais e a ligação das páginas ao middleware dependem das tarefas T6.3, T2.1, T2.2 e T5.3.
- Os comandos para rodar a integração estão no [README](../README.md#como-rodar).

**08/12/2026 · Ajustes de T7.1 e T7.11**

- O commit `54d0278` removeu o módulo legado de normalização. Na carga em massa, a conferência de leitura e contagem passou a ocorrer antes de marcar o outbox como aplicado. Quando a leitura ou a contagem fica incompleta, o marcador de carga permanece ativo e o próximo ciclo pode retomá-la. [Carga em massa](../src/integracao/carga_massa.py)
- A suíte cobre uma contagem menor que a esperada, a preservação dos eventos pendentes e a conclusão após a retomada. A validação com Elasticsearch e RabbitMQ reais foi concluída na T6.3. [Testes da integração](../tests/test_integracao.py)

**10/12/2026 · Fechamento da T7.11**

- Contagem de documentos acima da esperada na carga em massa é aceita, com aviso no log; só a contagem menor falha. Índice existente porém vazio, havendo notas no SQLite, dispara a carga em massa (RN21).
