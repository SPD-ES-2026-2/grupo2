# Relatório de Mateus Almeida

**Papéis no projeto** — Integrante 2, responsável pela infraestrutura Docker e pela carga inicial; integrante 6, responsável pelos testes unitários das camadas de persistência (`orm.py` e `odm.py`), das classes de domínio e do código inicial do projeto; e integrante 8, responsável pela interface de busca do auditor. O Git registra seu nome como `Mateus-de-Almeida`.

## Contribuições

**29/11/2026 · `8e46051`**

- Atualizou o Docker Compose com a verificação de saúde do Elasticsearch e o perfil opcional do Kibana. Adicionou scripts de inicialização para Windows e Bash, configuração compartilhada e o servidor HTTP que reúne `/busca` e `/crud`. Documentou o mapping do Elasticsearch. [Infraestrutura](../infra/) · [Configuração](../src/config.py) · [Servidor HTTP](../src/aplicacao/servidor.py) · [Mapping](../README.md#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
- Entregou a interface de busca do integrante 8, com busca por similaridade, filtro por data, seleção de resultados, resumo e exportação em JSON. [Busca de auditoria](../src/aplicacao/busca_auditoria.py) · [Módulo de busca](../src/aplicacao/busca/)
- Implementou as operações CRUD em SQL puro e com chamadas diretas ao Elasticsearch. Preparou a estrutura da interface desktop, a página-base de `/crud` e o esquema e roteiro de testes de persistência. Essas partes foram reaproveitadas por Thiago Nascente Borges, Mateus Silva e Amanda Soares, e o roteiro de testes serviu de base para a suíte do integrante 6, descrita abaixo. [Persistência](../src/persistencia/) · [Desktop](../src/aplicacao/desktop/) · [API REST](../src/aplicacao/api_rest.py) · [Testes](../tests/)

**05/12/2026 · alterações ainda sem commit**

- Implementou a suíte de persistência em `tests/test_persistencia.py`, que antes tinha só o roteiro. Ela segue o roteiro do arquivo e testa o contrato das funções, não a implementação. [Testes de persistência](../tests/test_persistencia.py)
  - **Classes de domínio (`models.py`):** tabelas, colunas, chaves primárias (inclusive a composta de `item_nota`), obrigatoriedade (`NOT NULL`), chaves estrangeiras, tipos, relacionamentos e cascata. Dois testes comparam `tests/schema_teste.sql` com os modelos e com o esquema do `database/db_relacional` (este em modo somente leitura), para que o esquema de teste não divirja.
  - **Repositório relacional (`orm.py`):** ciclo completo de participante, produto, nota fiscal e item; `None` nos campos opcionais; `limit`, `offset`, ordenação e filtros (busca e datas, incluindo um único dia); atualização parcial; `True`/`False` em atualização e exclusão; `NOT NULL`, chaves estrangeiras, PK composta duplicada e exclusão de registros ainda referenciados levantando `ErroIntegridade`; nota e itens gravados na mesma transação (tudo ou nada); exclusão da nota apagando os itens; relação N:N; tipos de `quantidade` e `valor_unitario` (texto) e de `valor_total` (float); `read_nota_fiscal_completa`; acentos e entrada com aspas tratados como texto, e não como SQL.
  - **Repositório documental (`odm.py`) sem Elasticsearch:** `validar_nota`, `_preparar`, o mapping e os analyzers gerados (`corpo_indice`), a montagem das consultas (`_query_filtros`) e o CRUD contra um cliente simulado.
  - **Repositório documental (`odm.py`) com Elasticsearch:** mapping `strict`, data fora de `yyyy-MM-dd`, `nested`, precisão dos valores monetários, `_id` estável e sobrescrita, carga em lote sem duplicar, ordenação e paginação, filtros de texto (nome, documento com e sem máscara, produto), data e origem, busca sem acento e com erro de digitação, atualização parcial, substituição de `itens` e exclusão. Cada teste usa um índice temporário exclusivo, apagado ao final.
  - **Integrador:** `montar_documentos` e `normalizar_nota` sobre um SQLite de teste, e a carga `sincronizar_relacional_para_elastic` com Elasticsearch ativo (contagem igual à do relacional, sem duplicar, dados antigos removidos).
- Implementou os testes da busca de auditoria (integrante 8) em `tests/test_busca.py`: `rapidfuzz`, montagem das consultas, regras do serviço (candidatos e resumo) e validação da API `/busca`, tudo sem Elasticsearch. [Testes da busca](../tests/test_busca.py)
- Nesta contribuição de 05/12, não alterou nenhum arquivo de código de produção.

## Validação e pendências

**Infraestrutura, carga inicial e busca (integrantes 2 e 8)**

- A infraestrutura e a carga inicial estão **prontas**, com contribuição de Moisés Ferreira no integrador. A configuração do Docker Compose passou na validação e a carga preparou 15.000 documentos com um cliente Elasticsearch simulado. A indexação e a busca ainda precisam ser verificadas com um Elasticsearch ativo. [Relatório de Moisés Ferreira](moises-ferreira.md)

**Testes unitários (integrante 6)**

- `python -m pytest` passou com 244 testes aprovados, 53 pulados e 2 `xfail` esperados, em um ambiente sem Docker, sem Elasticsearch e sem Tkinter. Os 53 pulados são os testes que dependem do Elasticsearch ou do Tkinter.
- Para conferir que os testes detectam defeitos, três quebras foram introduzidas de propósito e depois desfeitas: desligar `PRAGMA foreign_keys` (8 falhas), fazer o `update` sobrescrever com `None` (6 falhas) e remover a validação de `itens` no `odm.py` (3 falhas).
- **Falta executar os testes marcados com Elasticsearch ativo** (`TestOdmComElasticsearch` e `TestIntegradorComElasticsearch`, 46 testes), porque o ambiente da entrega não tinha Docker. Eles estão escritos para um Elasticsearch 8.13.4 e são pulados automaticamente quando ele está fora do ar.
- **Lacuna encontrada no `orm.py`:** `create_item_nota` e `create_nota_fiscal` convertem `quantidade` e `valor_unitario` com `str()`, então `None` vira o texto `"None"` e a restrição `NOT NULL` não dispara. Dois testes marcados com `xfail(strict=True)` documentam o problema. Quando o `orm.py` for corrigido, eles passam a falhar e o `xfail` deve ser removido.

[README](../README.md#divisão-por-integrante-e-contribuições) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)
