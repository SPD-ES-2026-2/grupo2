"""Regras da busca: candidatos (ponto a), documentos e resumo (ponto b)."""
from src.aplicacao.busca import config_busca as cfg
from src.aplicacao.busca import consultas_es, fuzzy
from src.persistencia import odm


# [E2 T8.1 CA13 · REF-A busca/servico.py linhas 13 a 43] Mudanças: (1) `so_numero = consultas_es.termo_so_digitos(termo)` e, para colunas "id", só consulta quando `so_numero`,
# com `score` fixo 100 e `exibicao = f"{id} : {nome}"`; (2) para a coluna `gtin`, depois do ranque do rapidfuzz, troque o valor puro por PARES: `pares_gtin(es, gtins_do_ranque)`
# (agregação `nested` em `itens`: filtro `itens.gtin.digitos` -> `terms itens.gtin` -> sub-agregação `itens.nome_produto.keyword`), uma linha por par, `exibicao = "GTIN : nome"`,
# herdando o score do GTIN; (3) todo candidato devolve também `nome` (o front o devolve na seleção). Candidatos de colunas diferentes NÃO se fundem: o número 15 pode
# ser id de participante, id de produto e parte de um GTIN ao mesmo tempo, em três grupos (CA13).
def candidatos(termo: str, data_inicial=None, data_final=None, es=None) -> list[dict]:
    """Ponto a: valores mais semelhantes ao termo, por coluna configurada."""
    es = es or odm.get_client()
    termo = (termo or "").strip()
    if not termo:
        return []
    parece_codigo = consultas_es.termo_parece_codigo(termo)
    saida = []
    for c in cfg.COLUNAS_BUSCA:
        if c["tipo"] == "codigo" and not parece_codigo:
            continue
        valores = consultas_es.valores_candidatos(es, c, termo, data_inicial, data_final)
        ranque = fuzzy.ranquear(termo, valores, c["tipo"], cfg.MIN_SCORE, None)
        if c["tipo"] == "codigo":  # mesmo código em formatos diferentes = 1 candidato só
            vistos, unicos = set(), []
            for r in ranque:
                chave = consultas_es.so_digitos(r["valor"])
                if chave not in vistos:
                    vistos.add(chave)
                    unicos.append(r)
            ranque = unicos
        for r in ranque[:cfg.LIMITE_POR_COLUNA]:
            saida.append({"coluna": c["coluna"], "rotulo": c["rotulo"], **r})
    saida.sort(key=lambda x: -x["score"])
    return saida


def documentos(selecionados: list[dict], data_inicial=None, data_final=None, es=None) -> dict:
    """Ponto b: documentos compatíveis + resumo (participantes, valor total, período)."""
    es = es or odm.get_client()
    docs = consultas_es.documentos_selecionados(es, selecionados, data_inicial, data_final)
    return {"documentos": docs, "resumo": montar_resumo(docs)}


def _brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _br_data(iso: str) -> str:
    a, m, d = iso.split("-")
    return f"{d}/{m}/{a}"


# [E2 T8.2 RN19] Os documentos agora chegam SEM normalização (CNPJ com máscara, nomes com caixa original). A chave `pessoas[(documento, nome)]` cria entradas
# duplicadas para a mesma pessoa escrita de dois jeitos (ex.: "CNPJ: 12.345..." e "12345..."), e o resumo repete o participante. Sugestão: agrupe por
# `id_participante` (existe em todo documento vindo do SQLite) e mostre o 1º nome/documento visto. Compare o resultado antes/depois com `tests/test_busca.py::
# test_resumo_lista_participantes_valor_total_e_periodo`. Pré-condição: confirmar com o dono da busca; hoje não há teste para o caso de duplicidade.
def montar_resumo(docs: list[dict]) -> str:
    """Ex.: 'Participantes: Ana (111); Loja X (222). Valor total gasto: R$ 1.250,00.
    Período: de 01/02/2024 a 15/03/2024.'  (participantes = vendedores e compradores)"""
    if not docs:
        return "Nenhum documento encontrado."
    pessoas = {}
    for d in docs:
        for papel in ("vendedor", "comprador"):
            p = d.get(papel) or {}
            if p.get("documento") or p.get("nome"):
                pessoas[(p.get("documento"), p.get("nome"))] = f"{p.get('nome')} ({p.get('documento')})"
    total = sum(d.get("valor_total") or 0 for d in docs)
    datas = sorted(d["data_emissao"] for d in docs if d.get("data_emissao"))
    if not datas:
        periodo = "sem datas"
    elif datas[0] == datas[-1]:
        periodo = f"em {_br_data(datas[0])}"
    else:
        periodo = f"de {_br_data(datas[0])} a {_br_data(datas[-1])}"
    return (f"Participantes: {'; '.join(sorted(pessoas.values()))}. "
            f"Valor total gasto: {_brl(total)}. Período: {periodo}.")
