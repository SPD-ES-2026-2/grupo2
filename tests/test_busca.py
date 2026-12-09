"""
Testes unitários da busca de auditoria (integrante 8): ranqueamento fuzzy, montagem das consultas
Elasticsearch, regras do serviço (candidatos, resumo) e validação da API /busca.
NÃO precisam de Elasticsearch: os pontos que o consultariam usam dublês.
Rodar:  python -m pytest tests/test_busca.py -v
"""
import pytest
from elasticsearch import ConnectionError as ESConnectionError
from fastapi.testclient import TestClient

from src import config
from src.aplicacao import busca_auditoria
from src.aplicacao.busca import config_busca as cfg
from src.aplicacao.busca import consultas_es, fuzzy, servico
from src.aplicacao.servidor import app


# ===========================================================================
# config_busca
# ===========================================================================
def test_colunas_de_busca_estao_bem_formadas():
    assert {c["coluna"] for c in cfg.COLUNAS_BUSCA} == {
        "nome", "documento", "nome_produto", "gtin", "id_participante", "id_produto"}
    for c in cfg.COLUNAS_BUSCA:
        assert {"coluna", "rotulo", "tipo", "campos_es"} <= set(c)
        assert c["tipo"] in ("texto", "codigo", "id")
        assert c["campos_es"]
        assert ("campos_nome" in c) == (c["tipo"] == "id")


def test_colunas_de_participante_cobrem_vendedor_e_comprador():
    por_coluna = {c["coluna"]: c for c in cfg.COLUNAS_BUSCA}
    assert por_coluna["nome"]["campos_es"] == ["vendedor.nome", "comprador.nome"]
    assert por_coluna["documento"]["campos_es"] == ["vendedor.documento", "comprador.documento"]
    assert por_coluna["gtin"]["campos_es"] == ["itens.gtin"]


def test_itens_e_o_unico_caminho_nested():
    assert cfg.CAMINHOS_NESTED == ["itens"]


# ===========================================================================
# fuzzy (rapidfuzz)
# ===========================================================================
def test_processor_texto_ignora_acento_caixa_e_pontuacao():
    assert fuzzy.processor_texto("  JOSÉ D'Ávila ") == "jose d avila"     # sem acento, minúsculas, sem pontuação
    assert fuzzy.processor_texto(None) == ""


def test_processor_codigo_mantem_so_digitos_sem_zeros_a_esquerda():
    assert fuzzy.processor_codigo("CNPJ: 21.667.453/0001-46") == "21667453000146"
    assert fuzzy.processor_codigo("00123") == "123"
    assert fuzzy.processor_codigo("000") == "0"
    assert fuzzy.processor_codigo(None) == ""


def test_scorer_ponderado_vai_de_0_a_100():
    assert fuzzy._weighted_scorer("maria", "maria") == pytest.approx(100.0)
    assert 0 <= fuzzy._weighted_scorer("maria", "zzzzz") < 30


def test_ranquear_ordena_do_mais_para_o_menos_parecido():
    valores = ["Maria Souza", "Mario Souza", "Pedro Gomes", "MARIA SOUZA LTDA"]
    ranque = fuzzy.ranquear("maria souza", valores, "texto", 60, None)
    assert [r["valor"] for r in ranque][0] == "Maria Souza"
    assert "Pedro Gomes" not in [r["valor"] for r in ranque]
    scores = [r["score"] for r in ranque]
    assert scores == sorted(scores, reverse=True)
    assert all(s >= 60 for s in scores)


def test_ranquear_ignora_acento_e_caixa():
    ranque = fuzzy.ranquear("jose", ["JOSÉ"], "texto", 60, None)
    assert ranque and ranque[0]["score"] == pytest.approx(100.0)


def test_ranquear_codigo_compara_so_digitos():
    ranque = fuzzy.ranquear("21667453000146", ["CNPJ: 21.667.453/0001-46", "99.999.999/0001-99"],
                            "codigo", 60, None)
    assert [r["valor"] for r in ranque] == ["CNPJ: 21.667.453/0001-46"]
    assert ranque[0]["score"] == pytest.approx(100.0)


def test_ranquear_respeita_o_limite():
    valores = [f"Maria {n}" for n in "ABCDE"]
    assert len(fuzzy.ranquear("maria", valores, "texto", 0, 2)) == 2


@pytest.mark.parametrize(("termo", "valores"), [("maria", []), ("", ["Maria"]), ("   ", ["Maria"]),
                                                ("abc", ["abc"])])
def test_ranquear_entradas_vazias(termo, valores):
    if termo == "abc":            # termo de texto válido: devolve o próprio valor
        assert fuzzy.ranquear(termo, valores, "texto", 60, None)[0]["valor"] == "abc"
    else:
        assert fuzzy.ranquear(termo, valores, "texto", 60, None) == []


def test_ranquear_codigo_sem_digitos_devolve_vazio():
    assert fuzzy.ranquear("abc", ["123"], "codigo", 0, None) == []


def test_ranquear_score_e_arredondado_em_duas_casas():
    score = fuzzy.ranquear("maria souza", ["Maria Sousa"], "texto", 0, None)[0]["score"]
    assert score == round(score, 2)


# ===========================================================================
# consultas_es (montagem das queries)
# ===========================================================================
@pytest.mark.parametrize(("texto", "esperado"), [("12.345.678/0001-90", "12345678000190"),
                                                 ("CNPJ: 12-3", "123"), ("abc", "")])
def test_so_digitos(texto, esperado):
    assert consultas_es.so_digitos(texto) == esperado


@pytest.mark.parametrize(("termo", "esperado"), [
    ("12345678000190", True), ("12.345.678/0001-90", True), ("123", True),
    ("Maria", False), ("Loja 24h", False), ("", False),
    ("Café 500g", True)])      # heurística: dígitos * 3 > demais caracteres (3 * 3 > 6)
def test_termo_parece_codigo(termo, esperado):
    assert consultas_es.termo_parece_codigo(termo) is esperado


def test_filtro_data_sem_datas_nao_filtra():
    assert consultas_es.filtro_data(None, None) == []
    assert consultas_es.filtro_data("", "") == []


def test_filtro_data_intervalo_e_um_dia():
    assert consultas_es.filtro_data("2024-01-01", "2024-01-31") == [
        {"range": {"data_emissao": {"format": "yyyy-MM-dd", "gte": "2024-01-01", "lte": "2024-01-31"}}}]
    um_dia = consultas_es.filtro_data("2024-02-10", "2024-02-10")[0]["range"]["data_emissao"]
    assert um_dia["gte"] == um_dia["lte"] == "2024-02-10"


def test_filtro_data_um_lado_so():
    assert set(consultas_es.filtro_data("2024-01-01", None)[0]["range"]["data_emissao"]) == {"format", "gte"}
    assert set(consultas_es.filtro_data(None, "2024-01-31")[0]["range"]["data_emissao"]) == {"format", "lte"}


def test_embrulhar_usa_nested_apenas_para_itens():
    q = {"match": {"x": 1}}
    assert consultas_es._embrulhar("itens.nome_produto", q) == {"nested": {"path": "itens", "query": q}}
    assert consultas_es._embrulhar("vendedor.nome", q) == q


def test_escapar_wildcard():
    assert consultas_es._escapar_wildcard("a*b?c\\d") == "a\\*b\\?c\\\\d"


def test_queries_de_texto_cobrem_fuzzy_frase_ngram_exato_e_wildcard():
    qs = consultas_es._queries_campo("vendedor.nome", "texto", "Maria")
    tipos = [next(iter(q)) for q in qs]
    assert tipos == ["match", "match_phrase", "match", "term", "wildcard"]
    assert qs[0]["match"]["vendedor.nome"]["fuzziness"] == "AUTO"
    assert "vendedor.nome.ngram" in qs[2]["match"]
    assert qs[3]["term"]["vendedor.nome.keyword"]["case_insensitive"] is True
    assert qs[4]["wildcard"]["vendedor.nome.keyword"]["value"] == "*Maria*"


def test_queries_de_texto_escapam_curingas_do_termo():
    wildcard = consultas_es._queries_campo("vendedor.nome", "texto", "a*b")[-1]
    assert wildcard["wildcard"]["vendedor.nome.keyword"]["value"] == "*a\\*b*"


def test_queries_de_codigo_usam_so_os_digitos():
    qs = consultas_es._queries_campo("vendedor.documento", "codigo", "12.345.678/0001-90")
    assert qs[0]["term"]["vendedor.documento.digitos"]["value"] == "12345678000190"
    assert qs[1]["fuzzy"]["vendedor.documento.digitos"]["value"] == "12345678000190"
    assert qs[2]["match"]["vendedor.documento.ngram"]["query"] == "12345678000190"


def test_queries_de_codigo_sem_digitos_ficam_vazias():
    assert consultas_es._queries_campo("vendedor.documento", "codigo", "abc") == []


def test_termo_exato_de_texto_usa_keyword_e_de_codigo_usa_digitos():
    assert consultas_es._termo_exato("vendedor.nome", "texto", "Maria") == {
        "term": {"vendedor.nome.keyword": {"value": "Maria"}}}
    assert consultas_es._termo_exato("itens.gtin", "codigo", "GTIN 789-1") == {
        "term": {"itens.gtin.digitos": {"value": "7891"}}}
    assert consultas_es._termo_exato("itens.gtin", "codigo", "sem digitos") is None


def test_buckets_de_agregacao_simples_e_nested():
    simples = {"aggregations": {"valores": {"buckets": [{"key": "A"}, {"key": 2}]}}}
    nested = {"aggregations": {"n": {"f": {"valores": {"buckets": [{"key": "X"}]}}}}}
    assert consultas_es._buckets(simples, False) == ["A", "2"]
    assert consultas_es._buckets(nested, True) == ["X"]


class ESFalso:
    """Registra as consultas e devolve buckets fixos."""

    def __init__(self, buckets=("Maria Souza",)):
        self.buckets = buckets
        self.chamadas = []

    def search(self, **kwargs):
        self.chamadas.append(kwargs)
        corpo = {"buckets": [{"key": b} for b in self.buckets]}
        if "n" in kwargs["aggs"]:
            return {"aggregations": {"n": {"f": {"valores": corpo}}}}
        return {"aggregations": {"valores": corpo}}


def test_valores_candidatos_consulta_cada_campo_e_remove_repetidos():
    es = ESFalso(("Maria Souza",))
    coluna = next(c for c in cfg.COLUNAS_BUSCA if c["coluna"] == "nome")
    assert consultas_es.valores_candidatos(es, coluna, "maria") == ["Maria Souza"]   # vendedor+comprador
    assert len(es.chamadas) == 2
    assert es.chamadas[0]["index"] == config.ES_INDEX and es.chamadas[0]["size"] == 0


def test_valores_candidatos_de_item_usa_agregacao_nested():
    es = ESFalso(("Café",))
    coluna = next(c for c in cfg.COLUNAS_BUSCA if c["coluna"] == "nome_produto")
    assert consultas_es.valores_candidatos(es, coluna, "cafe") == ["Café"]
    assert "nested" in es.chamadas[0]["aggs"]["n"]


def test_valores_candidatos_aplica_filtro_de_data():
    es = ESFalso()
    coluna = next(c for c in cfg.COLUNAS_BUSCA if c["coluna"] == "nome")
    consultas_es.valores_candidatos(es, coluna, "maria", "2024-01-01", "2024-01-31")
    assert es.chamadas[0]["query"]["bool"]["filter"][0]["range"]["data_emissao"]["gte"] == "2024-01-01"


def test_valores_candidatos_de_codigo_sem_digitos_nao_consulta():
    es = ESFalso()
    coluna = next(c for c in cfg.COLUNAS_BUSCA if c["coluna"] == "documento")
    assert consultas_es.valores_candidatos(es, coluna, "abc") == []
    assert es.chamadas == []


def test_documentos_selecionados_sem_termo_valido_nao_consulta():
    assert consultas_es.documentos_selecionados(
        ESFalso(), [{"coluna": "documento", "valor": "sem digitos"}]) == []


def test_documentos_selecionados_combina_com_ou_e_ordena(monkeypatch):
    capturado = {}

    def scan_falso(es, index, query):
        capturado.update(index=index, query=query)
        return iter([{"_source": {"id_nota": 2, "data_emissao": "2024-03-01"}},
                     {"_source": {"id_nota": 1, "data_emissao": "2024-01-01"}},
                     {"_source": {"id_nota": 3, "data_emissao": "2024-01-01"}}])

    monkeypatch.setattr(consultas_es.helpers, "scan", scan_falso)
    docs = consultas_es.documentos_selecionados(
        ESFalso(), [{"coluna": "nome", "valor": "Maria"}, {"coluna": "gtin", "valor": "789"}],
        "2024-01-01", "2024-12-31")
    assert [d["id_nota"] for d in docs] == [1, 3, 2]                  # por data e depois id_nota
    consulta = capturado["query"]["query"]["bool"]
    assert consulta["minimum_should_match"] == 1                       # OU
    assert len(consulta["should"]) == 3                                # nome(2 campos) + gtin(1)
    assert any("nested" in c for c in consulta["should"])              # gtin está em itens
    assert consulta["filter"][0]["range"]["data_emissao"]["lte"] == "2024-12-31"


# ===========================================================================
# servico
# ===========================================================================
def test_brl_formata_em_reais():
    assert servico._brl(1250) == "R$ 1.250,00"
    assert servico._brl(0.5) == "R$ 0,50"
    assert servico._brl(1234567.891) == "R$ 1.234.567,89"


def test_br_data_inverte_para_dia_mes_ano():
    assert servico._br_data("2024-03-15") == "15/03/2024"


def test_resumo_sem_documentos():
    assert servico.montar_resumo([]) == "Nenhum documento encontrado."


def test_resumo_lista_participantes_valor_total_e_periodo():
    docs = [
        {"data_emissao": "2024-02-01", "valor_total": 1000.0,
         "vendedor": {"nome": "Loja X", "documento": "222"}, "comprador": {"nome": "Ana", "documento": "111"}},
        {"data_emissao": "2024-03-15", "valor_total": 250.0,
         "vendedor": {"nome": "Loja X", "documento": "222"}, "comprador": {"nome": "Ana", "documento": "111"}},
    ]
    assert servico.montar_resumo(docs) == (
        "Participantes: Ana (111); Loja X (222). Valor total gasto: R$ 1.250,00. "
        "Período: de 01/02/2024 a 15/03/2024.")


def test_resumo_de_um_unico_dia_e_sem_datas():
    base = {"valor_total": 10.0, "vendedor": {"nome": "A", "documento": "1"},
            "comprador": {"nome": "B", "documento": "2"}}
    assert servico.montar_resumo([{**base, "data_emissao": "2024-02-01"}]).endswith("Período: em 01/02/2024.")
    assert servico.montar_resumo([{**base, "data_emissao": None}]).endswith("Período: sem datas.")


def test_resumo_tolera_valor_total_e_participante_ausentes():
    texto = servico.montar_resumo([{"data_emissao": "2024-01-01", "valor_total": None,
                                    "vendedor": None, "comprador": {"nome": "B", "documento": "2"}}])
    assert "R$ 0,00" in texto and "B (2)" in texto


def test_candidatos_termo_vazio_nao_consulta(monkeypatch):
    monkeypatch.setattr(consultas_es, "valores_candidatos",
                        lambda *a, **k: pytest.fail("não deveria consultar"))
    assert servico.candidatos("   ", es=object()) == []


def test_candidatos_ranqueia_e_ordena_por_score(monkeypatch):
    valores = {"nome": ["Maria Souza", "Mario Souza"], "nome_produto": ["Maria Mole"]}
    monkeypatch.setattr(consultas_es, "valores_candidatos",
                        lambda es, c, termo, i, f: valores.get(c["coluna"], []))
    saida = servico.candidatos("maria souza", es=object())
    assert saida[0]["valor"] == "Maria Souza" and saida[0]["coluna"] == "nome"
    assert [s["score"] for s in saida] == sorted((s["score"] for s in saida), reverse=True)
    assert all({"coluna", "rotulo", "valor", "score"} <= set(s) for s in saida)


def test_candidatos_so_busca_codigo_quando_o_termo_parece_numerico(monkeypatch):
    colunas = []
    monkeypatch.setattr(consultas_es, "valores_candidatos",
                        lambda es, c, *a: colunas.append(c["coluna"]) or [])
    monkeypatch.setattr(consultas_es, "candidatos_id", lambda *a: [])
    monkeypatch.setattr(consultas_es, "pares_gtin", lambda *a: [])
    servico.candidatos("Maria", es=object())
    assert colunas == ["nome", "nome_produto"]
    colunas.clear()
    servico.candidatos("12345678", es=object())
    assert colunas == ["nome", "documento", "nome_produto", "gtin"]


def test_candidatos_numericos_buscam_ids_e_mostram_id_e_nome(monkeypatch):
    monkeypatch.setattr(consultas_es, "valores_candidatos", lambda *a: [])
    monkeypatch.setattr(consultas_es, "pares_gtin", lambda *a: [])
    monkeypatch.setattr(consultas_es, "candidatos_id",
                        lambda es, c, termo, i, f: [{"valor": termo, "nome": "Ana"}])
    saida = servico.candidatos("42", es=object())
    assert {(s["coluna"], s["exibicao"]) for s in saida} == {
        ("id_participante", "42 : Ana"), ("id_produto", "42 : Ana")}
    assert servico.candidatos("21.667.453/0001-46", es=object()) == []      # máscara: não é id


def test_candidatos_de_gtin_viram_uma_linha_por_par_gtin_nome(monkeypatch):
    monkeypatch.setattr(consultas_es, "valores_candidatos",
                        lambda es, c, *a: ["5026492438935"] if c["coluna"] == "gtin" else [])
    monkeypatch.setattr(consultas_es, "candidatos_id", lambda *a: [])
    monkeypatch.setattr(consultas_es, "pares_gtin", lambda *a: [
        {"valor": "5026492438935", "nome": "Dipirona A"}, {"valor": "5026492438935", "nome": "Dipirona B"}])
    saida = [s for s in servico.candidatos("5026492438935", es=object()) if s["coluna"] == "gtin"]
    assert [s["exibicao"] for s in saida] == ["5026492438935 : Dipirona A", "5026492438935 : Dipirona B"]


def test_documentos_por_id_e_por_par_gtin_nome(monkeypatch):
    capturado = {}
    monkeypatch.setattr(consultas_es.helpers, "scan", lambda es, index, query: capturado.update(q=query) or iter([]))
    consultas_es.documentos_selecionados(None, [
        {"coluna": "id_participante", "valor": "7"},
        {"coluna": "gtin", "valor": "5026492438935", "nome": "Dipirona A"}])
    should = capturado["q"]["query"]["bool"]["should"]
    assert {"term": {"vendedor.id_participante": "7"}} in should
    par = [c for c in should if "nested" in c and "must" in c["nested"]["query"]["bool"]]
    assert len(par) == 1


def test_candidatos_de_codigo_em_formatos_diferentes_viram_um_so(monkeypatch):
    monkeypatch.setattr(consultas_es, "candidatos_id", lambda *a: [])
    monkeypatch.setattr(consultas_es, "valores_candidatos",
                        lambda es, c, *a: ["CNPJ: 21.667.453/0001-46", "21667453000146"]
                        if c["coluna"] == "documento" else [])
    saida = [s for s in servico.candidatos("21667453000146", es=object()) if s["coluna"] == "documento"]
    assert len(saida) == 1


def test_documentos_devolve_documentos_e_resumo(monkeypatch):
    doc = {"data_emissao": "2024-02-01", "valor_total": 10.0,
           "vendedor": {"nome": "A", "documento": "1"}, "comprador": {"nome": "B", "documento": "2"}}
    monkeypatch.setattr(consultas_es, "documentos_selecionados", lambda *a, **k: [doc])
    saida = servico.documentos([{"coluna": "nome", "valor": "A"}], es=object())
    assert saida["documentos"] == [doc] and "R$ 10,00" in saida["resumo"]


# ===========================================================================
# API /busca (validação das entradas; sem Elasticsearch)
# ===========================================================================
@pytest.fixture
def cliente():
    return TestClient(app)


def test_pagina_e_arquivos_estaticos_sao_servidos(cliente):
    assert cliente.get("/busca").status_code == 200
    assert "text/html" in cliente.get("/busca").headers["content-type"]
    assert cliente.get("/busca/static/busca.js").status_code == 200
    assert cliente.get("/busca/static/busca.css").status_code == 200


@pytest.mark.parametrize("corpo", [
    {"termo": ""}, {"termo": "   "},
    {"termo": "maria", "data_inicial": "31/01/2024"},
    {"termo": "maria", "data_final": "2024-13-01"},
    {"termo": "maria", "data_inicial": "2024-02-01", "data_final": "2024-01-01"}])
def test_candidatos_rejeita_entrada_invalida(cliente, corpo):
    assert cliente.post("/busca/api/candidatos", json=corpo).status_code == 422


def test_candidatos_sem_termo_no_corpo_da_422(cliente):
    assert cliente.post("/busca/api/candidatos", json={}).status_code == 422


def test_candidatos_aceita_um_so_dia(cliente, monkeypatch):
    monkeypatch.setattr(servico, "candidatos", lambda termo, ini, fim: [{"valor": termo, "ini": ini, "fim": fim}])
    r = cliente.post("/busca/api/candidatos", json={
        "termo": "maria", "data_inicial": "2024-02-10", "data_final": "2024-02-10"})
    assert r.status_code == 200
    assert r.json()["candidatos"] == [{"valor": "maria", "ini": "2024-02-10", "fim": "2024-02-10"}]


def test_candidatos_devolve_503_com_elastic_fora_do_ar(cliente, monkeypatch):
    def fora(*a, **k):
        raise ESConnectionError("fora")
    monkeypatch.setattr(servico, "candidatos", fora)
    r = cliente.post("/busca/api/candidatos", json={"termo": "maria"})
    assert r.status_code == 503 and "Elasticsearch" in r.json()["detail"]


@pytest.mark.parametrize("corpo", [
    {"selecionados": []},
    {"selecionados": [{"coluna": "inexistente", "valor": "x"}]},
    {"selecionados": [{"coluna": "nome", "valor": "x"}], "data_inicial": "ontem"},
    {"selecionados": [{"coluna": "nome", "valor": "x"}], "data_inicial": "2024-02-01",
     "data_final": "2024-01-01"}])
def test_documentos_rejeita_entrada_invalida(cliente, corpo):
    assert cliente.post("/busca/api/documentos", json=corpo).status_code == 422


def test_documentos_repassa_selecao_e_periodo_ao_servico(cliente, monkeypatch):
    recebido = {}

    def falso(selecionados, ini, fim):
        recebido.update(selecionados=selecionados, ini=ini, fim=fim)
        return {"documentos": [], "resumo": "Nenhum documento encontrado."}

    monkeypatch.setattr(servico, "documentos", falso)
    r = cliente.post("/busca/api/documentos", json={
        "selecionados": [{"coluna": "nome", "valor": "Maria"}], "data_inicial": "2024-01-01"})
    assert r.status_code == 200 and r.json()["resumo"] == "Nenhum documento encontrado."
    assert recebido == {"selecionados": [{"coluna": "nome", "valor": "Maria"}],
                        "ini": "2024-01-01", "fim": None}


def test_documentos_devolve_503_com_elastic_fora_do_ar(cliente, monkeypatch):
    def fora(*a, **k):
        raise ESConnectionError("fora")
    monkeypatch.setattr(servico, "documentos", fora)
    r = cliente.post("/busca/api/documentos", json={"selecionados": [{"coluna": "nome", "valor": "x"}]})
    assert r.status_code == 503


def test_validacao_de_periodo_devolve_datas_normalizadas():
    assert busca_auditoria._periodo("2024-02-01", "2024-02-28") == ("2024-02-01", "2024-02-28")
    assert busca_auditoria._periodo(None, None) == (None, None)
    assert busca_auditoria._periodo("", "") == (None, None)
