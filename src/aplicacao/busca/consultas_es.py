"""Montagem e execução das queries Elasticsearch da busca (integrante 8)."""
import re

from elasticsearch import helpers

from src import config
from src.aplicacao.busca import config_busca as cfg


def so_digitos(t: str) -> str:
    return re.sub(r"\D", "", t)


def termo_parece_codigo(termo: str) -> bool:
    """Predominantemente numérico (tolera separadores como . - /)."""
    flags = [c.isdigit() for c in termo]
    if not any(flags):
        return False
    n = sum(flags)
    return n * 3 > (len(flags) - n)


def termo_so_digitos(termo: str) -> bool:
    """Entrada estritamente numérica (sem máscara): habilita a busca por id."""
    return termo.strip().isdigit()


def candidatos_id(es, coluna_cfg: dict, termo: str, data_inicial=None, data_final=None) -> list[dict]:
    """[{'valor': id, 'nome': nome}] se algum documento (no período) usa esse id."""
    valor = termo.strip()
    deve = [_embrulhar(c, {"term": {c: valor}}) for c in coluna_cfg["campos_es"]]
    query = {"bool": {"should": deve, "minimum_should_match": 1, "filter": filtro_data(data_inicial, data_final)}}
    resp = es.search(index=config.ES_INDEX, query=query, size=1)
    hits = resp["hits"]["hits"]
    if not hits:
        return []
    fonte = hits[0]["_source"]
    nome = None
    for campo, nome_campo in zip(coluna_cfg["campos_es"], coluna_cfg["campos_nome"]):
        raiz = campo.split(".")[0]
        bloco = fonte.get(raiz)
        for item in (bloco if isinstance(bloco, list) else [bloco]):
            if item and str(item.get(campo.split(".")[1])) == valor:
                nome = item.get(nome_campo.split(".")[1])
        if nome is not None:
            break
    return [{"valor": valor, "nome": nome or ""}]


def pares_gtin(es, gtins: list[str], data_inicial=None, data_final=None) -> list[dict]:
    """Pares distintos (gtin, nome do produto) para os GTINs dados."""
    if not gtins:
        return []
    digitos = list(dict.fromkeys(so_digitos(g) for g in gtins))
    aggs = {"n": {"nested": {"path": "itens"}, "aggs": {"f": {
        "filter": {"terms": {"itens.gtin.digitos": digitos}},
        "aggs": {"g": {"terms": {"field": "itens.gtin", "size": 1000},
                       "aggs": {"p": {"terms": {"field": "itens.nome_produto.keyword", "size": 100}}}}}}}}}
    query = {"bool": {"filter": filtro_data(data_inicial, data_final)}}
    resp = es.search(index=config.ES_INDEX, query=query, aggs=aggs, size=0)
    saida = []
    for g in resp["aggregations"]["n"]["f"]["g"]["buckets"]:
        for p in g["p"]["buckets"]:
            saida.append({"valor": str(g["key"]), "nome": str(p["key"])})
    return saida


def _caminho_nested(campo: str) -> str | None:
    raiz = campo.split(".")[0]
    return raiz if raiz in cfg.CAMINHOS_NESTED else None


def _embrulhar(campo: str, query: dict) -> dict:
    """Envolve a query em `nested` quando o campo está dentro de um nested."""
    caminho = _caminho_nested(campo)
    return {"nested": {"path": caminho, "query": query}} if caminho else query


def _escapar_wildcard(t: str) -> str:
    return re.sub(r"([\\*?])", r"\\\1", t)


def _queries_campo(campo: str, tipo: str, termo: str) -> list[dict]:
    if tipo == "codigo":
        d = so_digitos(termo)
        if not d:
            return []
        return [
            {"term": {f"{campo}.digitos": {"value": d, "boost": 200}}},
            {"fuzzy": {f"{campo}.digitos": {"value": d, "fuzziness": "AUTO", "boost": 2.5}}},
            {"match": {f"{campo}.ngram": {"query": d, "minimum_should_match": "75%"}}},
        ]
    return [
        {"match": {campo: {"query": termo, "boost": 1.5, "fuzziness": "AUTO",
                           "minimum_should_match": "60%"}}},
        {"match_phrase": {campo: {"query": termo, "boost": 2}}},
        {"match": {f"{campo}.ngram": {"query": termo, "boost": 1, "minimum_should_match": "75%"}}},
        {"term": {f"{campo}.keyword": {"value": termo, "boost": 200, "case_insensitive": True}}},
        {"wildcard": {f"{campo}.keyword": {"value": f"*{_escapar_wildcard(termo)}*",
                                           "boost": 15, "case_insensitive": True}}},
    ]


def filtro_data(data_inicial: str | None, data_final: str | None) -> list[dict]:
    """Datas 'AAAA-MM-DD'. Iguais => um único dia. Uma só => intervalo aberto."""
    if not data_inicial and not data_final:
        return []
    intervalo = {"format": "yyyy-MM-dd"}
    if data_inicial:
        intervalo["gte"] = data_inicial
    if data_final:
        intervalo["lte"] = data_final
    return [{"range": {"data_emissao": intervalo}}]


def _buckets(resp: dict, nested: bool) -> list[str]:
    ag = resp["aggregations"]
    ag = ag["n"]["f"]["valores"] if nested else ag["valores"]
    return [str(b["key"]) for b in ag["buckets"]]


def valores_candidatos(es, coluna_cfg: dict, termo: str, data_inicial=None, data_final=None) -> list[str]:
    """Valores DISTINTOS (como estão gravados) da coluna que casam lexicalmente com o termo,
    respeitando o filtro de data. O rapidfuzz refina depois."""
    tipo = coluna_cfg["tipo"]
    achados: list[str] = []
    for campo in coluna_cfg["campos_es"]:
        qs = _queries_campo(campo, tipo, termo)
        if not qs:
            continue
        interna = {"dis_max": {"queries": qs, "tie_breaker": 0.0}}
        campo_agg = campo if tipo == "codigo" else f"{campo}.keyword"   # valor original
        agg_terms = {"terms": {"field": campo_agg, "size": cfg.TAMANHO_AGREGACAO}}
        nested = _caminho_nested(campo)
        if nested:
            aggs = {"n": {"nested": {"path": nested}, "aggs": {
                "f": {"filter": interna, "aggs": {"valores": agg_terms}}}}}
        else:
            aggs = {"valores": agg_terms}
        query = {"bool": {"must": [_embrulhar(campo, interna)],
                          "filter": filtro_data(data_inicial, data_final)}}
        resp = es.search(index=config.ES_INDEX, query=query, aggs=aggs, size=0)
        achados += _buckets(resp, bool(nested))
    return list(dict.fromkeys(achados))


def _termo_exato(campo: str, tipo: str, valor: str) -> dict | None:
    """Texto: igualdade com o valor original (.keyword). Código: igualdade dos DÍGITOS (.digitos),
    assim o mesmo CNPJ/GTIN em formatos diferentes ('CNPJ: 12.345...' e '12345...') é recuperado junto."""
    if tipo == "codigo":
        d = so_digitos(valor)
        return {"term": {f"{campo}.digitos": {"value": d}}} if d else None
    return {"term": {f"{campo}.keyword": {"value": valor}}}


def documentos_selecionados(es, selecionados: list[dict], data_inicial=None, data_final=None) -> list[dict]:
    """Todos os documentos que contêm QUALQUER um dos (coluna, valor) escolhidos (OU),
    respeitando o filtro de data. Ordenados por data e id_nota."""
    por_coluna = {c["coluna"]: c for c in cfg.COLUNAS_BUSCA}
    should = []
    for sel in selecionados:
        c = por_coluna[sel["coluna"]]
        if c["tipo"] == "id":
            for campo in c["campos_es"]:
                should.append(_embrulhar(campo, {"term": {campo: sel["valor"]}}))
            continue
        if c["coluna"] == "gtin" and sel.get("nome"):       # o par "GTIN : nome" escolhido
            should.append({"nested": {"path": "itens", "query": {"bool": {"must": [
                {"term": {"itens.gtin.digitos": so_digitos(sel["valor"])}},
                {"term": {"itens.nome_produto.keyword": sel["nome"]}}]}}}})
            continue
        for campo in c["campos_es"]:
            exato = _termo_exato(campo, c["tipo"], sel["valor"])
            if exato:
                should.append(_embrulhar(campo, exato))
    if not should:
        return []
    query = {"bool": {"should": should, "minimum_should_match": 1,
                      "filter": filtro_data(data_inicial, data_final)}}
    docs = [h["_source"] for h in helpers.scan(es, index=config.ES_INDEX, query={"query": query})]
    docs.sort(key=lambda d: (d.get("data_emissao") or "", d.get("id_nota") or 0))
    return docs
