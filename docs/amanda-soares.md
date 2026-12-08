# Relatório de Amanda Soares

**Papel no projeto** — Integrante 4, responsável pela migração do CRUD para SQLAlchemy e `elasticsearch-dsl`.

## Contribuições

**02/12/2026 · `e91ea25`**

- Migrou `orm.py` para o ORM SQLAlchemy. As quatro entidades usam `SessionLocal` e as classes de `models.py` em uma sessão por operação, com commit no sucesso e rollback no erro. Violações de integridade viram `ErroIntegridade`, o `PRAGMA foreign_keys` é ativado em cada conexão e `orm.DB_PATH` continua valendo para bancos temporários. [ORM](../src/persistencia/orm.py)
- Migrou o CRUD de `odm.py` para o ODM. Gravação, leitura por id, atualização parcial e exclusão passam por `NotaFiscalDoc`, as listagens e contagens por `Search` com consultas montadas em `Q`, e a carga em lote por `to_dict(include_meta=True)`. [ODM](../src/persistencia/odm.py)
- Manteve os nomes, parâmetros e retornos das funções para não afetar o desktop, a API REST, o integrador e os testes.

## Validação e pendências

A entrega está **pronta**. Os dois módulos compilam e passaram no testes. Falta validar o `odm.py` com um Elasticsearch ativo. 

**07/12/2026 · commit  · entrega 2 (T4.1 a T4.4)**

- **T4.1 · totais calculados.** `calcular_total_item` calcula quantidade × valor unitário com `Decimal`, 2 casas e arredondamento comercial (3 × 10.555 = 31.67; com `float` daria 31.66), e `nota_fiscal.valor_total` é a soma dos itens (RN08). Nenhuma função recebe mais o `valor_total`, e `itens` que o tragam são recusados (RN09). `None`, vazio ou texto não numérico em `quantidade` e `valor_unitario` agora é `ErroRegra`, o que fecha a lacuna dos dois testes `xfail` (o `None` não vira mais o texto `"None"`). [ORM](../src/persistencia/orm.py)
- **T4.2 · nota completa numa transação.** `create_nota_fiscal` e `update_nota_fiscal` aceitam ids existentes ou cadastros novos de participante e produto e gravam tudo ou nada em uma única sessão (RN01 a RN03, RN06, RN07). `ErroRegra`, subclasse de `ErroIntegridade`, traz o `campo` do problema (por exemplo `("itens", 1, "quantidade")`) para a API e o `/crud` apontarem o campo. Também entram `parecidos_participante` e `parecidos_produto` (mesmo documento ou GTIN, comparando só os dígitos), a recusa de excluir o último item, e a recusa de excluir participante ou produto em uso dizendo em quantas notas aparecem (RN04). `delete_nota_fiscal` apaga a nota e os itens e mantém participantes e produtos (RN05).
- **T4.3 · `odm.py` sem `origem` e `tipo_pessoa`.** Os dois campos saíram do mapping, de `_preparar` e de `_query_filtros`. `id_nota` é obrigatório em `validar_nota`, e o texto só com dígitos também procura o `id_nota` (com peso alto), sem tratar documento com máscara como id. [ODM](../src/persistencia/odm.py)
- **T4.4 · ordem e filtro por id.** `read_participantes` e `read_produtos` ganharam `ordem` (`"padrao"` ou `"recentes"`) e o filtro por id; `read_notas_fiscais` ganhou `ordem` (`"padrao"`, `"data_recente"`, `"id_recente"`) e `id_nota`; `read_itens_nota` ganhou `id_produto`. A ordem entra no `select` antes de `limit/offset`, o id é comparado por igualdade exata (aceita só inteiro positivo) e uma ordem desconhecida levanta `ValueError`.

### Validação e pendências da entrega 2

- **Verificações do ORM e do ODM:** 48 verificações provisórias, feitas fora do repositório, passaram. Cobrem CA01 a CA07 e CA20 a CA22, a atomicidade da criação do zero (nada sobra no banco quando algo falha), o recálculo dos totais, os eventos do outbox agrupados em um por nota, o mapping e o filtro por `id_nota`.
- **Base real:** em uma cópia da base com 33.699 notas, `calcular_total_item` coincidiu com `conferir_base.calcular_total_item` nos 101.308 itens, e nenhum item atual é recusado pelas regras RN07. `parecidos_participante` leva cerca de 0,1 s. O `orm.py` tem a própria implementação do cálculo, e não importa a de `conferir_base`, para a camada de persistência não depender de um script de `database/`.
- **Testes do repositório:** `python -m pytest` passou de 290 aprovados para 216 aprovados, 55 falhas e 19 erros (56 pulados e 2 `xfail`). Todas as falhas vêm de quem ainda usa os contratos antigos: chamadas com `valor_total` ou com os cinco argumentos antigos de `create_nota_fiscal` (`tests/test_persistencia.py`, `tests/test_desktop_mvc.py` e o desktop), documentos sem `id_nota` ou com `origem` (`tests/test_persistencia.py`), o fluxo Elasticsearch → SQLite que sai do projeto (`tests/test_integracao.py`) e um teste da API que envia uma nota sem `id_nota` (`tests/test_api_rest.py`). Cabem aos integrantes 3 (T3.1 a T3.3), 5 (T5.1 e T5.4), 6 (T6.1 e T6.4) e 7 (T7.1 e T7.8). Os dois `xfail` continuam como `xfail` só porque o teste falha antes, na preparação com a assinatura antiga; ao adaptá-los, passarão a falhar por `XPASS(strict)` e o decorador deve ser removido.
- **Para o integrante 7:** `outbox.montar_documento_nota` e `integrador.montar_documentos` ainda gravam `origem` e `normalizador.py` ainda gera `tipo_pessoa`. Com o mapping `strict` sem esses campos, um índice recriado rejeitaria os documentos até a T7.1 remover os dois.
- **Pendentes:**  recriar o índice local depois de mudar o mapping.
