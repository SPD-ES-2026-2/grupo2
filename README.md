# Auditoria de Notas Fiscais — Software para Persistência de Dados

Sistema híbrido de persistência (SQLite + Elasticsearch) para auditoria e busca por similaridade em notas fiscais com dados não padronizados.

## Como rodar
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
infra/iniciar.sh --popular                               # Windows: infra\iniciar.bat --popular
python -m src.aplicacao.servidor                         # http://localhost:8000/busca  e  /crud
pytest                                                   # testes (integrante 6)
```
- `infra/iniciar.sh` sobe o Elasticsearch (Docker); `--popular` já roda `python -m src.integracao.integrador`; `--kibana` sobe também o Kibana.
- Rede local: `http://<ip-da-máquina>:8000/busca`.
- Banco de dados já incluído: `database/db_relacional` (15.000 notas, 32.199 participantes, 235 produtos, 52.285 itens).

## Estrutura
- `database/`: banco SQLite `db_relacional` e scripts de carga (`scripts/popular_banco.py`).
- `infra/`: `docker-compose.yml`, `iniciar.sh`, `iniciar.bat`.
- `src/config.py`: configurações compartilhadas (caminho do banco, URL e índice do Elastic, porta).
- `src/persistencia/`: `models.py` (SQLAlchemy), `orm.py` (CRUD relacional, SQL puro), `odm.py` (mapping + CRUD documental).
- `src/integracao/integrador.py`: carga relacional → Elastic (pronta) e esqueleto Elastic → relacional.
- `src/aplicacao/`: `servidor.py` (junta as páginas), `api_rest.py` + `crud_web/` (integrante 5), `busca_auditoria.py` + `busca/` (integrante 8), `desktop_mvc.py` + `desktop/` (integrante 3).
- `tests/`: `test_persistencia.py` (roteiro) e `schema_teste.sql` (DDL para bancos temporários de teste).

## Divisão por Integrante
| Arquivos | Responsável | Papel | Estado |
| :--- | :--- | :--- | :--- |
| `database/db_relacional` | Integrante 1 | Banco SQLite | pronto |
| `infra/*`, `src/config.py`, `src/aplicacao/servidor.py`, `src/integracao/integrador.py` (carga) | Integrante 2 | Docker + carga inicial | **pronto** |
| `src/aplicacao/desktop_mvc.py` + `desktop/` | Integrante 3 | Desktop MVC (usa `orm.py`) | esqueleto |
| `src/persistencia/orm.py` + `odm.py` | Integrante 4 | Trocar SQL/queries por SQLAlchemy e elasticsearch-dsl, **mantendo assinaturas** | pendente |
| `src/aplicacao/api_rest.py` + `crud_web/` | Integrante 5 | API REST + página `/crud` (usa `odm.py`) | esqueleto |
| `tests/test_persistencia.py` | Integrante 6 | Testes | roteiro em comentários |
| `src/integracao/integrador.py` (`normalizar_nota`, Elastic → relacional) | Integrante 7 | Normalização e sentido inverso | guia na docstring |
| `src/aplicacao/busca_auditoria.py` + `busca/` | Integrante 8 | Busca `/busca` | **pronto** |

`orm.py` e `odm.py` já têm o CRUD funcionando com SQL/queries diretas (contrato descrito no topo de cada arquivo).

## Carga relacional → Elastic
A cada execução o índice é **apagado e recriado**; só valem os dados recém-carregados do relacional. A carga copia os dados crus (sem normalização); `_id` = `id_nota`.

**Normalização (integrante 7):** a função `normalizar_nota(doc, desativar_normalizacao=True)` já é chamada no pipeline. Ela só normaliza quando `desativar_normalizacao` é **False**; com True devolve o documento intacto. Na linha de comando, `--normalizar` liga a normalização.

## Mapping do Elasticsearch (índice `notas_fiscais_auditoria`)
Definido em `src/persistencia/odm.py` (`NotaFiscalDoc`, `ParticipanteDoc`, `ItemNotaDoc`). Um documento por nota fiscal, `"dynamic": "strict"`.
```
id_nota        keyword      (null se a nota nasceu no Elastic)
origem         keyword      "relacional" | "elastico"
data_emissao   date         yyyy-MM-dd
valor_total    double
vendedor       object  { id_participante: keyword,
                         nome: text[texto_sem_acento] + .keyword + .ngram,
                         documento: keyword + .digitos + .ngram,
                         tipo_pessoa: keyword }
comprador      object  (idem vendedor)
itens          nested  { id_produto: keyword,
                         nome_produto: text[texto_sem_acento] + .keyword + .ngram,
                         gtin: keyword + .digitos + .ngram,
                         unidade: keyword,
                         quantidade: double, valor_unitario: double, valor_total: double }
```
- Analyzers: `texto_sem_acento` (standard + lowercase + asciifolding), `ngram_sem_acento` (ngram 3-4), `ngram_digitos` (só dígitos + ngram 3-4). Normalizer `digitos_norm` (só dígitos): por isso "CNPJ: 21.667.453/0001-46" e "21667453000146" casam entre si.
- Alterações em relação ao esqueleto antigo: `vendedor`/`comprador` passaram de `Nested` para `Object`; `Float` virou `Double` (float de 32 bits distorceria valores em reais); `nome.raw` virou `nome.keyword`; foram acrescentados `origem` e os subcampos de busca.

## Busca (integrante 8)
- Colunas pesquisadas: `src/aplicacao/busca/config_busca.py` (`COLUNAS_BUSCA`; adicione/retire itens ali).
- Ponto A: Elastic traz valores distintos (match fuzzy, frase, ngram, termo exato, wildcard) e o `rapidfuzz` com `_weighted_scorer` ranqueia (`busca/fuzzy.py`). Datas opcionais (iguais = um dia).
- Ponto B: o usuário retira itens, avança, vê os documentos, o resumo (participantes, valor total, período) e baixa JSON. Os itens mantidos combinam com **OU**; documentos/GTIN são recuperados pelos dígitos (qualquer máscara).
