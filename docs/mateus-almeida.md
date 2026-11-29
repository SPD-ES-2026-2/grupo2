# Relatório de Mateus Almeida

**Papéis no projeto** — Integrante 2, responsável pela infraestrutura Docker e pela carga inicial, e integrante 8, responsável pela interface de busca do auditor. O Git registra seu nome como `Mateus-de-Almeida`.

## Contribuições

**29/11/2026 · `8e46051`**

- Atualizou o Docker Compose com a verificação de saúde do Elasticsearch e o perfil opcional do Kibana. Adicionou scripts de inicialização para Windows e Bash, configuração compartilhada e o servidor HTTP que reúne `/busca` e `/crud`. Documentou o mapping do Elasticsearch. [Infraestrutura](../infra/) · [Configuração](../src/config.py) · [Servidor HTTP](../src/aplicacao/servidor.py) · [Mapping](../README.md#mapping-do-elasticsearch-índice-notas_fiscais_auditoria)
- Entregou a interface de busca do integrante 8, com busca por similaridade, filtro por data, seleção de resultados, resumo e exportação em JSON. [Busca de auditoria](../src/aplicacao/busca_auditoria.py) · [Módulo de busca](../src/aplicacao/busca/)
- Implementou as operações CRUD em SQL puro e com chamadas diretas ao Elasticsearch. Preparou a estrutura da interface desktop, a página-base de `/crud` e o esquema e roteiro de testes de persistência. [Persistência](../src/persistencia/) · [Desktop](../src/aplicacao/desktop/) · [API REST](../src/aplicacao/api_rest.py) · [Testes](../tests/)

## Validação e pendências

A infraestrutura e a carga inicial estão **prontas**, com contribuição de Moisés Ferreira no integrador. A configuração do Docker Compose passou na validação e a carga preparou 15.000 documentos com um cliente Elasticsearch simulado. A indexação e a busca ainda precisam ser verificadas com um Elasticsearch ativo. [Relatório de Moisés Ferreira](moises-ferreira.md) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)
