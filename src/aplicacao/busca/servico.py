"""Regras da busca: candidatos (ponto a), documentos e resumo (ponto b)."""
from src.aplicacao.busca import config_busca as cfg
from src.aplicacao.busca import consultas_es, fuzzy
from src.persistencia import odm


def candidatos(termo: str, data_inicial=None, data_final=None, es=None) -> list[dict]:
    """Ponto a: valores mais semelhantes ao termo, por coluna configurada."""
    es = es or odm.get_client()
    termo = (termo or "").strip()
    if not termo:
        return []
    parece_codigo = consultas_es.termo_parece_codigo(termo)
    so_numero = consultas_es.termo_so_digitos(termo)
    saida = []
    for c in cfg.COLUNAS_BUSCA:
        if c["tipo"] == "id":
            if so_numero:
                for r in consultas_es.candidatos_id(es, c, termo, data_inicial, data_final):
                    saida.append({"coluna": c["coluna"], "rotulo": c["rotulo"], "valor": r["valor"],
                                  "nome": r["nome"], "exibicao": f"{r['valor']} : {r['nome']}", "score": 100.0})
            continue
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
        ranque = ranque[:cfg.LIMITE_POR_COLUNA]
        if c["coluna"] == "gtin":      # uma linha por par "GTIN : nome"
            pontos = {consultas_es.so_digitos(r["valor"]): r["score"] for r in ranque}
            for par in consultas_es.pares_gtin(es, [r["valor"] for r in ranque], data_inicial, data_final):
                saida.append({"coluna": c["coluna"], "rotulo": c["rotulo"], "valor": par["valor"],
                              "nome": par["nome"], "exibicao": f"{par['valor']} : {par['nome']}",
                              "score": pontos.get(consultas_es.so_digitos(par["valor"]), 0)})
            continue
        for r in ranque:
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
