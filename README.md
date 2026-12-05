# Auditoria de Notas Fiscais — Software para Persistência de Dados

Sistema híbrido de persistência (SQLite + Elasticsearch) para auditoria e busca por similaridade em notas fiscais com dados não padronizados.

## Como rodar
```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
bash infra/iniciar.sh --popular                          # Windows: infra\iniciar.bat --popular
python -m src.aplicacao.servidor                         # http://localhost:8000/busca  e  /crud
```
- `infra/iniciar.sh` sobe o Elasticsearch (Docker); `--popular` já roda `python -m src.integracao.integrador`; `--kibana` sobe também o Kibana.
- Rede local: `http://<ip-da-máquina>:8000/busca`.
- Banco de dados já incluído: `database/db_relacional` (15.000 notas, 32.199 participantes, 235 produtos, 52.285 itens).

### Desktop MVC

Com as dependências do projeto e o Tkinter instalados, abra o desktop na raiz do repositório:

```bash
python -m src.aplicacao.desktop_mvc
```

A interface usa o SQLite local. As abas permitem cadastrar, consultar, editar e excluir participantes, produtos, notas fiscais e itens. Em **Notas fiscais**, selecione uma nota e use **Ver itens da nota** para abrir seus itens. Para validar o desktop em um SQLite temporário, rode `python -m pytest tests/test_desktop_mvc.py`.

## Estrutura
- `database/`: banco SQLite `db_relacional` e script de população (`scripts/popular_banco.py`).
- `infra/`: `docker-compose.yml`, `iniciar.sh`, `iniciar.bat`.
- `src/config.py`: configurações compartilhadas (caminho do banco, URL e índice do Elastic, porta).
- `src/persistencia/`: `models.py` (SQLAlchemy), `orm.py` (CRUD relacional, SQLAlchemy), `odm.py` (mapping + CRUD documental).
- `src/integracao/integrador.py`: carga inicial SQLite → Elasticsearch implementada. Normalização e carga no sentido inverso pendentes.
- `src/aplicacao/`: `servidor.py` (junta as páginas), `api_rest.py` + `crud_web/` (integrante 5), `busca_auditoria.py` + `busca/` (integrante 8), `desktop_mvc.py` + `desktop/` (integrante 3).
- `tests/` contém os testes do desktop (`test_desktop_mvc.py`), o roteiro da suíte ORM/ODM (`test_persistencia.py`) e o esquema dos bancos temporários (`schema_teste.sql`).

## Preservação do banco SQLite

O Git guarda a base populada em `database/db_relacional` e o script `database/scripts/popular_banco.py`. Para regenerar a base, o script precisa de `resultado_distintos_limpo.json`, com a chave `valores_distintos`. Esse insumo ainda precisa ser recuperado.

O script lê o JSON e recria as quatro tabelas de `db_relacional` no diretório em que é executado. Quando precisar gerar outra base, execute o script em um diretório separado com seu próprio JSON para preservar os registros da base versionada.

## Divisão por Integrante

Atualize esta tabela e a seção correspondente no [guia de responsabilidades](guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante) sempre que o responsável ou o estado de uma entrega mudar. O [AGENTS.md](AGENTS.md) descreve o protocolo de conferência.

| Integrante | Responsável | Arquivos | Papel | Estado |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Deivison Oliveira da Silva | `database/db_relacional`, `database/scripts/` | Banco SQLite | **Pronto** — banco populado e verificado. |
| 2 | Mateus Almeida | `infra/`, `src/config.py`, `src/aplicacao/servidor.py`, `src/integracao/integrador.py` (carga inicial) | Docker, carga inicial e documentação do mapping | **Pronto** — infraestrutura e carga implementadas, com contribuição de Moisés Ferreira no integrador. |
| 3 | Thiago Nascente Borges | `src/persistencia/orm.py`, `src/aplicacao/desktop_mvc.py`, `src/aplicacao/desktop/`, `tests/test_desktop_mvc.py` | CRUD relacional em SQL puro e Desktop MVC | **Pronto** — desktop Tkinter integrado ao CRUD das quatro entidades, com filtros, paginação e testes. |
| 4 | Amanda Soares | `src/persistencia/orm.py`, `src/persistencia/odm.py` | Migração do CRUD para SQLAlchemy e `elasticsearch-dsl` | **Pronto** — `orm.py` usa `SessionLocal` e as classes de `models.py`, e `odm.py` usa `NotaFiscalDoc`, `Search` e `Q`, com o contrato preservado. Falta validar o `odm.py` com um Elasticsearch ativo. [Relatório individual](docs/amanda-soares.md) |
| 5 | Mateus Silva | `src/persistencia/odm.py`, `src/aplicacao/api_rest.py`, `src/aplicacao/crud_web/`, `tests/test_api_rest.py` | CRUD documental, API REST e página `/crud` | **Pronto** — endpoints REST `GET`/`POST`/`PUT`/`DELETE` em `/crud/api/notas` e página `/crud` com cadastro, listagem, consulta, edição e exclusão. Testes passaram contra um Elasticsearch 8.13.4 ativo. Falta repetir a validação pelo Docker Compose, que não iniciou containers na máquina de teste. |
| 6 | Amanda Soares | `tests/test_persistencia.py`, `tests/schema_teste.sql` | Testes de persistência ORM/ODM | **Pendente** — roteiro e esquema de teste disponíveis. Faltam os casos da suíte de persistência. |
| 7 | Moisés Ferreira | `src/integracao/integrador.py` | Normalização e sincronização bidirecional incremental | **Parcial** — carga inicial com `_id` estável implementada. Faltam a normalização, o fluxo Elasticsearch → SQLite e a sincronização incremental. |
| 8 | Mateus Almeida | `src/aplicacao/busca_auditoria.py`, `src/aplicacao/busca/` | Busca `/busca` | **Pronto** — busca, filtro temporal, refinamento, resumo e exportação implementados. |

A indexação da carga inicial (integrante 2) e a execução de `/busca` (integrante 8) ainda precisam de validação com um Elasticsearch ativo.

As evidências da entrega desktop estão no [relatório de Thiago Nascente Borges](docs/thiago-nascente-borges.md).

## Carga relacional → Elastic
A cada execução o índice é **apagado e recriado**; só valem os dados recém-carregados do relacional. A carga copia os dados crus (sem normalização); `_id` = `id_nota`.

**Normalização e carga inversa (integrante 7).** A carga atual preserva os dados de origem. `--normalizar` e `--sentido elastic-para-relacional` acionam funções que ainda lançam `NotImplementedError`.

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
