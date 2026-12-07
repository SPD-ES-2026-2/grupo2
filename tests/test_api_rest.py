"""
Integrante 5: testes da API REST /crud/api/notas e da página /crud.

Execute na raiz do projeto, com o Elasticsearch ativo (infra/iniciar.bat ou infra/iniciar.sh):
    python -m pytest tests/test_api_rest.py -v

Isolamento: os testes NUNCA usam o índice real (config.ES_INDEX). Cada teste troca o índice por um
índice temporário exclusivo, que é apagado ao final. Sem Elasticsearch, os testes de integração são
pulados e só rodam os que simulam a indisponibilidade do serviço.
"""
import uuid

import pytest
from elasticsearch import ConnectionError as ESConnectionError
from fastapi.testclient import TestClient

from src import config
from src.aplicacao.servidor import app
from src.persistencia import odm

# [E2 T5.4 · REF-A tests/test_api_rest.py] Estes testes dependem de um Elasticsearch REAL (sem ele os 4 testes de integração desta suíte são PULADOS; os outros 44 pulados estão em test_persistencia.py e também pedem Elasticsearch real; 3 em test_desktop_mvc.py pedem tela). Com o /crud escrevendo no SQLite,
# o REF-A reescreve o arquivo para rodar SEM Elasticsearch: SQLite temporário (monkeypatch de `orm.DB_PATH` e `config.DB_RELACIONAL_PATH`), `odm` simulado, e `controle.situacao`
# simulada para `ativa`/`desativada`. Casos obrigatórios: valor_total enviado = 422; nota sem item = 422; id inexistente = 422 com `loc`; fora do estado `ativa` = 503 em POST/PUT/DELETE;
# os ids saem do SQLite (resposta traz `id_nota`); `/edicao` lê do SQLite; `/parecidos` declarado antes de `/{id}`.
URL = "/crud/api/notas"


# [E2 T5.4] Este payload (com `valor_total`, `tipo_pessoa`, nome/documento do produto no item) vira recusa por `extra="forbid"`: reescreva com `{"vendedor": {"id_participante": N}, ...,
# "itens": [{"id_produto": N, "quantidade": "2", "valor_unitario": "12.50"}]}` e um segundo exemplo no modo "do zero".
def _nota(**alteracoes) -> dict:
    nota = {
        "data_emissao": "2024-03-15",
        "valor_total": 25.0,
        "vendedor": {"nome": "Mercado São João", "documento": "21.667.453/0001-46", "tipo_pessoa": "PJ"},
        "comprador": {"nome": "Maria do Carmo", "documento": "123.456.789-09", "tipo_pessoa": "PF"},
        "itens": [{"nome_produto": "Arroz tipo 1", "gtin": "7891234567895", "unidade": "UN",
                   "quantidade": 2, "valor_unitario": 12.5}],
    }
    nota.update(alteracoes)
    return nota


def _elastic_ativo() -> bool:
    try:
        return bool(odm.get_client().ping())
    except Exception:
        return False


@pytest.fixture
def cliente():
    return TestClient(app)


@pytest.fixture
def indice_temporario(monkeypatch):
    """Aponta o odm para um índice descartável e o apaga ao final (dados reais intocados)."""
    if not _elastic_ativo():
        pytest.skip("Elasticsearch indisponível em " + config.ES_URL)
    nome = f"notas_teste_api_rest_{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(config, "ES_INDEX", nome)
    yield nome
    odm.get_client().indices.delete(index=nome, ignore_unavailable=True)
    odm._indices_verificados.discard(nome)


# ---------------------------------------------------------------- página
def test_pagina_crud_e_estaticos(cliente):
    r = cliente.get("/crud")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "/crud/static/crud.js" in r.text
    assert cliente.get("/crud/static/crud.js").status_code == 200
    assert cliente.get("/crud/static/crud.css").status_code == 200


# ---------------------------------------------------------------- ciclo completo
def test_ciclo_completo_crud(cliente, indice_temporario):
    # CREATE
    r = cliente.post(URL, json=_nota())
    assert r.status_code == 201, r.text
    id_doc = r.json()["_id"]

    # READ (um)
    r = cliente.get(f"{URL}/{id_doc}")
    assert r.status_code == 200
    nota = r.json()
    assert nota["origem"] == "elastico" and nota["id_nota"] is None
    assert nota["itens"][0]["valor_total"] == 25.0          # calculado: 2 x 12,50
    assert nota["vendedor"]["nome"] == "Mercado São João"

    # READ (lista)
    r = cliente.get(URL)
    assert r.status_code == 200
    assert r.json()["total"] == 1 and r.json()["notas"][0]["_id"] == id_doc

    # UPDATE
    nova = _nota(valor_total=40.0, itens=[{"nome_produto": "Feijão", "unidade": "KG",
                                            "quantidade": 4, "valor_unitario": 10}])
    r = cliente.put(f"{URL}/{id_doc}", json=nova)
    assert r.status_code == 200, r.text
    nota = cliente.get(f"{URL}/{id_doc}").json()
    assert nota["valor_total"] == 40.0
    assert [i["nome_produto"] for i in nota["itens"]] == ["Feijão"]   # lista substituída
    assert nota["origem"] == "elastico"                                # origem preservada

    # DELETE
    r = cliente.delete(f"{URL}/{id_doc}")
    assert r.status_code == 200
    assert cliente.get(f"{URL}/{id_doc}").status_code == 404


def test_editar_nota_vinda_do_relacional_preserva_vinculos(cliente, indice_temporario):
    # Simula uma nota da carga inicial: _id = id_nota e ids do relacional como inteiros.
    carga = _nota(id_nota=123, origem="relacional")
    carga["vendedor"]["id_participante"] = 7
    carga["itens"][0]["id_produto"] = 208
    odm.create_nota_doc(carga, refresh=True)

    editada = cliente.get(f"{URL}/123").json()
    corpo = {k: editada[k] for k in ("data_emissao", "valor_total", "vendedor", "comprador", "itens")}
    corpo["valor_total"] = 99.9
    assert cliente.put(f"{URL}/123", json=corpo).status_code == 200

    nota = cliente.get(f"{URL}/123").json()
    assert nota["valor_total"] == 99.9
    assert (nota["id_nota"], nota["origem"]) == (123, "relacional")   # não editáveis, preservados
    assert nota["vendedor"]["id_participante"] == 7                    # tipo original mantido
    assert nota["itens"][0]["id_produto"] == 208


# ---------------------------------------------------------------- filtros e paginação
def test_listagem_com_filtros_e_paginacao(cliente, indice_temporario):
    cliente.post(URL, json=_nota(data_emissao="2024-01-10"))
    cliente.post(URL, json=_nota(data_emissao="2024-02-20",
                                 comprador={"nome": "José Pereira", "documento": "98765432100"}))
    cliente.post(URL, json=_nota(data_emissao="2024-03-30"))

    r = cliente.get(URL, params={"limit": 2})
    corpo = r.json()
    assert corpo["total"] == 3 and len(corpo["notas"]) == 2
    assert corpo["notas"][0]["data_emissao"] == "2024-03-30"          # mais recente primeiro

    assert len(cliente.get(URL, params={"limit": 2, "offset": 2}).json()["notas"]) == 1
    assert cliente.get(URL, params={"data_inicial": "2024-02-20", "data_final": "2024-02-20"}).json()["total"] == 1
    assert cliente.get(URL, params={"texto": "Jose Pereira"}).json()["total"] == 1   # sem acento
    assert cliente.get(URL, params={"texto": "987.654.321-00"}).json()["total"] == 1 # documento com máscara
    assert cliente.get(URL, params={"origem": "relacional"}).json()["total"] == 0


# ---------------------------------------------------------------- erros
def test_inexistente_retorna_404(cliente, indice_temporario):
    assert cliente.get(f"{URL}/nao-existe").status_code == 404
    assert cliente.put(f"{URL}/nao-existe", json=_nota()).status_code == 404
    assert cliente.delete(f"{URL}/nao-existe").status_code == 404


@pytest.mark.parametrize("nota", [
    _nota(data_emissao="15/03/2024"),                                   # data fora do formato
    _nota(valor_total=-1),                                              # valor negativo
    _nota(vendedor={"nome": "", "documento": "123"}),                   # nome vazio
    _nota(comprador={"nome": "Sem documento"}),                         # documento ausente
    _nota(itens=[{"unidade": "UN", "quantidade": 0, "valor_unitario": 1}]),  # quantidade <= 0
    _nota(campo_inexistente="x"),                                       # fora do mapping
    _nota(origem="relacional"),                                         # campo controlado pelo sistema
])
def test_entrada_invalida_retorna_422(cliente, nota):
    assert cliente.post(URL, json=nota).status_code == 422


def test_parametros_de_listagem_invalidos(cliente):
    assert cliente.get(URL, params={"data_inicial": "2024-05-01", "data_final": "2024-01-01"}).status_code == 422
    assert cliente.get(URL, params={"limit": 0}).status_code == 422
    assert cliente.get(URL, params={"limit": 100, "offset": 9950}).status_code == 422
    assert cliente.get(URL, params={"origem": "outra"}).status_code == 422


def test_elastic_indisponivel_retorna_503(cliente, monkeypatch):
    def fora_do_ar(*args, **kwargs):
        raise ESConnectionError("sem conexão")

    for nome in ("read_notas_doc", "count_notas_doc", "read_nota_doc", "create_nota_doc",
                 "update_nota_doc", "delete_nota_doc"):
        monkeypatch.setattr(odm, nome, fora_do_ar)
    assert cliente.get(URL).status_code == 503
    assert cliente.get(f"{URL}/1").status_code == 503
    assert cliente.post(URL, json=_nota()).status_code == 503
    assert cliente.put(f"{URL}/1", json=_nota()).status_code == 503
    assert cliente.delete(f"{URL}/1").status_code == 503
