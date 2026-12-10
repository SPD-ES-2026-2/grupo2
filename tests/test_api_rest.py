"""
Integrante 5: testes da API REST /crud/api e da página /crud (entrega 2, T5.4).

Execute na raiz do projeto:
    python -m pytest tests/test_api_rest.py -v

Arquitetura testada (roadmap, RN11 e RN14):
  * ESCRITA: a API grava no SQLite pelo orm.py; os gatilhos do outbox registram o evento na mesma transação.
  * LEITURA da lista e do detalhe: Elasticsearch (odm.py). O formulário de alteração lê do SQLite (/edicao).
  * Só se grava com a integração no estado `ativa` (controle.situacao); fora dele, 503 e nada muda.

Isolamento (nenhum serviço real é usado, nem o banco real):
  * SQLite: um arquivo temporário por teste, criado com tests/schema_teste.sql (o mesmo esquema conferido contra o
    banco real em test_persistencia.py) e preparado por `controle.preparar_banco` (outbox, gatilhos, WAL e tabelas de
    controle). `config.DB_RELACIONAL_PATH` e `orm.DB_PATH` apontam para ele.
  * Estado da integração: o `controle.situacao` REAL, lendo o estado gravado no banco temporário e os sinais de vida
    dos processos (fixture `integracao`).
  * Elasticsearch: só o CLIENTE é simulado (`ElasticSimulado`). O odm.py real monta as consultas; o simulador as
    interpreta em memória e recusa qualquer escrita (a API nunca escreve no Elasticsearch).
  * Consumidor: `aplicar_eventos` faz o papel dele, com as funções reais do outbox (`montar_documento_nota`,
    `marcar_aplicados`, `marcar_falha`).
O app de teste monta o router e os arquivos estáticos do /crud como em src/aplicacao/servidor.py (linhas do
`app.mount("/crud/static", ...)` e `app.include_router(router_crud)`), sem depender dos outros routers.
"""
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from elasticsearch import ConnectionError as ESConnectionError
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient

from src import config
from src.aplicacao import api_rest
from src.integracao import controle, outbox
from src.persistencia import odm, orm

ESQUEMA = Path(__file__).with_name("schema_teste.sql")
PASTA_DO_BANCO_REAL = (Path(config.BASE_DIR) / "database").resolve()
URL = "/crud/api/notas"
ID_MAXIMO = 2**63 - 1

PARTICIPANTES = [("Mercado São João", "21.667.453/0001-46"), ("Maria do Carmo", "123.456.789-09")]
PRODUTOS = [("Arroz tipo 1", "7891234567895", "UN"), ("Feijão", None, "KG")]


# =====================================================================================================================
# Elasticsearch simulado (somente o cliente)
# =====================================================================================================================
def _dobrar(texto) -> str:
    """Minúsculas e sem acentos: aproxima o analyzer do índice (asciifolding) para a busca textual."""
    decomposto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def _digitos(texto) -> str:
    return "".join(c for c in str(texto or "") if c.isdigit())


def _valor(doc, caminho: str):
    for parte in caminho.split("."):
        doc = doc.get(parte) if isinstance(doc, dict) else None
    return doc


def _contem(texto, consulta) -> bool:
    alvo = _dobrar(texto)
    return all(palavra in alvo for palavra in _dobrar(consulta).split())


class ElasticSimulado:
    """Cliente falso do Elasticsearch: documentos em memória e só o subconjunto de consultas que
    `odm._query_filtros` monta (match_all, bool, multi_match, nested/match, term e range). Uma consulta fora desse
    subconjunto faz o teste falhar, em vez de responder algo inventado. Analyzers e `fuzziness` são aproximados
    (sem acento, sem diferença de caixa); o comportamento exato do índice é validado com o Elasticsearch real (T6.3).
    Qualquer escrita (index, update, delete, bulk...) falha o teste: só a integração escreve no Elasticsearch."""

    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.no_ar = True
        self.consultas: list[dict] = []
        self.escritas: list[str] = []
        self.indices = SimpleNamespace(exists=self._indice_existe, create=self._escrita("indices.create"),
                                       delete=self._escrita("indices.delete"))
        for metodo in ("index", "create", "update", "delete", "bulk", "update_by_query", "delete_by_query"):
            setattr(self, metodo, self._escrita(metodo))

    # --- conexão
    def options(self, **_):
        return self

    def ping(self, **_):
        return self.no_ar

    def _conectar(self):
        if not self.no_ar:
            raise ESConnectionError("Elasticsearch fora do ar (simulado)")

    def _indice_existe(self, **_):
        self._conectar()
        return True

    def _escrita(self, nome):
        def recusar(*_, **__):
            self.escritas.append(nome)
            raise AssertionError(f"a API não pode escrever no Elasticsearch ({nome}); só a integração escreve (RN11)")
        return recusar

    # --- leituras usadas pelo odm.py
    def _casa(self, consulta, doc) -> bool:
        (tipo, corpo), = consulta.items()
        if tipo == "match_all":
            return True
        if tipo == "bool":
            obrigatorias = corpo.get("must", []) + corpo.get("filter", [])
            if not all(self._casa(c, doc) for c in obrigatorias):
                return False
            alternativas = corpo.get("should", [])
            minimo = corpo.get("minimum_should_match", 0 if obrigatorias else 1) if alternativas else 0
            return sum(self._casa(c, doc) for c in alternativas) >= minimo
        if tipo == "multi_match":
            return any(_contem(_valor(doc, campo), corpo["query"]) for campo in corpo["fields"])
        if tipo == "nested":
            return any(self._casa(corpo["query"], {corpo["path"]: item}) for item in doc.get(corpo["path"]) or [])
        if tipo == "match":
            (campo, argumento), = corpo.items()
            return _contem(_valor(doc, campo), argumento["query"] if isinstance(argumento, dict) else argumento)
        if tipo == "term":
            (campo, alvo), = corpo.items()
            alvo = alvo["value"] if isinstance(alvo, dict) else alvo
            if campo.endswith(".digitos"):
                return _digitos(_valor(doc, campo.removesuffix(".digitos"))) == alvo
            return str(_valor(doc, campo)) == str(alvo)
        if tipo == "range":
            (campo, limites), = corpo.items()
            valor = str(_valor(doc, campo))
            return ("gte" not in limites or valor >= limites["gte"]) and ("lte" not in limites or valor <= limites["lte"])
        raise AssertionError(f"consulta não prevista pelo simulador: {tipo}")

    def _filtrar(self, consulta):
        consulta = consulta or {"match_all": {}}
        return [(i, d) for i, d in self.docs.items() if self._casa(consulta, d)]

    def search(self, index=None, body=None, **_):
        self._conectar()
        body = body or {}
        self.consultas.append(body)
        achados = self._filtrar(body.get("query"))
        achados.sort(key=lambda par: (str(par[1].get("data_emissao")), int(par[0])), reverse=True)
        inicio = body.get("from", 0)
        pagina = achados[inicio:inicio + body.get("size", 10)]
        return SimpleNamespace(body={"hits": {
            "total": {"value": len(achados), "relation": "eq"}, "max_score": 1.0,
            "hits": [{"_index": index, "_id": i, "_score": 1.0, "_source": d} for i, d in pagina]}})

    def count(self, index=None, query=None, **_):
        self._conectar()
        self.consultas.append({"query": query})
        return {"count": len(self._filtrar(query))}

    def get(self, index=None, id=None, **_):
        self._conectar()
        doc = self.docs.get(str(id))
        if doc is None:
            return {"_index": index, "_id": str(id), "found": False}
        return {"_index": index, "_id": str(id), "found": True, "_source": doc}


# =====================================================================================================================
# Fixtures
# =====================================================================================================================
@pytest.fixture
def banco(tmp_path, monkeypatch):
    """SQLite temporário com o esquema oficial de testes, dois participantes e dois produtos já cadastrados
    (inseridos ANTES dos gatilhos do outbox: o outbox começa vazio)."""
    caminho = tmp_path / "db_relacional"
    assert PASTA_DO_BANCO_REAL not in caminho.resolve().parents, "os testes nunca usam o banco real"
    with closing(sqlite3.connect(caminho)) as conn:
        conn.executescript(ESQUEMA.read_text(encoding="utf-8"))
        conn.executemany("INSERT INTO participante (nome, documento) VALUES (?, ?)", PARTICIPANTES)
        conn.executemany("INSERT INTO produto (nome_produto, gtin, unidade) VALUES (?, ?, ?)", PRODUTOS)
        conn.commit()
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", caminho)
    monkeypatch.setattr(orm, "DB_PATH", caminho)
    controle.preparar_banco(caminho)
    return caminho


@pytest.fixture
def es(monkeypatch):
    simulado = ElasticSimulado()
    monkeypatch.setattr(config, "ES_INDEX", "notas_teste_api_rest")
    monkeypatch.setattr(odm, "get_client", lambda: simulado)
    monkeypatch.setattr(odm, "_indices_verificados", set())
    return simulado


class Integracao:
    """Põe a integração em cada estado gravando no banco temporário o que os processos reais gravam
    (`integracao_estado` e `processo_sinal`). O estado em si é calculado pelo `controle.situacao` real."""

    def __init__(self, banco, es):
        self.banco, self.es = banco, es

    def _sinais(self, rabbitmq_ok=True, consumidor=True):
        controle.registrar_sinal("publicador", rabbitmq_ok, db_path=self.banco)
        if consumidor:
            controle.registrar_sinal("consumidor", rabbitmq_ok, db_path=self.banco)
        else:
            with closing(sqlite3.connect(self.banco)) as conn, conn:
                conn.execute("DELETE FROM processo_sinal WHERE processo = 'consumidor'")

    def ativa(self):
        self.es.no_ar = True
        self._sinais()
        controle.gravar("ativada", 1, db_path=self.banco)
        controle.gravar("consistente", 1, db_path=self.banco)

    def desativada(self):
        controle.desativar(self.banco)

    def reativada(self):
        """Desativar (se ainda não estiver) e ativar de novo: fica `sincronizando` até o publicador corrigir as
        diferenças (RN16). `controle.ativar` só age sobre uma integração desativada."""
        if controle.ativada(self.banco):
            controle.desativar(self.banco)
        controle.ativar(self.banco)

    def carga_em_massa(self):
        """O que o publicador grava durante a carga em massa (publicador.Coordenador.passo/sincronizar, RN26)."""
        controle.gravar("consistente", 0, db_path=self.banco)
        controle.gravar("carga_em_andamento", 1, db_path=self.banco)

    def sincronizada(self):
        """Fim da sincronização: o publicador marca o banco como consistente."""
        controle.gravar("carga_em_andamento", 0, db_path=self.banco)
        controle.gravar("consistente", 1, db_path=self.banco)

    def rabbitmq_fora(self):
        self._sinais(rabbitmq_ok=False)

    def consumidor_fora(self):
        self._sinais(consumidor=False)

    def elasticsearch_fora(self):
        self.es.no_ar = False

    def estado(self) -> str:
        return controle.situacao(self.banco)["estado"]


@pytest.fixture
def integracao(banco, es):
    estado = Integracao(banco, es)
    estado.ativa()
    assert estado.estado() == "ativa"
    return estado


def _app() -> FastAPI:
    """Mesma montagem do /crud feita em src/aplicacao/servidor.py."""
    app = FastAPI()
    app.mount("/crud/static", StaticFiles(directory=Path(api_rest.__file__).parent / "crud_web" / "static"),
              name="crud_static")
    app.include_router(api_rest.router)
    return app


@pytest.fixture
def cliente(banco, es, integracao):
    with TestClient(_app()) as cliente_http:
        yield cliente_http


# =====================================================================================================================
# Auxiliares
# =====================================================================================================================
def _nota(**alteracoes) -> dict:
    """Corpo no modo padrão: ids de participantes e produtos já cadastrados."""
    nota = {"data_emissao": "2024-03-15", "vendedor": {"id_participante": 1}, "comprador": {"id_participante": 2},
            "itens": [{"id_produto": 1, "quantidade": "2", "valor_unitario": "12.50"}]}
    nota.update(alteracoes)
    return nota


def _nota_do_zero(**alteracoes) -> dict:
    """Corpo no modo "tudo do zero": participantes e produto novos, criados com a nota."""
    nota = {"data_emissao": "2024-05-02",
            "vendedor": {"nome": "Loja Nova Ltda.", "documento": "11.222.333/0001-81"},
            "comprador": {"nome": "Cliente Novo", "documento": "529.982.247-25"},
            "itens": [{"produto": {"nome_produto": "Café torrado", "gtin": "7894900011517", "unidade": "PCT"},
                       "quantidade": "3", "valor_unitario": "10.555"}]}
    nota.update(alteracoes)
    return nota


def _sem(chave: str) -> dict:
    nota = _nota()
    del nota[chave]
    return nota


def _contar(banco, tabela: str) -> int:
    with closing(sqlite3.connect(banco)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


TABELAS = ("participante", "produto", "nota_fiscal", "item_nota", "outbox_evento")


def _contagens(banco) -> dict:
    return {tabela: _contar(banco, tabela) for tabela in TABELAS}


def _eventos(banco, depois_de: int = 0) -> list[tuple[str, int]]:
    with closing(sqlite3.connect(banco)) as conn:
        return conn.execute("SELECT event_type, aggregate_id FROM outbox_evento WHERE id > ? ORDER BY id",
                            (depois_de,)).fetchall()


def _ultimo_evento(banco) -> int:
    with closing(sqlite3.connect(banco)) as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM outbox_evento").fetchone()[0]


def _locs(resposta) -> list[tuple]:
    return [tuple(erro["loc"]) for erro in resposta.json()["detail"]]


def aplicar_eventos(banco, es, falhar=()) -> None:
    """Faz o papel do consumidor: para cada nota com evento pendente, grava no Elasticsearch simulado o documento
    montado do SQLite (ou o remove, se a nota não existe mais) e marca os eventos como aplicados. As notas em
    `falhar` têm os eventos marcados com falha (como uma mensagem que caiu na DLQ)."""
    with closing(outbox.conectar(banco)) as conn:
        pendentes = conn.execute("SELECT aggregate_id, MAX(id) AS versao FROM outbox_evento "
                                 "WHERE aplicado_em IS NULL GROUP BY aggregate_id").fetchall()
        for linha in pendentes:
            id_nota, versao = linha["aggregate_id"], linha["versao"]
            if id_nota in falhar:
                outbox.marcar_falha(conn, id_nota, versao, "falha simulada no consumidor")
                continue
            documento = outbox.montar_documento_nota(conn, id_nota)
            if documento is None:
                es.docs.pop(str(id_nota), None)
            else:
                es.docs[str(id_nota)] = documento
            outbox.marcar_aplicados(conn, id_nota, versao)


def _cadastrar(cliente, **alteracoes) -> int:
    resposta = cliente.post(URL, json=_nota(**alteracoes))
    assert resposta.status_code == 201, resposta.text
    return resposta.json()["id_nota"]


def _situacao(cliente, id_nota) -> str:
    resposta = cliente.get(f"{URL}/{id_nota}/situacao")
    assert resposta.status_code == 200, resposta.text
    return resposta.json()["situacao"]


# =====================================================================================================================
# Página e montagem
# =====================================================================================================================
def test_pagina_crud_e_estaticos(cliente):
    resposta = cliente.get("/crud")
    assert resposta.status_code == 200 and "text/html" in resposta.headers["content-type"]
    assert "/crud/static/crud.js" in resposta.text and "/crud/static/crud.css" in resposta.text
    assert cliente.get("/crud/static/crud.js").status_code == 200
    assert cliente.get("/crud/static/crud.css").status_code == 200


def test_servidor_inclui_o_crud():
    """A montagem real do servidor (src/aplicacao/servidor.py, com o api_integracao.py da T2.2).

    Nas versões novas do FastAPI, `app.routes` guarda cada `include_router` como um único objeto, sem os caminhos
    das rotas. Por isso a conferência usa o OpenAPI (rotas e métodos registrados) e requisições reais. O cliente é
    criado sem `with`: o ciclo de vida (publicador e consumidor) não sobe, e nenhuma requisição usa banco."""
    from src.aplicacao import servidor

    metodos = {caminho: set(operacoes) for caminho, operacoes in servidor.app.openapi()["paths"].items()}
    esperado = {
        "/crud": {"get"},
        URL: {"get", "post"},
        f"{URL}/{{id_nota}}": {"get", "put", "delete"},
        f"{URL}/{{id_nota}}/edicao": {"get"},
        f"{URL}/{{id_nota}}/situacao": {"get"},
        "/crud/api/participantes/parecidos": {"get"},
        "/crud/api/participantes/{id_participante}": {"get"},
        "/crud/api/produtos/parecidos": {"get"},
        "/crud/api/produtos/{id_produto}": {"get"},
    }
    for caminho, verbos in esperado.items():
        assert verbos <= metodos.get(caminho, set()), caminho
    assert "/integracao/api/estado" in metodos                       # usado pela tela para o modo somente leitura

    cliente = TestClient(servidor.app)
    pagina = cliente.get("/crud")
    assert pagina.status_code == 200 and "/crud/static/crud.js" in pagina.text
    assert cliente.get("/crud/static/crud.js").status_code == 200
    assert cliente.get("/crud/static/crud.css").status_code == 200
    # a ordem das rotas vale no servidor real: sem `documento`, o erro é do parâmetro, não de um id inválido
    resposta = cliente.get("/crud/api/participantes/parecidos")
    assert resposta.status_code == 422 and resposta.json()["detail"][0]["loc"] == ["query", "documento"]


def test_rotas_parecidos_declaradas_antes_das_rotas_por_id():
    caminhos = [rota.path for rota in api_rest.router.routes]
    for base, chave in (("participantes", "id_participante"), ("produtos", "id_produto")):
        assert caminhos.index(f"/crud/api/{base}/parecidos") < caminhos.index(f"/crud/api/{base}/{{{chave}}}")


def test_contrato_de_entrada_sem_campos_do_sistema():
    """RN09, RN10 e RN20: o contrato publicado (OpenAPI) não tem totais, id da nota, origem nem tipo de pessoa."""
    esquemas = _app().openapi()["components"]["schemas"]
    campos = {nome: set(esquema["properties"]) for nome, esquema in esquemas.items() if "properties" in esquema}
    assert campos["NotaEntrada"] == {"data_emissao", "vendedor", "comprador", "itens"}
    assert campos["Participante"] == {"id_participante", "nome", "documento"}
    assert campos["Item"] == {"id_produto", "produto", "quantidade", "valor_unitario"}
    assert campos["NovoProduto"] == {"nome_produto", "gtin", "unidade"}


# =====================================================================================================================
# Ciclo completo: escrita no SQLite, propagação pela integração, leitura no Elasticsearch
# =====================================================================================================================
def test_ciclo_completo_pela_integracao(cliente, banco, es):
    # CREATE: grava no SQLite; o Elasticsearch só recebe a nota depois que o consumidor aplica o evento.
    resposta = cliente.post(URL, json=_nota())
    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["id_nota"] == 1 and corpo["_id"] == "1" and "sincronização" in corpo["mensagem"]
    assert es.docs == {} and cliente.get(URL).json()["total"] == 0
    assert _situacao(cliente, 1) == "pendente"

    aplicar_eventos(banco, es)
    assert _situacao(cliente, 1) == "sincronizada"
    lista = cliente.get(URL).json()
    assert lista["total"] == 1 and lista["notas"][0]["_id"] == "1"
    detalhe = cliente.get(f"{URL}/1").json()
    assert detalhe["valor_total"] == 25.0 and detalhe["itens"][0]["valor_total"] == 25.0

    # UPDATE
    resposta = cliente.put(f"{URL}/1", json=_nota(itens=[{"id_produto": 2, "quantidade": "4", "valor_unitario": "10"}]))
    assert resposta.status_code == 200, resposta.text
    assert cliente.get(f"{URL}/1").json()["valor_total"] == 25.0          # Elasticsearch ainda na versão anterior
    assert _situacao(cliente, 1) == "pendente"
    aplicar_eventos(banco, es)
    detalhe = cliente.get(f"{URL}/1").json()
    assert detalhe["valor_total"] == 40.0 and [i["id_produto"] for i in detalhe["itens"]] == [2]

    # DELETE
    resposta = cliente.delete(f"{URL}/1")
    assert resposta.status_code == 200 and resposta.json()["id_nota"] == 1
    assert cliente.get(f"{URL}/1").status_code == 200                       # ainda no Elasticsearch
    assert _situacao(cliente, 1) == "pendente"
    aplicar_eventos(banco, es)
    assert _situacao(cliente, 1) == "sincronizada"
    assert cliente.get(f"{URL}/1").status_code == 404
    assert es.escritas == []


# =====================================================================================================================
# Consultas
# =====================================================================================================================
@pytest.fixture
def notas_indexadas(cliente, banco, es):
    """Três notas gravadas pela API e já aplicadas no Elasticsearch simulado."""
    _cadastrar(cliente, data_emissao="2024-01-10")
    _cadastrar(cliente, data_emissao="2024-02-20", comprador={"nome": "José Pereira", "documento": "987.654.321-00"})
    _cadastrar(cliente, data_emissao="2024-03-30", itens=[{"id_produto": 2, "quantidade": "1", "valor_unitario": "8"}])
    aplicar_eventos(banco, es)
    return [1, 2, 3]


def test_listagem_vem_do_elasticsearch_mais_recentes_primeiro(cliente, es, notas_indexadas):
    corpo = cliente.get(URL).json()
    assert (corpo["total"], corpo["limit"], corpo["offset"]) == (3, 20, 0)
    assert [n["_id"] for n in corpo["notas"]] == ["3", "2", "1"]
    assert [n["valor_total"] for n in corpo["notas"]] == [8.0, 25.0, 25.0]      # RN09: totais visíveis na lista
    assert es.consultas and all("origem" not in str(c) and "tipo_pessoa" not in str(c) for c in es.consultas)


def test_paginacao(cliente, notas_indexadas):
    primeira = cliente.get(URL, params={"limit": 2}).json()
    segunda = cliente.get(URL, params={"limit": 2, "offset": 2}).json()
    assert primeira["total"] == segunda["total"] == 3
    assert [n["_id"] for n in primeira["notas"]] == ["3", "2"]
    assert [n["_id"] for n in segunda["notas"]] == ["1"]
    assert cliente.get(URL, params={"limit": 2, "offset": 10}).json()["notas"] == []


@pytest.mark.parametrize("parametros, esperado", [
    ({"data_inicial": "2024-02-20", "data_final": "2024-02-20"}, ["2"]),
    ({"data_inicial": "2024-02-01"}, ["3", "2"]),
    ({"data_final": "2024-02-19"}, ["1"]),
    ({"texto": "Jose Pereira"}, ["2"]),                     # sem acento
    ({"texto": "987.654.321-00"}, ["2"]),                   # documento com máscara
    ({"texto": "98765432100"}, ["2"]),                      # documento só com dígitos
    ({"texto": "feijao"}, ["3"]),                           # nome de produto
    ({"texto": "Maria", "data_final": "2024-01-31"}, ["1"]),
])
def test_filtros_e_busca_textual(cliente, notas_indexadas, parametros, esperado):
    corpo = cliente.get(URL, params=parametros).json()
    assert [n["_id"] for n in corpo["notas"]] == esperado and corpo["total"] == len(esperado)


def test_busca_pelo_id_da_nota(cliente, es, notas_indexadas):
    """T5.3 e fluxo Alterar 1: texto só com dígitos também procura o `id_nota` (igualdade exata, pelo odm.py)."""
    corpo = cliente.get(URL, params={"texto": " 2 "}).json()
    assert [n["_id"] for n in corpo["notas"]] == ["2"]
    assert {"term": {"id_nota": {"value": "2", "boost": 1000}}} in es.consultas[-1]["query"]["bool"]["must"][0][
        "bool"]["should"]
    assert cliente.get(URL, params={"texto": "4"}).json()["total"] == 0
    # com máscara ou letras não é tratado como id
    cliente.get(URL, params={"texto": "2a"})
    assert "id_nota" not in str(es.consultas[-1])


def test_parametro_origem_nao_existe_mais(cliente, es, notas_indexadas):
    """RN20: `origem` não é mais filtro; o parâmetro é ignorado e não chega à consulta."""
    assert cliente.get(URL, params={"origem": "relacional"}).json()["total"] == 3
    assert "origem" not in str(es.consultas[-1])


@pytest.mark.parametrize("parametros", [
    {"data_inicial": "2024-05-01", "data_final": "2024-01-01"},
    {"data_inicial": "01/05/2024"},
    {"limit": 0}, {"limit": 101}, {"offset": -1},
    {"limit": 100, "offset": 9950},                          # além de 10.000 resultados do Elasticsearch
])
def test_parametros_de_listagem_invalidos(cliente, parametros):
    assert cliente.get(URL, params=parametros).status_code == 422


def test_detalhe_pelo_id(cliente, notas_indexadas):
    detalhe = cliente.get(f"{URL}/2").json()
    assert detalhe["_id"] == "2" and detalhe["id_nota"] == 2
    assert detalhe["comprador"] == {"id_participante": 3, "nome": "José Pereira", "documento": "987.654.321-00"}
    assert detalhe["valor_total"] == 25.0 and detalhe["itens"][0]["valor_total"] == 25.0
    assert "origem" not in detalhe and "tipo_pessoa" not in detalhe["vendedor"]


def test_edicao_le_do_sqlite_mesmo_antes_da_sincronizacao(cliente, es):
    id_nota = _cadastrar(cliente)
    assert cliente.get(f"{URL}/{id_nota}").status_code == 404               # ainda não chegou ao Elasticsearch
    resposta = cliente.get(f"{URL}/{id_nota}/edicao")
    assert resposta.status_code == 200
    assert resposta.json() == {
        "_id": "1", "id_nota": 1, "data_emissao": "2024-03-15", "valor_total": 25.0,
        "vendedor": {"id_participante": 1, "nome": "Mercado São João", "documento": "21.667.453/0001-46"},
        "comprador": {"id_participante": 2, "nome": "Maria do Carmo", "documento": "123.456.789-09"},
        "itens": [{"id_produto": 1, "nome_produto": "Arroz tipo 1", "gtin": "7891234567895", "unidade": "UN",
                   "quantidade": "2", "valor_unitario": "12.50", "valor_total": 25.0}],
        "situacao": "pendente"}


def test_nota_inexistente(cliente):
    assert cliente.get(f"{URL}/42").status_code == 404
    assert cliente.get(f"{URL}/nao-existe").status_code == 404
    assert cliente.get(f"{URL}/42/edicao").status_code == 404
    assert cliente.put(f"{URL}/42", json=_nota()).status_code == 404
    assert cliente.delete(f"{URL}/42").status_code == 404
    assert "42" in cliente.delete(f"{URL}/42").json()["detail"]


def test_participantes_e_produtos_por_id(cliente):
    assert cliente.get("/crud/api/participantes/1").json() == {
        "id_participante": 1, "nome": "Mercado São João", "documento": "21.667.453/0001-46"}
    assert cliente.get("/crud/api/produtos/2").json() == {
        "id_produto": 2, "nome_produto": "Feijão", "gtin": None, "unidade": "KG"}
    assert cliente.get("/crud/api/participantes/42").status_code == 404
    assert cliente.get("/crud/api/produtos/42").status_code == 404
    assert cliente.get("/crud/api/participantes/parecidos").status_code == 422      # documento obrigatório
    assert cliente.get("/crud/api/produtos/parecidos").status_code == 422           # gtin obrigatório


def test_elasticsearch_fora_do_ar(cliente, banco, integracao):
    """Leituras que dependem do Elasticsearch falham com aviso (RN14); as do SQLite continuam."""
    id_nota = _cadastrar(cliente)
    integracao.elasticsearch_fora()
    for resposta in (cliente.get(URL), cliente.get(f"{URL}/{id_nota}")):
        assert resposta.status_code == 503 and "Elasticsearch" in resposta.json()["detail"]
    assert cliente.get(f"{URL}/{id_nota}/edicao").status_code == 200
    assert cliente.get(f"{URL}/{id_nota}/situacao").status_code == 200
    assert cliente.get("/crud/api/participantes/1").status_code == 200
    # e a integração entra em falha: a escrita é recusada
    assert integracao.estado() == "falha"
    antes = _contagens(banco)
    assert cliente.post(URL, json=_nota()).status_code == 503
    assert _contagens(banco) == antes


# =====================================================================================================================
# Cadastro
# =====================================================================================================================
def test_cadastro_com_ids_existentes(cliente, banco, es):
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=_nota(itens=[{"id_produto": 1, "quantidade": "2", "valor_unitario": "12.50"},
                                                   {"id_produto": 2, "quantidade": "1.5", "valor_unitario": "8"}]))
    assert resposta.status_code == 201, resposta.text
    assert set(resposta.json()) == {"mensagem", "_id", "id_nota"}
    nota = orm.read_nota_fiscal_completa(resposta.json()["id_nota"])
    assert (nota["id_vendedor"], nota["id_comprador"]) == (1, 2)
    assert [(i["id_produto"], i["valor_total"]) for i in nota["itens"]] == [(1, 25.0), (2, 12.0)]
    assert nota["valor_total"] == 37.0
    depois = _contagens(banco)
    assert (depois["participante"], depois["produto"]) == (antes["participante"], antes["produto"])
    assert es.docs == {} and es.escritas == []                              # nada escrito no Elasticsearch


def test_ids_gerados_pelo_sqlite(cliente, banco):
    """RN10: o id vem do SQLite (sequência), não do usuário nem do Elasticsearch."""
    assert [_cadastrar(cliente) for _ in range(3)] == [1, 2, 3]
    assert cliente.delete(f"{URL}/3").status_code == 200
    assert _cadastrar(cliente) == 4                                          # AUTOINCREMENT não reutiliza
    with closing(sqlite3.connect(banco)) as conn:
        assert [r[0] for r in conn.execute("SELECT id_nota FROM nota_fiscal ORDER BY id_nota")] == [1, 2, 4]


def test_cadastro_com_novos_participantes(cliente, banco):
    resposta = cliente.post(URL, json=_nota(vendedor={"nome": "Loja Nova Ltda.", "documento": "11.222.333/0001-81"},
                                            comprador={"nome": "Cliente Novo", "documento": "529.982.247-25"}))
    assert resposta.status_code == 201, resposta.text
    nota = orm.read_nota_fiscal_completa(resposta.json()["id_nota"])
    assert (nota["id_vendedor"], nota["nome_vendedor"]) == (3, "Loja Nova Ltda.")
    assert (nota["id_comprador"], nota["documento_comprador"]) == (4, "529.982.247-25")
    assert _contar(banco, "participante") == 4 and _contar(banco, "produto") == 2


def test_cadastro_com_novos_produtos(cliente, banco):
    resposta = cliente.post(URL, json=_nota(itens=[
        {"produto": {"nome_produto": "Óleo de soja", "unidade": "UN"}, "quantidade": "2", "valor_unitario": "7.49"},
        {"id_produto": 1, "quantidade": "1", "valor_unitario": "20"}]))
    assert resposta.status_code == 201, resposta.text
    nota = orm.read_nota_fiscal_completa(resposta.json()["id_nota"])
    assert [(i["id_produto"], i["nome_produto"], i["gtin"]) for i in nota["itens"]] == [
        (1, "Arroz tipo 1", "7891234567895"), (3, "Óleo de soja", None)]
    assert nota["valor_total"] == 34.98
    assert _contar(banco, "produto") == 3 and _contar(banco, "participante") == 2


def test_cadastro_completo_do_zero(cliente, banco):
    """Fluxo Inserir 2 e CA06: tudo criado na mesma transação; 3 x 10,555 = 31,67."""
    resposta = cliente.post(URL, json=_nota_do_zero())
    assert resposta.status_code == 201, resposta.text
    edicao = cliente.get(f"{URL}/{resposta.json()['id_nota']}/edicao").json()
    assert edicao["vendedor"] == {"id_participante": 3, "nome": "Loja Nova Ltda.", "documento": "11.222.333/0001-81"}
    assert edicao["comprador"]["id_participante"] == 4
    assert edicao["itens"] == [{"id_produto": 3, "nome_produto": "Café torrado", "gtin": "7894900011517",
                                "unidade": "PCT", "quantidade": "3", "valor_unitario": "10.555", "valor_total": 31.67}]
    assert edicao["valor_total"] == 31.67
    assert _contagens(banco)["participante"] == 4 and _contagens(banco)["produto"] == 3


def test_mesmo_participante_como_vendedor_e_comprador(cliente):
    """RN01."""
    id_nota = _cadastrar(cliente, vendedor={"id_participante": 1}, comprador={"id_participante": 1})
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert nota["id_vendedor"] == nota["id_comprador"] == 1


def test_cadastro_gera_somente_eventos_da_nota_no_outbox(cliente, banco, es):
    """Os gatilhos registram a nota (e seus itens) na mesma transação; cadastros novos não geram evento próprio.

    Quantas linhas um cadastro gera no outbox é detalhe interno do orm.py (hoje a nota nasce com total 0 e o
    recálculo gera mais um `nota.atualizada`). Nenhuma regra fixa esse número: o publicador junta as linhas da
    mesma nota em UM evento (`outbox.agrupar_por_nota`). Por isso o teste confere as garantias da sincronização,
    não a sequência exata."""
    antes = _ultimo_evento(banco)
    resposta = cliente.post(URL, json=_nota_do_zero(itens=[
        {"produto": {"nome_produto": "Café torrado", "unidade": "PCT"}, "quantidade": "1", "valor_unitario": "5"},
        {"id_produto": 1, "quantidade": "1", "valor_unitario": "5"}]))
    assert resposta.status_code == 201, resposta.text
    id_nota = resposta.json()["id_nota"]

    eventos = _eventos(banco, antes)
    tipos = [tipo for tipo, _ in eventos]
    assert eventos and {aggregate for _, aggregate in eventos} == {id_nota}   # só da nota (nada de participante/produto)
    assert tipos[0] == "nota.criada" and tipos.count("nota.criada") == 1    # criada uma vez, antes de tudo
    assert set(tipos[1:]) <= {"nota.atualizada"}                             # nenhuma exclusão nem tipo estranho

    with closing(outbox.conectar(banco)) as conn:
        grupos = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))
        assert [(g["aggregate_id"], g["event_type"]) for g in grupos] == [(id_nota, "nota.criada")]
        assert grupos[0]["versao"] == _ultimo_evento(banco)                  # a versão é a da última linha
        assert outbox.contar_pendentes(conn) == 1 and outbox.situacao_da_nota(conn, id_nota) == "pendente"

    aplicar_eventos(banco, es)
    assert _situacao(cliente, id_nota) == "sincronizada"
    documento = es.docs[str(id_nota)]
    assert documento["valor_total"] == 10.0 and len(documento["itens"]) == 2   # o Elasticsearch recebe a nota completa


def test_numeros_json_viram_texto_sem_perder_casas(cliente):
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": 3, "valor_unitario": 10.555},
                                         {"id_produto": 2, "quantidade": 1e-05, "valor_unitario": 2}])
    itens = orm.read_nota_fiscal_completa(id_nota)["itens"]
    assert [(i["quantidade"], i["valor_unitario"], i["valor_total"]) for i in itens] == [
        ("3", "10.555", 31.67), ("0.00001", "2", 0.0)]


# =====================================================================================================================
# Alteração
# =====================================================================================================================
def test_alteracao_de_data_quantidade_e_valor_recalcula(cliente, banco):
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": "2", "valor_unitario": "12.50"},
                                         {"id_produto": 2, "quantidade": "1", "valor_unitario": "8"}])
    assert orm.read_nota_fiscal(id_nota)["valor_total"] == 33.0
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(
        data_emissao="2024-04-01", itens=[{"id_produto": 1, "quantidade": "3", "valor_unitario": "10.555"},
                                          {"id_produto": 2, "quantidade": "0.5", "valor_unitario": "8.01"}]))
    assert resposta.status_code == 200, resposta.text
    assert resposta.json() == {"mensagem": resposta.json()["mensagem"], "_id": str(id_nota), "id_nota": id_nota}
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert nota["data_emissao"] == "2024-04-01"
    assert [i["valor_total"] for i in nota["itens"]] == [31.67, 4.01]      # 0,5 x 8,01 = 4,005 -> 4,01
    assert nota["valor_total"] == 35.68


def test_alteracao_trocando_por_ids_existentes(cliente, banco):
    id_nota = _cadastrar(cliente)
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(vendedor={"id_participante": 2}, comprador={"id_participante": 1},
                                                          itens=[{"id_produto": 2, "quantidade": "2", "valor_unitario": "5"}]))
    assert resposta.status_code == 200, resposta.text
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert (nota["id_vendedor"], nota["id_comprador"], [i["id_produto"] for i in nota["itens"]]) == (2, 1, [2])
    assert _contar(banco, "participante") == 2 and _contar(banco, "produto") == 2


def test_alteracao_com_novos_cadastros(cliente, banco):
    """Fluxo Alterar 4: apagar o id e informar os dados cria um cadastro novo; o antigo continua cadastrado."""
    id_nota = _cadastrar(cliente)
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(
        vendedor={"nome": "Distribuidora Nova", "documento": "33.444.555/0001-66"},
        itens=[{"produto": {"nome_produto": "Açúcar", "gtin": None, "unidade": "KG"},
                "quantidade": "5", "valor_unitario": "4.39"}]))
    assert resposta.status_code == 200, resposta.text
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert (nota["id_vendedor"], nota["nome_vendedor"]) == (3, "Distribuidora Nova")
    assert [(i["id_produto"], i["nome_produto"], i["valor_total"]) for i in nota["itens"]] == [(3, "Açúcar", 21.95)]
    assert orm.read_participante(1)["nome"] == "Mercado São João" and orm.read_produto(1) is not None


def test_alteracao_remove_itens_e_mantem_produtos(cliente, banco):
    """RN06: o item que sai da nota tem o item_nota apagado; o produto continua cadastrado."""
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "10"},
                                         {"id_produto": 2, "quantidade": "1", "valor_unitario": "5"}])
    assert _contar(banco, "item_nota") == 2
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(itens=[{"id_produto": 2, "quantidade": "1", "valor_unitario": "5"}]))
    assert resposta.status_code == 200, resposta.text
    assert _contar(banco, "item_nota") == 1 and _contar(banco, "produto") == 2
    assert orm.read_nota_fiscal(id_nota)["valor_total"] == 5.0


def test_alteracao_preserva_os_cadastros(cliente, banco):
    """Fluxo Alterar 4 e 5: um id preenchido só vincula; nome, documento e GTIN não são editados pelo /crud."""
    id_nota = _cadastrar(cliente)

    def cadastros():
        with closing(sqlite3.connect(banco)) as conn:
            return (conn.execute("SELECT * FROM participante ORDER BY 1").fetchall(),
                    conn.execute("SELECT * FROM produto ORDER BY 1").fetchall())

    antes = cadastros()
    assert cliente.put(f"{URL}/{id_nota}", json=_nota(data_emissao="2024-06-01")).status_code == 200
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(vendedor={"id_participante": 1, "nome": "Outro nome"}))
    assert resposta.status_code == 422 and ("body", "vendedor") in _locs(resposta)
    assert cadastros() == antes


def test_alteracao_gera_eventos_de_sincronizacao(cliente, banco, es):
    id_nota = _cadastrar(cliente)
    aplicar_eventos(banco, es)
    assert _situacao(cliente, id_nota) == "sincronizada"
    ultimo = _ultimo_evento(banco)
    assert cliente.put(f"{URL}/{id_nota}", json=_nota(data_emissao="2024-07-07")).status_code == 200
    novos = _eventos(banco, ultimo)
    assert novos and set(novos) == {("nota.atualizada", id_nota)}
    assert _situacao(cliente, id_nota) == "pendente"
    aplicar_eventos(banco, es)
    assert cliente.get(f"{URL}/{id_nota}").json()["data_emissao"] == "2024-07-07"


def test_alteracao_invalida_preserva_os_dados(cliente, banco):
    """Tudo ou nada também na alteração: com um erro, nada muda (nem cadastro novo, nem evento)."""
    id_nota = _cadastrar(cliente)
    antes_nota, antes = orm.read_nota_fiscal_completa(id_nota), _contagens(banco)
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(
        data_emissao="2025-01-01", vendedor={"nome": "Não deve ficar", "documento": "1"},
        itens=[{"produto": {"nome_produto": "Não deve ficar", "unidade": "UN"}, "quantidade": "1", "valor_unitario": "1"},
               {"id_produto": 999, "quantidade": "1", "valor_unitario": "1"}]))
    assert resposta.status_code == 422 and _locs(resposta) == [("body", "itens", 1, "id_produto")]
    assert orm.read_nota_fiscal_completa(id_nota) == antes_nota
    assert _contagens(banco) == antes


def test_put_com_itens_vazios_recusado(cliente, banco):
    """RN03 e CA04: no /crud, excluir o último item é um PUT com `itens` vazio. Recusado; nada muda."""
    id_nota = _cadastrar(cliente)
    antes_nota, antes = orm.read_nota_fiscal_completa(id_nota), _contagens(banco)
    resposta = cliente.put(f"{URL}/{id_nota}", json=_nota(itens=[]))
    assert resposta.status_code == 422 and ("body", "itens") in _locs(resposta)
    assert orm.read_nota_fiscal_completa(id_nota) == antes_nota and _contagens(banco) == antes


# =====================================================================================================================
# Exclusão
# =====================================================================================================================
def test_exclusao_apaga_nota_e_itens_e_mantem_cadastros(cliente, banco, es):
    """RN05 e fluxo Excluir: nota e itens saem do SQLite; participantes e produtos ficam; o evento remove o documento."""
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "1"},
                                         {"id_produto": 2, "quantidade": "1", "valor_unitario": "1"}])
    outra = _cadastrar(cliente)
    aplicar_eventos(banco, es)
    ultimo = _ultimo_evento(banco)

    resposta = cliente.delete(f"{URL}/{id_nota}")
    assert resposta.status_code == 200, resposta.text
    assert resposta.json() == {"mensagem": resposta.json()["mensagem"], "_id": str(id_nota), "id_nota": id_nota}
    assert orm.read_nota_fiscal(id_nota) is None and orm.read_nota_fiscal(outra) is not None
    with closing(sqlite3.connect(banco)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM item_nota WHERE id_nota = ?", (id_nota,)).fetchone()[0] == 0
    assert _contar(banco, "participante") == 2 and _contar(banco, "produto") == 2
    novos = _eventos(banco, ultimo)
    assert novos[-1] == ("nota.excluida", id_nota) and {n[1] for n in novos} == {id_nota}
    assert str(id_nota) in es.docs                                            # removido só pela integração
    aplicar_eventos(banco, es)
    assert str(id_nota) not in es.docs and str(outra) in es.docs
    assert es.escritas == []


def test_exclusao_repetida_e_id_invalido(cliente):
    id_nota = _cadastrar(cliente)
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 200
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 404
    assert cliente.get(f"{URL}/{id_nota}/edicao").status_code == 404


# =====================================================================================================================
# Validações de entrada
# =====================================================================================================================
@pytest.mark.parametrize("nota, loc", [
    (_sem("vendedor"), ("body", "vendedor")),
    (_sem("comprador"), ("body", "comprador")),
    (_sem("itens"), ("body", "itens")),
    (_sem("data_emissao"), ("body", "data_emissao")),
    (_nota(itens=[]), ("body", "itens")),
    (_nota(vendedor={}), ("body", "vendedor")),
    (_nota(vendedor={"nome": "Só o nome"}), ("body", "vendedor")),
    (_nota(vendedor={"id_participante": 1, "nome": "X", "documento": "1"}), ("body", "vendedor")),
    # ids inválidos ou acima do maior inteiro do SQLite
    (_nota(vendedor={"id_participante": 0}), ("body", "vendedor", "id_participante")),
    (_nota(comprador={"id_participante": -3}), ("body", "comprador", "id_participante")),
    (_nota(vendedor={"id_participante": "1"}), ("body", "vendedor", "id_participante")),
    (_nota(vendedor={"id_participante": True}), ("body", "vendedor", "id_participante")),
    (_nota(vendedor={"id_participante": 1.5}), ("body", "vendedor", "id_participante")),
    (_nota(vendedor={"id_participante": ID_MAXIMO + 1}), ("body", "vendedor", "id_participante")),
    (_nota(itens=[{"id_produto": 2**70, "quantidade": "1", "valor_unitario": "1"}]), ("body", "itens", 0, "id_produto")),
    (_nota(itens=[{"id_produto": "1", "quantidade": "1", "valor_unitario": "1"}]), ("body", "itens", 0, "id_produto")),
    # quantidade, valor e data no formato errado
    (_nota(itens=[{"id_produto": 1, "quantidade": "", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": True, "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": ""}]), ("body", "itens", 0, "valor_unitario")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1"}]), ("body", "itens", 0, "valor_unitario")),
    (_nota(data_emissao="15/03/2024"), ("body", "data_emissao")),
    (_nota(data_emissao="2024-02-30"), ("body", "data_emissao")),
    (_nota(data_emissao=""), ("body", "data_emissao")),
    # campos vazios
    (_nota(vendedor={"nome": "", "documento": "123"}), ("body", "vendedor", "nome")),
    (_nota(comprador={"nome": "Fulano", "documento": ""}), ("body", "comprador", "documento")),
    (_nota(itens=[{"produto": {"nome_produto": "", "unidade": "UN"}, "quantidade": "1", "valor_unitario": "1"}]),
     ("body", "itens", 0, "produto", "nome_produto")),
    (_nota(itens=[{"produto": {"nome_produto": "Pão"}, "quantidade": "1", "valor_unitario": "1"}]),
     ("body", "itens", 0, "produto", "unidade")),
    # campos do sistema e campos que não existem mais (RN09, RN10, RN20, CA07)
    (_nota(valor_total=25.0), ("body", "valor_total")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "2", "valor_unitario": "1", "valor_total": 2}]),
     ("body", "itens", 0, "valor_total")),
    (_nota(id_nota=10), ("body", "id_nota")),
    (_nota(origem="relacional"), ("body", "origem")),
    (_nota(vendedor={"id_participante": 1, "tipo_pessoa": "PJ"}), ("body", "vendedor", "tipo_pessoa")),
    (_nota(comprador={"nome": "Fulano", "documento": "1", "tipo_pessoa": "PF"}), ("body", "comprador", "tipo_pessoa")),
    (_nota(campo_inexistente="x"), ("body", "campo_inexistente")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "1", "nome_produto": "X"}]),
     ("body", "itens", 0, "nome_produto")),
    (_nota(itens=[{"produto": {"nome_produto": "X", "unidade": "UN", "id_produto": 1}, "quantidade": "1",
                   "valor_unitario": "1"}]), ("body", "itens", 0, "produto", "id_produto")),
])
def test_entrada_recusada_pelo_contrato(cliente, banco, nota, loc):
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=nota)
    assert resposta.status_code == 422, resposta.text
    assert loc in _locs(resposta)
    assert _contagens(banco) == antes


# Formato do `campo` do ErroRegra (orm.py da entrega 2): participante = caminho do campo no corpo da requisição
# (vendedor.id_participante); produto novo = item + nome do campo, SEM o "produto" intermediário que o pydantic usa
# (ex.: ("itens", 0, "nome_produto")). Os dois identificam o item e o campo, que é o que a tela usa para marcar o erro
# (`campoDoErro` em crud.js: prefixo do participante, índice do item e último elemento). A diferença em relação ao
# caminho do pydantic está registrada como pendência do orm.py.
@pytest.mark.parametrize("nota, loc", [
    (_nota(vendedor={"id_participante": 99}), ("body", "vendedor", "id_participante")),
    (_nota(comprador={"id_participante": 99}), ("body", "comprador", "id_participante")),
    (_nota(vendedor={"id_participante": ID_MAXIMO}), ("body", "vendedor", "id_participante")),  # no limite: só não existe
    (_nota(itens=[{"id_produto": 99, "quantidade": "1", "valor_unitario": "1"}]), ("body", "itens", 0, "id_produto")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "1"},
                  {"id_produto": 1, "quantidade": "2", "valor_unitario": "1"}]), ("body", "itens", 1, "id_produto")),
    (_nota(itens=[{"quantidade": "1", "valor_unitario": "1"}]), ("body", "itens", 0, "id_produto")),
    (_nota(itens=[{"id_produto": 1, "produto": {"nome_produto": "X", "unidade": "UN"},
                   "quantidade": "1", "valor_unitario": "1"}]), ("body", "itens", 0, "id_produto")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "0", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "-2", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1,5", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "abc", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "-0.01"}]),
     ("body", "itens", 0, "valor_unitario")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "1", "valor_unitario": "R$ 5"}]), ("body", "itens", 0, "valor_unitario")),
    # obrigatórios só com espaços (RN07; sem normalização na API, RN19)
    (_nota(vendedor={"nome": "   ", "documento": "123"}), ("body", "vendedor", "nome")),
    (_nota(vendedor={"nome": "Fulano", "documento": " \t "}), ("body", "vendedor", "documento")),
    (_nota(comprador={"nome": "  ", "documento": "123"}), ("body", "comprador", "nome")),
    (_nota(itens=[{"produto": {"nome_produto": "   ", "unidade": "UN"}, "quantidade": "1", "valor_unitario": "1"}]),
     ("body", "itens", 0, "nome_produto")),
    (_nota(itens=[{"produto": {"nome_produto": "Pão", "unidade": "  "}, "quantidade": "1", "valor_unitario": "1"}]),
     ("body", "itens", 0, "unidade")),
    (_nota(itens=[{"id_produto": 1, "quantidade": "   ", "valor_unitario": "1"}]), ("body", "itens", 0, "quantidade")),
])
def test_regra_de_negocio_recusada_com_o_campo(cliente, banco, nota, loc):
    """CA02: a recusa vem do orm.py (ErroRegra) e aponta o campo exato; nada é gravado."""
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=nota)
    assert resposta.status_code == 422, resposta.text
    assert _locs(resposta) == [loc]
    assert resposta.json()["detail"][0]["type"] == "regra" and resposta.json()["detail"][0]["msg"]
    assert _contagens(banco) == antes


@pytest.mark.parametrize("caminho", ["abc", "0", "-1", "1.5", str(ID_MAXIMO + 1)])
def test_id_invalido_no_caminho(cliente, caminho):
    for resposta in (cliente.put(f"{URL}/{caminho}", json=_nota()), cliente.delete(f"{URL}/{caminho}"),
                     cliente.get(f"{URL}/{caminho}/edicao"), cliente.get(f"{URL}/{caminho}/situacao"),
                     cliente.get(f"/crud/api/participantes/{caminho}"), cliente.get(f"/crud/api/produtos/{caminho}")):
        assert resposta.status_code == 422, resposta.text


def test_id_no_limite_do_sqlite_no_caminho(cliente):
    for resposta in (cliente.put(f"{URL}/{ID_MAXIMO}", json=_nota()), cliente.delete(f"{URL}/{ID_MAXIMO}"),
                     cliente.get(f"{URL}/{ID_MAXIMO}/edicao")):
        assert resposta.status_code == 404, resposta.text


# =====================================================================================================================
# Atomicidade e integridade
# =====================================================================================================================
def test_falha_no_cadastro_do_zero_desfaz_tudo(cliente, banco):
    """CA03: id inexistente depois de cadastros novos. Nenhum participante, produto, nota ou evento sobra."""
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=_nota_do_zero(itens=[
        {"produto": {"nome_produto": "Novo", "unidade": "UN"}, "quantidade": "1", "valor_unitario": "1"},
        {"id_produto": 12345, "quantidade": "1", "valor_unitario": "1"}]))
    assert resposta.status_code == 422 and _locs(resposta) == [("body", "itens", 1, "id_produto")]
    assert "12345" in resposta.json()["detail"][0]["msg"]
    assert _contagens(banco) == antes


def test_erro_de_integridade_no_sqlite_desfaz_a_transacao(cliente, banco):
    """Falha REAL do SQLite no meio da transação (depois de gravar participantes, produto e nota, e depois de os
    gatilhos do outbox registrarem o evento): 409 e rollback integral, sem evento indevido no outbox."""
    with closing(sqlite3.connect(banco)) as conn:
        conn.execute("CREATE TRIGGER teste_recusa_item BEFORE INSERT ON item_nota "
                     "BEGIN SELECT RAISE(ABORT, 'falha simulada no item'); END")
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=_nota_do_zero())
    assert resposta.status_code == 409, resposta.text
    assert "falha simulada no item" in resposta.json()["detail"]
    assert _contagens(banco) == antes


def test_sqlite_ocupado_recusa_a_escrita_sem_gravar(cliente, banco, monkeypatch):
    """Outro processo segurando a escrita além do tempo de espera: 503, e nada é gravado."""
    monkeypatch.setattr(config, "SQLITE_TIMEOUT_S", 0.2)
    antes = _contagens(banco)
    with closing(sqlite3.connect(banco, isolation_level=None)) as bloqueio:
        bloqueio.execute("BEGIN IMMEDIATE")
        resposta = cliente.post(URL, json=_nota())
        bloqueio.execute("ROLLBACK")
    assert resposta.status_code == 503 and "SQLite" in resposta.json()["detail"]
    assert _contagens(banco) == antes


def test_banco_ausente(cliente, monkeypatch, tmp_path):
    """SQLite indisponível: 503 nas rotas que dependem dele, e nenhum arquivo é criado no lugar."""
    ausente = tmp_path / "nao_existe"
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", ausente)
    monkeypatch.setattr(orm, "DB_PATH", ausente)
    for resposta in (cliente.post(URL, json=_nota()), cliente.put(f"{URL}/1", json=_nota()),
                     cliente.delete(f"{URL}/1"), cliente.get(f"{URL}/1/edicao"), cliente.get(f"{URL}/1/situacao"),
                     cliente.get("/crud/api/participantes/1"), cliente.get("/crud/api/produtos/parecidos",
                                                                           params={"gtin": "1"})):
        assert resposta.status_code == 503, resposta.text
    assert not ausente.exists()


# =====================================================================================================================
# Cálculos (RN08)
# =====================================================================================================================
@pytest.mark.parametrize("quantidade, valor_unitario, total", [
    ("3", "10.555", 31.67),           # CA06 (com float daria 31,66)
    ("1", "0.005", 0.01),             # meio centavo arredonda para cima
    ("1", "0.004", 0.0),
    ("2.5", "4.10", 10.25),
    ("0.333", "3", 1.0),              # 0,999 -> 1,00
    ("1", "0", 0.0),                  # valor unitário zero é permitido (RN07)
    ("1000000", "99999.99", 99999990000.0),
])
def test_total_do_item_com_arredondamento_comercial(cliente, quantidade, valor_unitario, total):
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": quantidade, "valor_unitario": valor_unitario}])
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert nota["itens"][0]["valor_total"] == total and nota["valor_total"] == total
    assert (nota["itens"][0]["quantidade"], nota["itens"][0]["valor_unitario"]) == (quantidade, valor_unitario)


def test_total_da_nota_e_a_soma_dos_itens_arredondados(cliente):
    """Cada item é arredondado antes da soma: 31,665 -> 31,67 e 0,125 -> 0,13; nota = 31,80."""
    id_nota = _cadastrar(cliente, itens=[{"id_produto": 1, "quantidade": "3", "valor_unitario": "10.555"},
                                         {"id_produto": 2, "quantidade": "0.5", "valor_unitario": "0.25"}])
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert [i["valor_total"] for i in nota["itens"]] == [31.67, 0.13]
    assert nota["valor_total"] == 31.8


# =====================================================================================================================
# RN19 e CA12: textos gravados como digitados
# =====================================================================================================================
def test_textos_gravados_como_digitados(cliente, banco, es):
    """Acentos, máscaras e espaços (nas pontas e repetidos) chegam ao SQLite e ao documento do Elasticsearch sem
    alteração; a busca sem acento encontra a nota."""
    vendedor = {"nome": "  José  da Conceição Ltda. ", "documento": " 21.667.453/0001-46 "}
    comprador = {"nome": "Ângela Müller", "documento": "529.982.247-25"}
    produto = {"nome_produto": "  Café  torrado – 500 g ", "gtin": " 789-1234-567895 ", "unidade": " pct "}
    resposta = cliente.post(URL, json=_nota(vendedor=vendedor, comprador=comprador,
                                            itens=[{"produto": produto, "quantidade": "1", "valor_unitario": "9.90"}]))
    assert resposta.status_code == 201, resposta.text
    id_nota = resposta.json()["id_nota"]
    with closing(sqlite3.connect(banco)) as conn:
        assert conn.execute("SELECT nome, documento FROM participante WHERE id_participante > 2 "
                            "ORDER BY id_participante").fetchall() == [tuple(vendedor.values()), tuple(comprador.values())]
        assert conn.execute("SELECT nome_produto, gtin, unidade FROM produto WHERE id_produto = 3").fetchone() == tuple(
            produto.values())
    edicao = cliente.get(f"{URL}/{id_nota}/edicao").json()
    assert {k: edicao["vendedor"][k] for k in vendedor} == vendedor
    assert {k: edicao["itens"][0][k] for k in produto} == produto

    aplicar_eventos(banco, es)
    documento = cliente.get(f"{URL}/{id_nota}").json()
    assert {k: documento["vendedor"][k] for k in vendedor} == vendedor
    assert {k: documento["comprador"][k] for k in comprador} == comprador
    assert {k: documento["itens"][0][k] for k in produto} == produto
    assert [n["_id"] for n in cliente.get(URL, params={"texto": "angela muller"}).json()["notas"]] == [str(id_nota)]


@pytest.mark.parametrize("gtin", [None, "", "   "])
def test_gtin_opcional(cliente, banco, gtin):
    """RN07: GTIN é opcional. Vazio ou só com espaços significa "não informado" e é gravado como NULL.
    PENDÊNCIA EXTERNA (orm.py, integrante 4): na entrega 2, `_novo_produto` deixou de converter o GTIN em branco
    para NULL e grava "" ou "   " como veio. Os casos "" e "   " falham até isso ser alinhado."""
    produto = {"nome_produto": "Sem código", "unidade": "UN"}
    if gtin is not None:
        produto["gtin"] = gtin
    _cadastrar(cliente, itens=[{"produto": produto, "quantidade": "1", "valor_unitario": "1"}])
    with closing(sqlite3.connect(banco)) as conn:
        assert conn.execute("SELECT gtin FROM produto WHERE nome_produto = 'Sem código'").fetchall() == [(None,)]


def test_parecidos_comparam_so_os_digitos(cliente, banco):
    """Fluxo Inserir 3: documento e GTIN comparados só pelos dígitos, sem alterar o que está gravado."""
    for documento in ("21667453000146", "21.667.453/0001-46", " 21 667 453 / 0001-46 "):
        achados = cliente.get("/crud/api/participantes/parecidos", params={"documento": documento}).json()
        assert [(p["id_participante"], p["documento"]) for p in achados] == [(1, "21.667.453/0001-46")]
    for gtin in ("7891234567895", "789.1234.56789-5", " 789 1234 567895 "):
        achados = cliente.get("/crud/api/produtos/parecidos", params={"gtin": gtin}).json()
        assert [(p["id_produto"], p["gtin"]) for p in achados] == [(1, "7891234567895")]
    assert cliente.get("/crud/api/participantes/parecidos", params={"documento": "abc"}).json() == []
    assert cliente.get("/crud/api/produtos/parecidos", params={"gtin": "000"}).json() == []
    with closing(sqlite3.connect(banco)) as conn:
        assert conn.execute("SELECT documento FROM participante WHERE id_participante = 1").fetchone() == (
            "21.667.453/0001-46",)
        assert conn.execute("SELECT gtin FROM produto WHERE id_produto = 1").fetchone() == ("7891234567895",)


def test_documento_repetido_pode_virar_cadastro_novo(cliente, banco):
    """Fluxo Inserir 3: diante de um documento igual, o usuário pode escolher criar outro cadastro."""
    _cadastrar(cliente, vendedor={"nome": "Mercado São João (filial)", "documento": "21667453000146"})
    achados = cliente.get("/crud/api/participantes/parecidos", params={"documento": "21.667.453/0001-46"}).json()
    assert [p["id_participante"] for p in achados] == [1, 3]


# =====================================================================================================================
# Estado da integração (RN13, RN14, RN16, RN26, CA09, CA10)
# =====================================================================================================================
def _tentar_escritas(cliente, id_nota):
    return [cliente.post(URL, json=_nota()),
            cliente.put(f"{URL}/{id_nota}", json=_nota(data_emissao="2025-01-01")),
            cliente.delete(f"{URL}/{id_nota}")]


@pytest.mark.parametrize("colocar_no_estado, estado, mensagem", [
    ("desativada", "desativada", "desativada"),
    ("reativada", "sincronizando", "sincronizando"),
    ("carga_em_massa", "sincronizando", "sincronizando"),
    ("rabbitmq_fora", "falha", "falha"),
    ("consumidor_fora", "falha", "falha"),
])
def test_escrita_bloqueada_fora_do_estado_ativa(cliente, banco, integracao, colocar_no_estado, estado, mensagem):
    id_nota = _cadastrar(cliente)
    getattr(integracao, colocar_no_estado)()
    assert integracao.estado() == estado
    antes_nota, antes = orm.read_nota_fiscal_completa(id_nota), _contagens(banco)
    for resposta in _tentar_escritas(cliente, id_nota):
        assert resposta.status_code == 503, resposta.text
        assert resposta.json()["detail"] == api_rest.MENSAGENS_SEM_ESCRITA[mensagem]
    assert orm.read_nota_fiscal_completa(id_nota) == antes_nota and _contagens(banco) == antes
    # as consultas continuam (o Elasticsearch está no ar nesses estados)
    assert cliente.get(URL).status_code == 200
    assert cliente.get(f"{URL}/{id_nota}/edicao").status_code == 200
    assert cliente.get(f"{URL}/{id_nota}/situacao").status_code == 200
    assert cliente.get("/crud/api/participantes/parecidos", params={"documento": "1"}).status_code == 200


def test_entrada_invalida_continua_422_com_a_escrita_bloqueada(cliente, integracao):
    """A validação do contrato vem antes do estado: o usuário vê o erro do campo mesmo em somente leitura."""
    integracao.desativada()
    assert cliente.post(URL, json=_nota(valor_total=1)).status_code == 422
    assert cliente.post(URL, json=_nota()).status_code == 503


def test_escrita_liberada_so_depois_da_reativacao(cliente, banco, es, integracao):
    """CA10 (parte da API): alteração no desktop com a integração desativada; ao reativar, o /crud só grava depois
    que as diferenças chegam ao Elasticsearch e o banco é marcado como consistente."""
    id_nota = _cadastrar(cliente)
    aplicar_eventos(banco, es)
    integracao.desativada()
    orm.update_nota_fiscal(id_nota, data_emissao="2024-12-24")                 # desktop grava no SQLite (RN14)
    assert _situacao(cliente, id_nota) == "pendente"

    integracao.reativada()
    assert cliente.post(URL, json=_nota()).status_code == 503
    aplicar_eventos(banco, es)
    assert cliente.post(URL, json=_nota()).status_code == 503                 # ainda não marcado como consistente
    integracao.sincronizada()
    assert integracao.estado() == "ativa"
    assert cliente.post(URL, json=_nota()).status_code == 201
    assert cliente.get(f"{URL}/{id_nota}").json()["data_emissao"] == "2024-12-24"


def test_escrita_liberada_ao_fim_da_carga_em_massa(cliente, integracao):
    integracao.carga_em_massa()
    assert cliente.post(URL, json=_nota()).status_code == 503
    integracao.sincronizada()
    assert cliente.post(URL, json=_nota()).status_code == 201


def test_falha_ao_consultar_o_estado_bloqueia_a_escrita(cliente, banco, monkeypatch):
    def estado_indisponivel(*_, **__):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(controle, "situacao", estado_indisponivel)
    antes = _contagens(banco)
    resposta = cliente.post(URL, json=_nota())
    assert resposta.status_code == 503 and resposta.json()["detail"] == api_rest.MENSAGENS_SEM_ESCRITA["falha"]
    assert _contagens(banco) == antes


# =====================================================================================================================
# Situação da sincronização (/situacao)
# =====================================================================================================================
def test_situacao_pendente_sincronizada_e_falha(cliente, banco, es):
    primeira, segunda = _cadastrar(cliente), _cadastrar(cliente)
    assert (_situacao(cliente, primeira), _situacao(cliente, segunda)) == ("pendente", "pendente")
    aplicar_eventos(banco, es, falhar={segunda})
    assert cliente.get(f"{URL}/{primeira}/situacao").json() == {"id_nota": primeira, "situacao": "sincronizada"}
    assert cliente.get(f"{URL}/{segunda}/situacao").json() == {"id_nota": segunda, "situacao": "falha"}
    assert cliente.get(f"{URL}/{segunda}/edicao").json()["situacao"] == "falha"
    assert str(segunda) not in es.docs                                     # a gravação vale; o envio falhou (RN15)
    # uma nova alteração depois da falha volta a ficar pendente; aplicada, encerra também a falha antiga
    assert cliente.put(f"{URL}/{segunda}", json=_nota(data_emissao="2024-08-08")).status_code == 200
    assert _situacao(cliente, segunda) == "pendente"
    aplicar_eventos(banco, es)
    assert _situacao(cliente, segunda) == "sincronizada" and str(segunda) in es.docs


def test_situacao_depois_da_exclusao(cliente, banco, es):
    """A tela acompanha a exclusão pelo /situacao: a rota não exige que a nota ainda exista no SQLite."""
    id_nota = _cadastrar(cliente)
    aplicar_eventos(banco, es)
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 200
    assert _situacao(cliente, id_nota) == "pendente"
    aplicar_eventos(banco, es)
    assert _situacao(cliente, id_nota) == "sincronizada" and cliente.get(f"{URL}/{id_nota}").status_code == 404


def test_situacao_fecha_a_conexao_a_cada_consulta(cliente, monkeypatch):
    """A tela consulta a situação repetidamente: nenhuma conexão com o SQLite pode ficar aberta."""
    abertas, original = [], outbox.conectar

    def rastrear(*args, **kwargs):
        conexao = original(*args, **kwargs)
        abertas.append(conexao)
        return conexao

    monkeypatch.setattr(outbox, "conectar", rastrear)
    for _ in range(5):
        cliente.get(f"{URL}/1/situacao")
    assert len(abertas) == 5
    for conexao in abertas:
        with pytest.raises(sqlite3.ProgrammingError):
            conexao.execute("SELECT 1")
