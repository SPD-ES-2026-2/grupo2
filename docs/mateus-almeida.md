# Relatório de Mateus de Almeida Souza

**Papéis no projeto** — Integrante 2, responsável pela infraestrutura Docker e pela carga inicial; integrante 6, responsável pelos testes unitários das camadas de persistência (`orm.py` e `odm.py`), das classes de domínio e do código inicial do projeto; e integrante 8, responsável pela interface de busca do auditor. O Git registra seu nome como `Mateus-de-Almeida`.

## Contribuições

**29/11/2026 · `8e46051`**

- Atualizou o Docker Compose com a verificação de saúde do Elasticsearch e o perfil opcional do Kibana. Adicionou scripts de inicialização para Windows e Bash, configuração compartilhada e o servidor HTTP que reúne `/busca` e `/crud`. Documentou o mapping do Elasticsearch. [Infraestrutura](../infra/) · [Configuração](../src/config.py) · [Servidor HTTP](../src/aplicacao/servidor.py) · [Mapping](../README.md#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
- Entregou a interface de busca do integrante 8, com busca por similaridade, filtro por data, seleção de resultados, resumo e exportação em JSON. [Busca de auditoria](../src/aplicacao/busca_auditoria.py) · [Módulo de busca](../src/aplicacao/busca/)
- Implementou as operações CRUD em SQL puro e com chamadas diretas ao Elasticsearch. Preparou a estrutura da interface desktop, a página-base de `/crud` e o esquema e roteiro de testes de persistência. Essas partes foram reaproveitadas por Thiago Nascente Borges, Mateus Silva e Amanda Soares, e o roteiro de testes serviu de base para a suíte do integrante 6, descrita abaixo. [Persistência](../src/persistencia/) · [Desktop](../src/aplicacao/desktop/) · [API REST](../src/aplicacao/api_rest.py) · [Testes](../tests/)

**05/12/2026 · `d10d94a` e `05d61ac`**

- Implementou a suíte de persistência em `tests/test_persistencia.py`, que antes tinha só o roteiro. Ela segue o roteiro do arquivo e testa o contrato das funções, não a implementação. [Testes de persistência](../tests/test_persistencia.py)
  - **Classes de domínio (`models.py`):** tabelas, colunas, chaves primárias (inclusive a composta de `item_nota`), obrigatoriedade (`NOT NULL`), chaves estrangeiras, tipos, relacionamentos e cascata. Dois testes comparam `tests/schema_teste.sql` com os modelos e com o esquema do `database/db_relacional` (este em modo somente leitura), para que o esquema de teste não divirja.
  - **Repositório relacional (`orm.py`):** ciclo completo de participante, produto, nota fiscal e item; `None` nos campos opcionais; `limit`, `offset`, ordenação e filtros (busca e datas, incluindo um único dia); atualização parcial; `True`/`False` em atualização e exclusão; `NOT NULL`, chaves estrangeiras, PK composta duplicada e exclusão de registros ainda referenciados levantando `ErroIntegridade`; nota e itens gravados na mesma transação (tudo ou nada); exclusão da nota apagando os itens; relação N:N; tipos de `quantidade` e `valor_unitario` (texto) e de `valor_total` (float); `read_nota_fiscal_completa`; acentos e entrada com aspas tratados como texto, e não como SQL.
  - **Repositório documental (`odm.py`) sem Elasticsearch:** `validar_nota`, `_preparar`, o mapping e os analyzers gerados (`corpo_indice`), a montagem das consultas (`_query_filtros`) e o CRUD contra um cliente simulado.
  - **Repositório documental (`odm.py`) com Elasticsearch:** mapping `strict`, data fora de `yyyy-MM-dd`, `nested`, precisão dos valores monetários, `_id` estável e sobrescrita, carga em lote sem duplicar, ordenação e paginação, filtros de texto (nome, documento com e sem máscara, produto), data e origem, busca sem acento e com erro de digitação, atualização parcial, substituição de `itens` e exclusão. Cada teste usa um índice temporário exclusivo, apagado ao final.
  - **Integrador:** `montar_documentos` e `normalizar_nota` sobre um SQLite de teste, e a carga `sincronizar_relacional_para_elastic` com Elasticsearch ativo (contagem igual à do relacional, sem duplicar, dados antigos removidos).
- Implementou os testes da busca de auditoria (integrante 8) em `tests/test_busca.py`: `rapidfuzz`, montagem das consultas, regras do serviço (candidatos e resumo) e validação da API `/busca`. [Testes da busca](../tests/test_busca.py)
- Modificou o [README](../README.md) e o [guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md) para se adequar ao estado atual do projeto. NOTA: O README está correto, mas ficou muito carregado de informações. Posteriormente isso deve ser modificado.

## Validação da Entrega 1

As verificações da primeira entrega usaram Elasticsearch, RabbitMQ e Tkinter ativos.

- **Infraestrutura, carga inicial e busca (integrantes 2 e 8):** o Docker Compose, a carga inicial no Elasticsearch (com contribuição de Moisés Ferreira no integrador), o servidor HTTP, o `/crud` e o `/busca` foram executados com o Elasticsearch ativo. [Relatório de Moisés Ferreira](moises-ferreira.md)
- **Testes unitários (integrante 6):** `python -m pytest` foi executado com o Elasticsearch ativo, e os testes `TestOdmComElasticsearch` e `TestIntegradorComElasticsearch`, que antes eram pulados, passaram.
- **Sincronização:** o fluxo por eventos foi verificado com o RabbitMQ ativo.
- **Desktop:** a interface Tkinter foi executada e funcionou.
- Para conferir que os testes detectam defeitos, três quebras foram introduzidas de propósito e depois desfeitas: desligar `PRAGMA foreign_keys` (8 falhas), fazer o `update` sobrescrever com `None` (6 falhas) e remover a validação de `itens` no `odm.py` (3 falhas).

[README](../README.md#divisão-por-integrante-e-contribuições) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)

## Entrega 2

**08/12/2026 · `1628d8b` · Infraestrutura, testes e busca**

- Atualizou os scripts de infraestrutura, o servidor, os testes de persistência e busca e a busca por ID e GTIN. Os papéis 2, 6 e 8 estão concluídos, incluindo o painel `/integracao`, a documentação de operação e a recuperação de documentos pelos pares selecionados.

**10/12/2026 · `21d88c7` · Validação final e fechamento**

- Validou CA01 a CA22 com o projeto rodando com Elasticsearch e RabbitMQ ativos (T6.3). A Entrega 2 foi encerrada, incluindo o servidor sem recarga automática e o `--forcar` processado uma vez.
- Corrigiu o GTIN em branco no ORM e atualizou sua cobertura na API, na persistência e no desktop. Na carga em massa, adicionou o aviso para contagem acima da esperada, que permite a conclusão da carga.
- Registrou o fechamento e as decisões acordadas no [README](../README.md#estado-da-entrega-2) e no [guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#encerramento-da-entrega-2).
