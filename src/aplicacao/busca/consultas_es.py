"""Montagem e execução das queries Elasticsearch da busca (integrante 8)."""
import re

from elasticsearch import helpers

from src import config
from src.aplicacao.busca import config_busca as cfg


def so_digitos(t: str) -> str:
    return re.sub(r"\D", "", t)


# [E2 T8.1 · REF-A consultas_es.py linhas 23 a 67] Funções novas deste arquivo: `termo_so_digitos`, `candidatos_id` e `pares_gtin`.
# `termo_so_digitos` = entrada ESTRITAMENTE numérica ("21.667.453/0001-46" NÃO é id). ARMADILHA: o REF-A usa `str.isdigit()`, que também aceita
# dígitos Unicode ("²", "٣"). Use `re.fullmatch(r"[0-9]+", termo.strip())`. Sem isto, um "²" viraria consulta de id e voltaria vazio sem erro.
# `candidatos_id(es, coluna_cfg, termo, data_inicial, data_final)`: `search(size=1)` com `should` de `term` nos campos de `campos_es` (embrulhados em `nested` se `itens.*`),
# respeitando o filtro de datas; extrai o nome do 1º documento achado; devolve `[{"valor": id, "nome": nome}]` ou `[]`.
def termo_parece_codigo(termo: str) -> bool:
    """Predominantemente numérico (tolera separadores como . - /)."""
    flags = [c.isdigit() for c in termo]
    if not any(flags):
        return False
    n = sum(flags)
    return n * 3 > (len(flags) - n)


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


# [E2 T8.1 CA13] Dois casos novos dentro do laço de `selecionados`: (1) coluna de tipo "id": `term` exato em cada campo de `campos_es`, sem passar por `_termo_exato`;
# (2) coluna `gtin` com `sel["nome"]` presente: o par escolhido "GTIN : nome" vira UMA query `nested` em `itens` com `must` de
# `term itens.gtin.digitos` + `term itens.nome_produto.keyword` (dentro do MESMO item; duas queries separadas casariam GTIN de um item com nome de outro).
# Sem `nome` (cliente antigo), cai no comportamento atual (só GTIN). Limitação: `.keyword` ignora textos acima de 256 caracteres; nome muito longo não casa o par.
def documentos_selecionados(es, selecionados: list[dict], data_inicial=None, data_final=None) -> list[dict]:
    """Todos os documentos que contêm QUALQUER um dos (coluna, valor) escolhidos (OU),
    respeitando o filtro de data. Ordenados por data e id_nota."""
    por_coluna = {c["coluna"]: c for c in cfg.COLUNAS_BUSCA}
    should = []
    for sel in selecionados:
        c = por_coluna[sel["coluna"]]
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
