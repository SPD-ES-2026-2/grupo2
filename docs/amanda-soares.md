# Relatório de Amanda Soares

**Papel no projeto** — Integrante 4, responsável pela migração do CRUD para SQLAlchemy e `elasticsearch-dsl`.

## Contribuições

**02/12/2026 · `e91ea25`**

- Migrou `orm.py` para o ORM SQLAlchemy. As quatro entidades usam `SessionLocal` e as classes de `models.py` em uma sessão por operação, com commit no sucesso e rollback no erro. Violações de integridade viram `ErroIntegridade`, o `PRAGMA foreign_keys` é ativado em cada conexão e `orm.DB_PATH` continua valendo para bancos temporários. [ORM](../src/persistencia/orm.py)
- Migrou o CRUD de `odm.py` para o ODM. Gravação, leitura por id, atualização parcial e exclusão passam por `NotaFiscalDoc`, as listagens e contagens por `Search` com consultas montadas em `Q`, e a carga em lote por `to_dict(include_meta=True)`. [ODM](../src/persistencia/odm.py)
- Manteve os nomes, parâmetros e retornos das funções para não afetar o desktop, a API REST, o integrador e os testes.

## Validação e pendências

A entrega está **pronta**. Os dois módulos compilam e passaram no testes. Falta validar o `odm.py` com um Elasticsearch ativo. 

## Resumo da contribuição — 05/12/2026

Como integrante 4 do projeto **Auditoria de Notas Fiscais**, Amanda Soares migrou as operações de cadastro, consulta, atualização e exclusão de participantes, produtos, notas fiscais e itens de nota do SQL direto para o SQLAlchemy. A entrega foi registrada no Git em 3 de dezembro de 2026, no commit [e91ea25](https://github.com/SPD-ES-2026-2/grupo2/commit/e91ea2531ca7f35c601918b8d1b622f94610b82d). A camada relacional passou a usar sessões do SQLAlchemy para confirmar as operações bem-sucedidas e reverter as transações em caso de erro. Amanda também manteve as verificações de chaves estrangeiras do SQLite e o erro `ErroIntegridade` para violações das restrições do banco. [CRUD relacional](https://github.com/SPD-ES-2026-2/grupo2/blob/e91ea2531ca7f35c601918b8d1b622f94610b82d/src/persistencia/orm.py) · [Modelos SQLAlchemy](https://github.com/SPD-ES-2026-2/grupo2/blob/e91ea2531ca7f35c601918b8d1b622f94610b82d/src/persistencia/models.py)

Na camada documental, Amanda migrou o CRUD de notas fiscais para `elasticsearch-dsl`. A classe `NotaFiscalDoc` passou a executar a gravação, a leitura por ID, a atualização parcial e a exclusão. As listagens e contagens usam `Search` e filtros definidos com `Q`, e a carga em lote usa a serialização dos documentos com seus metadados. As assinaturas das operações de persistência foram mantidas para preservar a integração com o desktop, a API REST e o integrador. [CRUD documental](https://github.com/SPD-ES-2026-2/grupo2/blob/e91ea2531ca7f35c601918b8d1b622f94610b82d/src/persistencia/odm.py)

Amanda atualizou o README e o guia de responsabilidades e registrou sua entrega no relatório individual. A migração consta como **Pronto**. A revisão confirmou a sintaxe dos dois módulos e as assinaturas de 21 operações relacionais e 7 documentais. A execução do ODM migrado com um Elasticsearch ativo segue pendente. O README também atribui a Amanda a suíte de testes de persistência do integrante 6. Essa entrega está **Pendente**, com o roteiro e o esquema SQLite disponíveis e os casos automatizados por implementar. [Relatório original](https://github.com/SPD-ES-2026-2/grupo2/blob/ee056229198457db623931902990546ad241084b/docs/amanda-soares.md) · [Atribuição da suíte no README](https://github.com/SPD-ES-2026-2/grupo2/blob/14a1e35fcff98c9fd5b7b5474681eb2a17b5dcad/README.md#divis%C3%A3o-por-integrante) · [Roteiro dos testes](https://github.com/SPD-ES-2026-2/grupo2/blob/5b179fa54b22ef16c4eac99273b87f80676b08eb/tests/test_persistencia.py) · [Guia de responsabilidades](https://github.com/SPD-ES-2026-2/grupo2/blob/5b179fa54b22ef16c4eac99273b87f80676b08eb/guia_de_responsabilidades_da_equipe.md)
