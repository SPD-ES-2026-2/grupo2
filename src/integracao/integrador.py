"""
Middleware integrador: SQLite -> Elasticsearch (sentido único).

O SQLite é a única origem de escrita. Este módulo prepara o índice e descobre diferenças; ele
NUNCA grava documentos: só enfileira eventos no outbox, que seguem o canal assíncrono
(publicador -> RabbitMQ -> consumidor -> Elasticsearch). Os dados vão como estão no SQLite.
"""
import json
from collections import defaultdict
from contextlib import closing

from elasticsearch import helpers

from src import config
from src.integracao import controle, outbox
from src.persistencia import odm


def montar_documentos(db_path=None) -> list[dict]:
    """Lê o SQLite (JOINs em memória, 3 consultas) e devolve 1 documento por nota fiscal."""
    with closing(outbox.conectar(db_path)) as conn:
        participantes = {
            r["id_participante"]: dict(r)
            for r in conn.execute("SELECT id_participante, nome, documento FROM participante")
        }
        itens_por_nota = defaultdict(list)
        for r in conn.execute(
            """SELECT i.id_nota, i.id_produto, p.nome_produto, p.gtin, p.unidade,
                      i.quantidade, i.valor_unitario, i.valor_total
               FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
               ORDER BY i.id_nota, i.id_produto"""
        ):
            item = dict(r)
            itens_por_nota[item.pop("id_nota")].append(item)
        return [
            {"id_nota": n["id_nota"], "data_emissao": n["data_emissao"], "valor_total": n["valor_total"],
             "vendedor": dict(participantes[n["id_vendedor"]]),
             "comprador": dict(participantes[n["id_comprador"]]),
             "itens": itens_por_nota.get(n["id_nota"], [])}
            for n in conn.execute(
                "SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador "
                "FROM nota_fiscal ORDER BY id_nota")
        ]


def _ler_documentos_elastic(es):
    """Todos os documentos do índice (scroll). Isolado numa função para facilitar testes."""
    return helpers.scan(es, index=config.ES_INDEX, query={"query": {"match_all": {}}})


def preparar_indice(db_path=None, es=None) -> bool:
    """Garante um índice compatível com ESTE banco. Recria (vazio) se não existir ou se tiver
    sido preenchido a partir de outro banco (as versões dos eventos não seriam comparáveis).
    Devolve True se recriou (e então a carga em massa deve rodar: ver `carga_massa`)."""
    es = es or odm.get_client()
    banco_id = controle.ler("banco_id", db_path=db_path)
    if es.indices.exists(index=config.ES_INDEX):
        mapping = es.indices.get_mapping(index=config.ES_INDEX)
        meta = mapping[config.ES_INDEX]["mappings"].get("_meta", {})
        if meta.get("banco_id") == banco_id:
            return False
    recriar_indice(db_path, es)
    return True


def recriar_indice(db_path=None, es=None) -> None:
    """Apaga e recria o índice (vazio). Marca `carga_em_andamento` ANTES de apagar: índice vazio
    significa que a carga em massa precisa rodar, mesmo se o processo cair logo depois."""
    es = es or odm.get_client()
    controle.gravar("carga_em_andamento", 1, db_path)
    odm.recriar_indice(es)
    controle.gravar("carga_config_original", "", db_path)
    es.indices.put_mapping(index=config.ES_INDEX, meta={"banco_id": controle.ler("banco_id", db_path=db_path)})


def _assinatura(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, ensure_ascii=False, default=str)


def reconciliar(db_path=None, es=None, corrigir: bool = True) -> dict:
    """Compara SQLite x Elasticsearch: faltando_no_elastic | sobrando_no_elastic | divergentes.
    corrigir=True enfileira eventos no outbox (o SQLite sempre prevalece)."""
    es = es or odm.get_client()
    es.indices.refresh(index=config.ES_INDEX)
    esperado = {str(d["id_nota"]): d for d in montar_documentos(db_path)}
    no_elastic = {str(hit["_id"]): hit["_source"] for hit in _ler_documentos_elastic(es)}

    faltando = sorted(int(i) for i in esperado if i not in no_elastic)
    sobrando = sorted(int(i) for i in no_elastic if i.isdigit() and i not in esperado)
    divergentes = sorted(int(i) for i in esperado
                         if i in no_elastic and _assinatura(no_elastic[i]) != _assinatura(esperado[i]))
    if corrigir:
        with closing(outbox.conectar(db_path)) as conn, conn:
            for tipo, ids in (("nota.criada", faltando), ("nota.excluida", sobrando),
                              ("nota.atualizada", divergentes)):
                outbox.registrar_eventos(conn, tipo, ids)
    return {"faltando_no_elastic": faltando, "sobrando_no_elastic": sobrando, "divergentes": divergentes}
