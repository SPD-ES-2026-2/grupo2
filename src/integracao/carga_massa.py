"""
Carga em massa SQLite -> Elasticsearch. SÓ para a carga inicial (índice criado/recriado agora,
`--forcar` ou carga anterior interrompida); toda escrita incremental continua pelo canal
Outbox -> RabbitMQ -> consumidor.

POR QUE EXISTE
  Passar milhões de notas pela fila (um evento, uma confirmação do broker, um `es.index` e um UPDATE
  no SQLite por nota) é lento. Aqui o middleware lê o SQLite em lotes e grava com a API de bulk, em
  paralelo, sem passar pelo RabbitMQ. O SQLite continua sendo só lido.

PONTO DE CORTE (V0)
  Tudo acontece numa única transação de leitura do SQLite (WAL = snapshot): lê-se `V0`, o maior id já
  usado no outbox, e as notas desse mesmo instante. Todo documento da carga recebe `version = V0`
  (`version_type=external`). Eventos gravados depois (o desktop continua escrevendo) têm id > V0,
  seguem pela fila e nunca são sobrescritos pela carga. No fim, o outbox até V0 é marcado como aplicado.

GARANTIAS
  * Os documentos têm o mesmo formato dos montados para a fila (`outbox.montar_documento_nota`), sem
    normalização (RN19). Os testes comparam os dois.
  * Memória limitada: lê `CARGA_LOTE` notas por vez e mantém no máximo `CARGA_THREADS` lotes em voo.
  * Notas rejeitadas pelo Elasticsearch (ex.: mapping) viram eventos `nota.criada` no outbox e seguem
    pela fila (nenhuma se perde). Falha de transporte (Elastic fora do ar) interrompe a carga; o
    marcador `carga_em_andamento` faz a próxima subida refazê-la (reindexar a mesma versão dá 409,
    contado como já gravado).
  * O índice fica com `refresh_interval=-1` e sem réplicas durante a carga e é restaurado no fim,
    mesmo com erro.
"""
import json
import logging
import os
import sqlite3
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing

from elasticsearch import helpers

from src import config
from src.integracao import controle, outbox
from src.persistencia import odm

log = logging.getLogger("carga_massa")

LOTE = int(os.getenv("CARGA_LOTE", "2000"))         # notas lidas e enviadas por requisição bulk
THREADS = int(os.getenv("CARGA_THREADS", "4"))      # requisições bulk simultâneas

_SQL_NOTAS = """
    SELECT n.id_nota, n.data_emissao, n.valor_total,
           v.id_participante AS v_id, v.nome AS v_nome, v.documento AS v_documento,
           c.id_participante AS c_id, c.nome AS c_nome, c.documento AS c_documento
      FROM nota_fiscal n
      JOIN participante v ON v.id_participante = n.id_vendedor
      JOIN participante c ON c.id_participante = n.id_comprador
     WHERE n.id_nota > ? ORDER BY n.id_nota LIMIT ?"""

_SQL_ITENS = """
    SELECT i.id_nota, i.id_produto, p.nome_produto, p.gtin, p.unidade,
           i.quantidade, i.valor_unitario, i.valor_total
      FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
     WHERE i.id_nota BETWEEN ? AND ? ORDER BY i.id_nota, i.id_produto"""


# ---------------------------------------------------------------------------
# Leitura (SQLite)
# ---------------------------------------------------------------------------
def abrir_snapshot(db_path=None) -> tuple[sqlite3.Connection, int]:
    """Abre a transação de leitura e devolve (conexão, V0). V0 >= 1: o Elasticsearch recusa versão
    externa 0. Feche com `conn.close()`."""
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S,
                           isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        linha = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'outbox_evento'").fetchone()
        v0 = linha[0] if linha else conn.execute("SELECT COALESCE(MAX(id), 0) FROM outbox_evento").fetchone()[0]
        return conn, max(1, int(v0))
    except BaseException:
        conn.close()
        raise


def lotes_de_documentos(conn: sqlite3.Connection, tamanho: int | None = None):
    """Gera listas de documentos (mesmo formato de `outbox.montar_documento_nota`), em ordem de
    `id_nota`, `tamanho` notas por vez. Não carrega o banco inteiro na memória."""
    tamanho = tamanho or LOTE
    ultimo = 0
    while True:
        notas = conn.execute(_SQL_NOTAS, (ultimo, tamanho)).fetchall()
        if not notas:
            return
        primeiro, ultimo = notas[0]["id_nota"], notas[-1]["id_nota"]
        itens = defaultdict(list)
        for r in conn.execute(_SQL_ITENS, (primeiro, ultimo)):
            item = dict(r)
            itens[item.pop("id_nota")].append(item)
        yield [
            {"id_nota": n["id_nota"], "data_emissao": n["data_emissao"], "valor_total": n["valor_total"],
             "vendedor": {"id_participante": n["v_id"], "nome": n["v_nome"], "documento": n["v_documento"]},
             "comprador": {"id_participante": n["c_id"], "nome": n["c_nome"], "documento": n["c_documento"]},
             "itens": itens.get(n["id_nota"], [])}
            for n in notas
        ]


# ---------------------------------------------------------------------------
# Escrita (Elasticsearch)
# ---------------------------------------------------------------------------
def montar_acoes(documentos: list[dict], versao: int) -> list[dict]:
    return [{"_op_type": "index", "_index": config.ES_INDEX, "_id": str(d["id_nota"]), "_source": d,
             "version": versao, "version_type": "external"} for d in documentos]


def enviar_lote(es, acoes: list[dict]) -> tuple[int, int, list[int]]:
    """Um bulk. Devolve (gravados, conflitos_de_versao, ids_rejeitados). Falha de transporte propaga.
    409 = o documento já está nessa versão (carga refeita): conta como gravado."""
    gravados, erros = helpers.bulk(es, acoes, chunk_size=max(1, len(acoes)), raise_on_error=False,
                                   max_retries=3, initial_backoff=2, max_backoff=30)
    conflitos, rejeitados = 0, []
    for erro in erros:
        resposta = next(iter(erro.values()))
        if resposta.get("status") == 409:
            conflitos += 1
        else:
            rejeitados.append(int(resposta["_id"]))
            log.warning("nota %s rejeitada pelo Elasticsearch: %s", resposta.get("_id"), resposta.get("error"))
    return gravados, conflitos, rejeitados


def _config_do_indice(es) -> dict:
    atual = es.indices.get_settings(index=config.ES_INDEX)[config.ES_INDEX]["settings"]["index"]
    return {"refresh_interval": atual.get("refresh_interval"),
            "number_of_replicas": atual.get("number_of_replicas")}


def _aplicar_config(es, valores: dict) -> None:
    es.indices.put_settings(index=config.ES_INDEX, settings={"index": valores})


def _enviar_todos(conn, es, v0: int, lote: int, threads: int) -> dict:
    """Lê os lotes e os envia com no máximo `threads` requisições em voo."""
    resumo = {"lidas": 0, "gravados": 0, "conflitos": 0, "rejeitados": []}
    pendentes = set()

    def somar(futuros):
        for futuro in futuros:
            gravados, conflitos, rejeitados = futuro.result()       # propaga falha de transporte
            resumo["gravados"] += gravados
            resumo["conflitos"] += conflitos
            resumo["rejeitados"] += rejeitados

    inicio = time.monotonic()
    with ThreadPoolExecutor(max_workers=threads) as pool:
        try:
            for documentos in lotes_de_documentos(conn, lote):
                resumo["lidas"] += len(documentos)
                pendentes.add(pool.submit(enviar_lote, es, montar_acoes(documentos, v0)))
                while len(pendentes) >= threads * 2:                # limita a memória
                    prontos, pendentes = wait(pendentes, return_when=FIRST_COMPLETED)
                    somar(prontos)
                log.info("carga em massa: %s notas lidas (%.0fs)", resumo["lidas"], time.monotonic() - inicio)
            somar(wait(pendentes)[0])
        except BaseException:
            for futuro in pendentes:
                futuro.cancel()
            raise
    return resumo


# ---------------------------------------------------------------------------
# Fechamento (outbox)
# ---------------------------------------------------------------------------
def fechar_outbox(db_path, v0: int, rejeitados: list[int]) -> None:
    """Rejeitadas voltam como eventos (id > V0, seguem pela fila); o resto até V0 fica aplicado."""
    with closing(outbox.conectar(db_path)) as conn, conn:
        outbox.registrar_eventos(conn, "nota.criada", rejeitados)
        conn.execute("UPDATE outbox_evento SET aplicado_em = datetime('now'), falhou_em = NULL, erro = NULL "
                     "WHERE id <= ? AND aplicado_em IS NULL", (v0,))


def executar(db_path=None, es=None, *, lote: int | None = None, threads: int | None = None) -> dict:
    """Faz a carga completa e devolve o resumo. Quem chama marca `carga_em_andamento` antes; ela é
    limpa aqui só quando tudo terminou."""
    es = es or odm.get_client()
    lote, threads = lote or LOTE, threads or THREADS
    odm.garantir_indice(es)
    inicio = time.monotonic()
    configuracao_salva = controle.ler("carga_config_original", db_path=db_path)
    if configuracao_salva:
        original = json.loads(configuracao_salva)
    else:
        original = _config_do_indice(es)
        controle.gravar("carga_config_original", json.dumps(original), db_path)
    try:
        _aplicar_config(es, {"refresh_interval": "-1", "number_of_replicas": 0})
        conexao, v0 = abrir_snapshot(db_path)
        with closing(conexao) as conn:
            total = conn.execute("SELECT COUNT(*) FROM nota_fiscal").fetchone()[0]
            log.info("carga em massa: %s notas, versão V0=%s, lotes de %s, %s threads", total, v0, lote, threads)
            resumo = _enviar_todos(conn, es, v0, lote, threads)
    finally:
        _aplicar_config(es, original)
        controle.gravar("carga_config_original", "", db_path)
    es.indices.refresh(index=config.ES_INDEX)
    no_elastic = es.count(index=config.ES_INDEX)["count"]
    if resumo["lidas"] != total:
        raise RuntimeError(f"Leitura incompleta da carga em massa: {resumo['lidas']} de {total} notas do SQLite.")
    esperado = total - len(resumo["rejeitados"])
    if no_elastic < esperado:
        raise RuntimeError(
            f"Contagem incompleta da carga em massa: Elasticsearch={no_elastic}, mínimo esperado={esperado}."
        )
    if no_elastic > esperado:
        # T7.11: só a contagem MENOR falha. Acima do esperado é aceito: durante a carga o consumidor pode ter
        # gravado eventos posteriores a V0 (notas novas), e a reconciliação da próxima subida corrige o resto.
        log.warning("Contagem acima do esperado (T7.11): Elasticsearch=%s, esperado=%s; carga aceita.",
                    no_elastic, esperado)
    fechar_outbox(db_path, v0, resumo["rejeitados"])
    controle.gravar("carga_em_andamento", 0, db_path)
    resumo.update(versao=v0, total=total, no_elastic=no_elastic, segundos=round(time.monotonic() - inicio, 1))
    log.info("carga em massa concluída: %s", {k: (len(v) if isinstance(v, list) else v) for k, v in resumo.items()})
    return resumo
