"""
Integrante 5: testes da API REST /crud/api/notas e da página /crud.

    python -m pytest tests/test_api_rest.py -v

Contrato testado: a ESCRITA vai para o SQLite (que gera os ids) e só com a integração ativa;
a LEITURA de listagem/detalhe vem do Elasticsearch (aqui simulado); o formulário de alteração
vem do SQLite; totais são calculados e enviá-los é erro 422. Não precisa de Elasticsearch nem
de RabbitMQ: o estado da integração e o ODM são simulados.
"""
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from elasticsearch import ConnectionError as ESConnectionError
from fastapi.testclient import TestClient

from src import config
from src.aplicacao.servidor import app
from src.integracao import controle
from src.persistencia import odm, orm

URL = "/crud/api/notas"
SCHEMA = Path(__file__).with_name("schema_teste.sql")


@pytest.fixture
def banco(tmp_path, monkeypatch):
    caminho = tmp_path / "api.sqlite"
    with closing(sqlite3.connect(caminho)) as conn:
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    controle.preparar_banco(caminho)               # triggers do outbox + tabelas de controle
    monkeypatch.setattr(orm, "DB_PATH", caminho)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", caminho)
    return caminho


@pytest.fixture
def estado(monkeypatch):
    """Controla o estado da integração: estado['valor'] = 'ativa' | 'desativada' | 'falha' | ..."""
    dados = {"valor": "ativa"}

    def situacao():
        return {"estado": dados["valor"], "pode_escrever": dados["valor"] == "ativa",
                "componentes": {}, "pendencias": 0, "falhas": 0}

    monkeypatch.setattr(controle, "situacao", situacao)
    return dados


@pytest.fixture
def cliente(banco, estado):
    return TestClient(app)


def contar(banco, tabela):
    with closing(sqlite3.connect(banco)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _nota(**alteracoes) -> dict:
    nota = {
        "data_emissao": "2024-03-15",
        "vendedor": {"nome": "Mercado São João", "documento": "21.667.453/0001-46"},
        "comprador": {"nome": "Maria do Carmo", "documento": "123.456.789-09"},
        "itens": [{"produto": {"nome_produto": "Arroz tipo 1", "gtin": "7891234567895", "unidade": "UN"},
                   "quantidade": 2, "valor_unitario": 12.5}],
    }
    nota.update(alteracoes)
    return nota


# ---------------------------------------------------------------- página
def test_pagina_crud_e_estaticos(cliente):
    r = cliente.get("/crud")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "/crud/static/crud.js" in r.text
    assert cliente.get("/crud/static/crud.js").status_code == 200
    assert cliente.get("/crud/static/crud.css").status_code == 200


# ---------------------------------------------------------------- escrita (SQLite)
def test_criar_grava_no_sqlite_devolve_ids_e_calcula_totais(cliente, banco):
    r = cliente.post(URL, json=_nota())
    assert r.status_code == 201, r.text
    id_nota = r.json()["id_nota"]
    assert r.json()["_id"] == str(id_nota)
    assert (contar(banco, "participante"), contar(banco, "produto"), contar(banco, "item_nota")) == (2, 1, 1)

    nota = orm.read_nota_fiscal_completa(id_nota)
    assert nota["valor_total"] == 25.0 and nota["itens"][0]["valor_total"] == 25.0   # 2 × 12,50


def test_criar_com_ids_existentes(cliente, banco):
    v = orm.create_participante("V", "1")
    c = orm.create_participante("C", "2")
    p = orm.create_produto("P", None, "UN")
    corpo = {"data_emissao": "2024-01-01", "vendedor": {"id_participante": v},
             "comprador": {"id_participante": c},
             "itens": [{"id_produto": p, "quantidade": "3", "valor_unitario": "1.10"}]}
    r = cliente.post(URL, json=corpo)
    assert r.status_code == 201, r.text
    assert orm.read_nota_fiscal(r.json()["id_nota"])["valor_total"] == 3.3
    assert (contar(banco, "participante"), contar(banco, "produto")) == (2, 1)      # nada duplicado


def test_vendedor_pode_ser_o_mesmo_que_o_comprador(cliente):
    v = orm.create_participante("V", "1")
    p = orm.create_produto("P", None, "UN")
    corpo = {"data_emissao": "2024-01-01", "vendedor": {"id_participante": v},
             "comprador": {"id_participante": v},
             "itens": [{"id_produto": p, "quantidade": "1", "valor_unitario": "1"}]}
    assert cliente.post(URL, json=corpo).status_code == 201


def test_alterar_substitui_itens_e_recalcula(cliente):
    id_nota = cliente.post(URL, json=_nota()).json()["id_nota"]
    edicao = cliente.get(f"{URL}/{id_nota}/edicao").json()
    corpo = {"data_emissao": "2024-04-01",
             "vendedor": {"id_participante": edicao["vendedor"]["id_participante"]},
             "comprador": {"id_participante": edicao["comprador"]["id_participante"]},
             "itens": [{"produto": {"nome_produto": "Feijão", "unidade": "KG"},
                        "quantidade": "4", "valor_unitario": "10"}]}
    r = cliente.put(f"{URL}/{id_nota}", json=corpo)
    assert r.status_code == 200, r.text
    nota = orm.read_nota_fiscal_completa(id_nota)
    assert nota["valor_total"] == 40.0 and [i["nome_produto"] for i in nota["itens"]] == ["Feijão"]
    assert nota["data_emissao"] == "2024-04-01"


def test_excluir_apaga_nota_e_itens_mas_nao_cadastros(cliente, banco):
    id_nota = cliente.post(URL, json=_nota()).json()["id_nota"]
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 200
    assert (contar(banco, "nota_fiscal"), contar(banco, "item_nota")) == (0, 0)
    assert (contar(banco, "participante"), contar(banco, "produto")) == (2, 1)
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 404


def test_alterar_ou_excluir_inexistente_retorna_404(cliente):
    assert cliente.put(f"{URL}/999", json=_nota()).status_code == 404
    assert cliente.delete(f"{URL}/999").status_code == 404
    assert cliente.get(f"{URL}/999/edicao").status_code == 404


def test_a_escrita_gera_eventos_no_outbox_e_a_situacao_fica_pendente(cliente):
    id_nota = cliente.post(URL, json=_nota()).json()["id_nota"]
    assert cliente.get(f"{URL}/{id_nota}/situacao").json()["situacao"] == "pendente"
    assert cliente.get(f"{URL}/{id_nota}/edicao").json()["situacao"] == "pendente"


def test_api_nunca_escreve_no_elastic(cliente, monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("a API não pode escrever no Elasticsearch")

    for nome in ("create_nota_doc", "update_nota_doc", "delete_nota_doc", "create_notas_doc_em_lote"):
        monkeypatch.setattr(odm, nome, proibido)
    id_nota = cliente.post(URL, json=_nota()).json()["id_nota"]
    assert cliente.put(f"{URL}/{id_nota}", json=_nota()).status_code == 200
    assert cliente.delete(f"{URL}/{id_nota}").status_code == 200


# ---------------------------------------------------------------- integração desligada: somente leitura
@pytest.mark.parametrize("valor", ["desativada", "falha", "sincronizando"])
def test_sem_integracao_ativa_a_escrita_e_bloqueada(cliente, estado, banco, valor):
    estado["valor"] = valor
    assert cliente.post(URL, json=_nota()).status_code == 503
    assert cliente.put(f"{URL}/1", json=_nota()).status_code == 503
    assert cliente.delete(f"{URL}/1").status_code == 503
    assert contar(banco, "nota_fiscal") == 0


def test_sem_integracao_a_leitura_do_sqlite_continua(cliente, estado):
    id_nota = cliente.post(URL, json=_nota()).json()["id_nota"]
    estado["valor"] = "desativada"
    assert cliente.get(f"{URL}/{id_nota}/edicao").status_code == 200


# ---------------------------------------------------------------- validação
@pytest.mark.parametrize("nota", [
    _nota(data_emissao="15/03/2024"),
    _nota(valor_total=25.0),                                                    # total é do sistema
    _nota(id_nota=5),
    _nota(vendedor={"nome": "", "documento": "123"}),
    _nota(vendedor={"id_participante": 1, "nome": "X", "documento": "1"}),      # id E dados
    _nota(comprador={"nome": "Sem documento"}),
    _nota(itens=[]),                                                            # sem itens
    _nota(itens=[{"id_produto": 1, "quantidade": 1, "valor_unitario": 1, "valor_total": 1}]),
    _nota(itens=[{"quantidade": 1, "valor_unitario": 1}]),                      # sem produto
    _nota(campo_inexistente="x"),
])
def test_entrada_invalida_retorna_422(cliente, banco, nota):
    assert cliente.post(URL, json=nota).status_code == 422
    assert contar(banco, "nota_fiscal") == 0


@pytest.mark.parametrize(("quantidade", "valor"), [("0", "1"), ("-1", "1"), ("abc", "1"), ("1", "-3")])
def test_quantidade_e_valor_invalidos_retornam_422_com_o_campo(cliente, banco, quantidade, valor):
    item = {"produto": {"nome_produto": "P", "unidade": "UN"}, "quantidade": quantidade, "valor_unitario": valor}
    r = cliente.post(URL, json=_nota(itens=[item]))
    assert r.status_code == 422
    assert contar(banco, "nota_fiscal") == 0 and contar(banco, "produto") == 0     # tudo-ou-nada


def test_produto_repetido_na_nota_retorna_422(cliente):
    p = orm.create_produto("P", None, "UN")
    item = {"id_produto": p, "quantidade": "1", "valor_unitario": "1"}
    assert cliente.post(URL, json=_nota(itens=[item, item])).status_code == 422


def test_participante_ou_produto_inexistente_retorna_422(cliente):
    item = {"id_produto": 999, "quantidade": "1", "valor_unitario": "1"}
    assert cliente.post(URL, json=_nota(itens=[item])).status_code == 422
    assert cliente.post(URL, json=_nota(vendedor={"id_participante": 999})).status_code == 422


# ---------------------------------------------------------------- cadastros e parecidos
def test_consulta_de_participante_e_produto(cliente):
    v = orm.create_participante("Ana", "111.222.333-44")
    p = orm.create_produto("Café", "7891000100103", "UN")
    assert cliente.get(f"/crud/api/participantes/{v}").json()["nome"] == "Ana"
    assert cliente.get(f"/crud/api/produtos/{p}").json()["gtin"] == "7891000100103"
    assert cliente.get("/crud/api/participantes/999").status_code == 404
    assert cliente.get("/crud/api/produtos/999").status_code == 404


def test_parecidos_avisam_sem_bloquear(cliente):
    orm.create_participante("Ana", "111.222.333-44")
    orm.create_produto("Café", "7891000100103", "UN")
    r = cliente.get("/crud/api/participantes/parecidos", params={"documento": "11122233344"})
    assert [p["nome"] for p in r.json()["parecidos"]] == ["Ana"]
    r = cliente.get("/crud/api/produtos/parecidos", params={"gtin": "7891000100103"})
    assert [p["nome_produto"] for p in r.json()["parecidos"]] == ["Café"]
    assert cliente.get("/crud/api/produtos/parecidos", params={"gtin": "0"}).json() == {"parecidos": []}
    # criar mesmo com documento parecido continua permitido
    assert cliente.post(URL, json=_nota(vendedor={"nome": "Outra Ana", "documento": "111.222.333-44"})).status_code == 201


# ---------------------------------------------------------------- leitura (Elasticsearch simulado)
def test_listagem_e_detalhe_vem_do_elastic(cliente, monkeypatch):
    capturado = {}

    def contar_docs(filtros):
        capturado["filtros"] = filtros
        return 1

    monkeypatch.setattr(odm, "count_notas_doc", contar_docs)
    monkeypatch.setattr(odm, "read_notas_doc", lambda f, limit, offset: [{"_id": "5", "id_nota": 5}])
    monkeypatch.setattr(odm, "read_nota_doc", lambda i: {"_id": "5", "id_nota": 5} if str(i) == "5" else None)
    r = cliente.get(URL, params={"texto": " 5 ", "limit": 10, "data_inicial": "2024-01-01"})
    assert r.json()["total"] == 1 and r.json()["notas"][0]["_id"] == "5"
    assert capturado["filtros"]["texto"] == "5" and capturado["filtros"]["data_inicial"] == "2024-01-01"
    assert cliente.get(f"{URL}/5").status_code == 200
    assert cliente.get(f"{URL}/6").status_code == 404


def test_parametros_de_listagem_invalidos(cliente):
    assert cliente.get(URL, params={"data_inicial": "2024-05-01", "data_final": "2024-01-01"}).status_code == 422
    assert cliente.get(URL, params={"limit": 0}).status_code == 422
    assert cliente.get(URL, params={"limit": 100, "offset": 9950}).status_code == 422


def test_elastic_indisponivel_afeta_so_a_leitura(cliente, monkeypatch):
    def fora_do_ar(*args, **kwargs):
        raise ESConnectionError("sem conexão")

    for nome in ("read_notas_doc", "count_notas_doc", "read_nota_doc"):
        monkeypatch.setattr(odm, nome, fora_do_ar)
    assert cliente.get(URL).status_code == 503
    assert cliente.get(f"{URL}/1").status_code == 503
    assert cliente.post(URL, json=_nota()).status_code == 201          # SQLite segue gravando
