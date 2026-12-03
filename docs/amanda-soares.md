# Relatório de Amanda Soares

**Papel no projeto** — Integrante 4, responsável pela migração do CRUD para SQLAlchemy e `elasticsearch-dsl`.

## Contribuições

**02/12/2026 · `e91ea25`**

- Migrou `orm.py` para o ORM SQLAlchemy. As quatro entidades usam `SessionLocal` e as classes de `models.py` em uma sessão por operação, com commit no sucesso e rollback no erro. Violações de integridade viram `ErroIntegridade`, o `PRAGMA foreign_keys` é ativado em cada conexão e `orm.DB_PATH` continua valendo para bancos temporários. [ORM](../src/persistencia/orm.py)
- Migrou o CRUD de `odm.py` para o ODM. Gravação, leitura por id, atualização parcial e exclusão passam por `NotaFiscalDoc`, as listagens e contagens por `Search` com consultas montadas em `Q`, e a carga em lote por `to_dict(include_meta=True)`. [ODM](../src/persistencia/odm.py)
- Manteve os nomes, parâmetros e retornos das funções para não afetar o desktop, a API REST, o integrador e os testes.

## Validação e pendências

A entrega está **pronta**. Os dois módulos compilam e passaram no testes. Falta validar o `odm.py` com um Elasticsearch ativo. 
