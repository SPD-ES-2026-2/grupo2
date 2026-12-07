# Conferência da base relacional: RN01, RN03 e RN08

**Tarefa** — T1.3 (integrante 1). **Data** — 07/12/2026. **Resultado** — a base de demonstração (`database/carga_inicial.sql.gz`) está **de acordo** com as três regras. Nenhuma violação encontrada.

## Como reproduzir

```bash
python -m database.scripts.conferir_base            # confere database/db_relacional
python -m database.scripts.conferir_base --json     # relatório para máquina
python -m pytest tests/test_conferencia_base.py     # testes da conferência (inclui a base completa)
```

O comando só lê o banco (`PRAGMA query_only`) e devolve código de saída 0 (conforme), 1 (há violações) ou 2 (banco ausente). Leva cerca de meio segundo nas 33.699 notas.

## Base conferida

| Tabela | Registros |
| :--- | ---: |
| `nota_fiscal` | 33.699 |
| `item_nota` | 101.308 |
| `participante` | 33.699 |
| `produto` | 235 |

## Resultado por regra

| Regra | O que foi conferido | Violações |
| :--- | :--- | ---: |
| RN01 | Toda nota tem vendedor e comprador existentes em `participante` | 0 |
| RN01 | Toda nota tem pelo menos 1 item | 0 |
| RN03 | `item_nota` tem chave única `(id_nota, id_produto)` no esquema | 0 |
| RN03 | Nenhum produto aparece mais de uma vez na mesma nota | 0 |
| RN08 | `item_nota.valor_total` = quantidade × valor unitário, 2 casas, meio para cima | 0 |
| RN08 | `nota_fiscal.valor_total` = soma dos `item_nota.valor_total` da nota | 0 |
| RN08 | `quantidade` e `valor_unitario` (texto) são números válidos | 0 |

## O que o esquema garante e o que depende do código

| Regra | Quem garante hoje |
| :--- | :--- |
| Vendedor e comprador obrigatórios | **SQLite**: `NOT NULL` e chave estrangeira |
| Produto uma única vez por nota | **SQLite**: chave primária `(id_nota, id_produto)` |
| Pelo menos 1 item por nota; não excluir o último item | **Código** (T4.2). O esquema não consegue impor; a base atual cumpre por construção dos dados |
| Totais do item e da nota | **Código** (T4.1). As colunas são gravadas e não há trigger de cálculo |

Por isso a conferência olha os **dados**, e não apenas o esquema.

## Observações

- **Vendedor e comprador iguais.** Nenhuma nota da base usa o mesmo participante nos dois papéis. A RN01 permite isso, então a base de demonstração não exercita esse caso.
- **O arredondamento "meio para cima" não é exercitado pelos dados.** Nenhum item tem produto que caia exatamente no meio (terceira casa igual a 5) e nenhum valor unitário tem mais de 2 casas. Por isso o CA06 (3 × 10,555 = 31,67) é coberto por teste próprio: `test_total_do_item_arredonda_meio_para_cima`.
- **Texto e ponto decimal.** `quantidade` e `valor_unitario` são texto no SQLite e todos usam ponto (`2419.32`). Valor com vírgula seria relatado como não numérico.
- **Dependência da T4.1.** A função de referência é `conferir_base.calcular_total_item`. Quando o `orm.py` ganhar o cálculo da RN08, o ideal é reaproveitá-la ou testar que as duas dão o mesmo resultado, para a regra não ter duas definições.
