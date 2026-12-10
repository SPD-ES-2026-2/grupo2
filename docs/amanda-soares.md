# Relatório de Amanda Soares

**Papel no projeto** — Integrante 4, responsável pela migração do CRUD para SQLAlchemy e `elasticsearch-dsl`.

## Contribuições

**02/12/2026 · `e91ea25`**

- Migrou `orm.py` para o ORM SQLAlchemy. As quatro entidades usam `SessionLocal` e as classes de `models.py` em uma sessão por operação, com commit no sucesso e rollback no erro. Violações de integridade viram `ErroIntegridade`, o `PRAGMA foreign_keys` é ativado em cada conexão e `orm.DB_PATH` continua valendo para bancos temporários. [ORM](../src/persistencia/orm.py)
- Migrou o CRUD de `odm.py` para o ODM. Gravação, leitura por id, atualização parcial e exclusão passam por `NotaFiscalDoc`, as listagens e contagens por `Search` com consultas montadas em `Q`, e a carga em lote por `to_dict(include_meta=True)`. [ODM](../src/persistencia/odm.py)
- Manteve os nomes, parâmetros e retornos das funções para não afetar o desktop, a API REST, o integrador e os testes.

## Validação da Entrega 1

A entrega ficou **pronta** após a migração dos dois módulos. A execução com Elasticsearch ativo foi registrada no fechamento da Entrega 2.

**07/12/2026 · `5f06b13` · Entrega 2 (T4.1 a T4.4)**

- **T4.1 · totais calculados.** `calcular_total_item` calcula quantidade × valor unitário com `Decimal`, 2 casas e arredondamento comercial (3 × 10.555 = 31.67; com `float` daria 31.66), e `nota_fiscal.valor_total` é a soma dos itens (RN08). Nenhuma função recebe mais o `valor_total`, e `itens` que o tragam são recusados (RN09). `None`, vazio ou texto não numérico em `quantidade` e `valor_unitario` agora é `ErroRegra`, o que fecha a lacuna dos dois testes `xfail` (o `None` não vira mais o texto `"None"`). [ORM](../src/persistencia/orm.py)
- **T4.2 · nota completa numa transação.** `create_nota_fiscal` e `update_nota_fiscal` aceitam ids existentes ou cadastros novos de participante e produto e gravam tudo ou nada em uma única sessão (RN01 a RN03, RN06, RN07). `ErroRegra`, subclasse de `ErroIntegridade`, traz o `campo` do problema (por exemplo `("itens", 1, "quantidade")`) para a API e o `/crud` apontarem o campo. Também entram `parecidos_participante` e `parecidos_produto` (mesmo documento ou GTIN, comparando só os dígitos), a recusa de excluir o último item, e a recusa de excluir participante ou produto em uso dizendo em quantas notas aparecem (RN04). `delete_nota_fiscal` apaga a nota e os itens e mantém participantes e produtos (RN05).
- **T4.3 · `odm.py` sem `origem` e `tipo_pessoa`.** Os dois campos saíram do mapping, de `_preparar` e de `_query_filtros`. `id_nota` é obrigatório em `validar_nota`, e o texto só com dígitos também procura o `id_nota` (com peso alto), sem tratar documento com máscara como id. [ODM](../src/persistencia/odm.py)
- **T4.4 · ordem e filtro por id.** `read_participantes` e `read_produtos` ganharam `ordem` (`"padrao"` ou `"recentes"`) e o filtro por id; `read_notas_fiscais` ganhou `ordem` (`"padrao"`, `"data_recente"`, `"id_recente"`) e `id_nota`; `read_itens_nota` ganhou `id_produto`. A ordem entra no `select` antes de `limit/offset`, o id é comparado por igualdade exata (aceita só inteiro positivo) e uma ordem desconhecida levanta `ValueError`.

### Validação inicial da Entrega 2, em 07/12/2026

- **Verificações do ORM e do ODM:** 48 verificações provisórias, feitas fora do repositório, passaram. Cobrem CA01 a CA07 e CA20 a CA22, a atomicidade da criação do zero (nada sobra no banco quando algo falha), o recálculo dos totais, os eventos do outbox agrupados em um por nota, o mapping e o filtro por `id_nota`.
- **Base real:** em uma cópia da base com 33.699 notas, `calcular_total_item` coincidiu com `conferir_base.calcular_total_item` nos 101.308 itens, e nenhum item atual é recusado pelas regras RN07. `parecidos_participante` leva cerca de 0,1 s. O `orm.py` tem a própria implementação do cálculo, e não importa a de `conferir_base`, para a camada de persistência não depender de um script de `database/`.
- **Testes do repositório:** `python -m pytest` registrou 216 aprovações, 55 falhas, 19 erros, 56 casos pulados e 2 `xfail` durante a migração. Os resultados refletiam as assinaturas antigas usadas pelo desktop, pela API e pela suíte e os campos legados dos documentos. Os módulos consumidores foram adaptados durante a integração da `main`.
- **Mapping:** nessa revisão, o outbox e o integrador ainda geravam campos legados. A T7.1 removeu esses campos e o normalizador para usar o mapping atualizado.

**09/12/2026 · `2847db0` · Atualização da Entrega 2**
- **`orm.py` · acesso ao banco.** `_fabrica_sessoes` deixou de exigir que o banco exista. Se o caminho é `config.DB_LOCAL_PATH` e o arquivo não existe, chama `controle.preparar_banco`, que cria a cópia local a partir de `db_relacional`. O timeout do SQLite ficou fixo em 30 s. O cabeçalho do módulo passou a declarar que o ORM é a única origem de escrita do sistema e ganhou uma seção REGRAS.
- **`orm.py` · integridade pelo banco.** `delete_participante`, `delete_produto` e `create_item_nota` deixaram de verificar em Python o uso do registro, a existência da nota ou do produto e a duplicidade do item. As chaves estrangeiras (`PRAGMA foreign_keys` ativo em cada conexão) e a chave primária composta de `item_nota` recusam esses casos, e o erro sobe como `ErroIntegridade`. Isso substitui a recusa com contagem de notas (RN04) da entrada anterior. `delete_item_nota` continua levantando `ErroRegra` ao excluir o último item.
- **`orm.py` · totais.** `calcular_total_item` passou a devolver `float` (a conta continua em `Decimal`, com 2 casas e arredondamento comercial), e `_decimal` passou a validar também o sinal de `quantidade` e `valor_unitario`. `_gravar_itens` agora termina com `_recalcular_total`, e `create_nota_fiscal` e `update_nota_fiscal` seguem o mesmo caminho: a nota é criada com `valor_total=0.0` dentro da transação e o total final é a soma dos itens.
- **`orm.py` · validações e filtros.** `_exigir_texto` só valida, e o novo `_atualizar` aplica os campos não `None` em `update_participante` e `update_produto`. `_validar_ordem` usa as tuplas `ORDENS_CADASTRO` e `ORDENS_NOTA` (ordem desconhecida continua levantando `ValueError`). Os filtros por id deixaram de ser validados, e `parecidos_participante` e `parecidos_produto` passaram a filtrar em Python comparando só os dígitos. `_resolver_itens` agora devolve um dicionário por `id_produto`, e o `campo` dos `ErroRegra` ficou mais curto (por exemplo `("vendedor", "id_participante")`). Em `create_nota_fiscal`, data vazia é `ErroRegra`, e data mal formada levanta o `ValueError` de `date.fromisoformat`. Um `gtin` vazio passou a ser gravado como texto vazio, e não mais como `NULL`.
- **`odm.py`.** A mudança está em `_query_filtros`: a consulta `term` por `id_nota` (peso 1000) passou a ser montada em `por_id` e a entrar no início da lista de `should`, com a condição `isdigit()`. Para texto com dígitos comuns, a busca é equivalente. O docstring ganhou duas regras: toda nota nasce no SQLite e os dados são gravados como vêm dele, sem normalização. Os comentários de rastreabilidade (RN, CA, T4.x) saíram dos dois arquivos.

**10/12/2026 · `21d88c7` · Fechamento de T4.1 a T4.4**

- Mateus de Almeida Souza ajustou o ORM para gravar `NULL` ao criar um produto com GTIN em branco ou limpar o campo na alteração (RN07). A correção resolveu os dois casos de `test_gtin_opcional` e foi coberta nos testes de persistência e do desktop.
- A equipe aceitou o caminho de erro atual na validação de produto novo. A validação final com Elasticsearch e RabbitMQ ativos foi concluída no mesmo dia. [Fechamento da entrega](../guia_de_responsabilidades_da_equipe.md#encerramento-da-entrega-2)
