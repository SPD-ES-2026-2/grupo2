"""
Transactional Outbox no SQLite.

COMO FUNCIONA
  * Tabela `outbox_evento` + TRIGGERS nas tabelas de negócio. Quando qualquer programa (Desktop,
    scripts, o próprio sync inverso) faz INSERT/UPDATE/DELETE, o SQLite grava a linha do outbox
    NA MESMA TRANSAÇÃO. Se o commit acontecer, o evento existe; se der rollback, some junto.
    Assim o Desktop MVC não precisa conhecer RabbitMQ nem chamar nada (zero acoplamento).
  * A linha do outbox guarda só a INTENÇÃO (tipo + id da nota). O documento completo é montado
    pelo publicador no momento da publicação (`montar_documento_nota`), já com itens finais.
  * `publicado_em`: o RabbitMQ confirmou o recebimento.
  * `aplicado_em`:  o consumidor gravou no Elasticsearch. NULL (sem falha) = pendente.
  * `falhou_em`:    a mensagem foi para a DLQ. Pode ser reenviada.
  * O `id` da linha é a VERSÃO do evento: sempre crescente, nunca empata.

A instalação é feita automaticamente por `controle.preparar_banco` (idempotente), ao iniciar o servidor.
Consulta:   python -m src.integracao.outbox --status
"""
import argparse
import sqlite3
from collections import OrderedDict
from contextlib import closing

from src import config

_MS = ("(CAST(strftime('%s','now') AS INTEGER) * 1000 "
       "+ CAST(substr(strftime('%f','now'), 4, 3) AS INTEGER))")


def _inserir(tipo: str, id_expr: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"VALUES (lower(hex(randomblob(16))), '{tipo}', {id_expr}, {_MS});")


def _inserir_para_varias(tipo: str, select_ids: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"SELECT lower(hex(randomblob(16))), '{tipo}', id_nota, {_MS} FROM ({select_ids});")


COLUNAS_DE_FALHA = ("aplicado_em", "falhou_em", "erro")

DDL = [
    """CREATE TABLE IF NOT EXISTS outbox_evento (
         id            INTEGER PRIMARY KEY AUTOINCREMENT,
         event_id      TEXT    NOT NULL UNIQUE,
         event_type    TEXT    NOT NULL,
         aggregate_id  INTEGER NOT NULL,
         criado_em_ms  INTEGER NOT NULL,
         publicado_em  TEXT,
         aplicado_em   TEXT,
         falhou_em     TEXT,
         erro          TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_outbox_pendentes ON outbox_evento (publicado_em, id)",
    # --- nota_fiscal
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_ins AFTER INSERT ON nota_fiscal BEGIN "
    f"{_inserir('nota.criada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_upd AFTER UPDATE ON nota_fiscal BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_nota_del AFTER DELETE ON nota_fiscal BEGIN "
    f"{_inserir('nota.excluida', 'OLD.id_nota')} END",
    # --- item_nota (mexer num item = a nota foi atualizada)
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_ins AFTER INSERT ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_upd AFTER UPDATE ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'NEW.id_nota')} END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_item_del AFTER DELETE ON item_nota BEGIN "
    f"{_inserir('nota.atualizada', 'OLD.id_nota')} END",
    # --- participante/produto alterados: todas as notas que os usam mudaram
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_part_upd AFTER UPDATE ON participante BEGIN "
    + _inserir_para_varias("nota.atualizada",
                           "SELECT id_nota FROM nota_fiscal "
                           "WHERE id_vendedor = NEW.id_participante OR id_comprador = NEW.id_participante")
    + " END",
    f"CREATE TRIGGER IF NOT EXISTS trg_outbox_prod_upd AFTER UPDATE ON produto BEGIN "
    + _inserir_para_varias("nota.atualizada",
                           "SELECT DISTINCT id_nota FROM item_nota WHERE id_produto = NEW.id_produto")
    + " END",
    "CREATE INDEX IF NOT EXISTS ix_outbox_abertos ON outbox_evento (aggregate_id) WHERE aplicado_em IS NULL",
]


def _garantir_colunas_de_falha(conn: sqlite3.Connection) -> None:
    existentes = {linha[1] for linha in conn.execute("PRAGMA table_info(outbox_evento)")}
    for coluna in COLUNAS_DE_FALHA:
        if coluna not in existentes:
            conn.execute(f"ALTER TABLE outbox_evento ADD COLUMN {coluna} TEXT")


def instalar(db_path=None) -> None:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(DDL[0])
            _garantir_colunas_de_falha(conn)   # antes do índice parcial, que usa `aplicado_em`
            for comando in DDL[1:]:
                conn.execute(comando)
            # A primeira alteração precisa superar a versão 1 de uma carga com outbox vazio.
            conn.execute("UPDATE sqlite_sequence SET seq = 1 WHERE name = 'outbox_evento' AND seq < 1")
            conn.execute("INSERT INTO sqlite_sequence(name, seq) SELECT 'outbox_evento', 1 "
                         "WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'outbox_evento')")
    finally:
        conn.close()


def conectar(db_path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path), timeout=config.SQLITE_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ---------------------------------------------------------------------------
# Leitura / agrupamento
# ---------------------------------------------------------------------------
def buscar_pendentes(conn, limite: int = 500) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM outbox_evento WHERE publicado_em IS NULL AND aplicado_em IS NULL "
        "AND falhou_em IS NULL ORDER BY id LIMIT ?", (limite,)
    ).fetchall()


def agrupar_por_nota(linhas) -> list[dict]:
    """Junta as linhas pendentes da MESMA nota em um único evento (nota criada com 3 itens gera 4
    linhas, mas só 1 evento `nota.criada`). Regras:
      * a última linha define o evento; se for `nota.excluida`, vale a exclusão;
      * senão, se alguma linha do grupo for `nota.criada`, o evento é `criada`; senão `atualizada`.
    Cada grupo traz: aggregate_id, event_type, event_id, versao e criado_em_ms (da última linha) e `ids`
    (todas as linhas do outbox cobertas, para marcar como publicadas)."""
    grupos: "OrderedDict[int, list]" = OrderedDict()
    for linha in linhas:
        grupos.setdefault(linha["aggregate_id"], []).append(linha)
    resultado = []
    for aggregate_id, grupo in grupos.items():
        ultima = grupo[-1]
        if ultima["event_type"] == "nota.excluida":
            tipo = "nota.excluida"
        elif any(g["event_type"] == "nota.criada" for g in grupo):
            tipo = "nota.criada"
        else:
            tipo = "nota.atualizada"
        resultado.append({"aggregate_id": aggregate_id, "event_type": tipo, "versao": ultima["id"],
                          "event_id": ultima["event_id"], "criado_em_ms": ultima["criado_em_ms"],
                          "ids": [g["id"] for g in grupo]})
    return resultado


def marcar_publicados(conn, ids: list[int]) -> None:
    if not ids:
        return
    marcas = ",".join("?" * len(ids))
    with conn:
        conn.execute(f"UPDATE outbox_evento SET publicado_em = datetime('now') WHERE id IN ({marcas})", ids)


def registrar_eventos(conn, tipo: str, ids_nota) -> None:
    """Enfileira eventos (usado pela reconciliação). A transação é de quem chama."""
    conn.executemany(
        f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
        f"VALUES (lower(hex(randomblob(16))), ?, ?, {_MS})", [(tipo, i) for i in ids_nota])


# ---------------------------------------------------------------------------
# Resultado da entrega ao Elasticsearch
# ---------------------------------------------------------------------------
def marcar_aplicados(conn, id_nota, versao: int) -> None:
    """O Elasticsearch já reflete a nota até `versao`: encerra as linhas anteriores e falhas antigas."""
    with conn:
        conn.execute("UPDATE outbox_evento SET aplicado_em = datetime('now'), falhou_em = NULL, erro = NULL "
                     "WHERE aggregate_id = ? AND id <= ? AND aplicado_em IS NULL", (id_nota, versao))


def marcar_falha(conn, id_nota, versao: int, erro: str) -> None:
    with conn:
        conn.execute("UPDATE outbox_evento SET falhou_em = datetime('now'), erro = ? "
                     "WHERE aggregate_id = ? AND id <= ? AND aplicado_em IS NULL",
                     (erro[:500], id_nota, versao))


def reabrir(conn, apenas_falhas: bool = False) -> int:
    """Volta para a fila o que não foi aplicado (ou só o que falhou)."""
    filtro = "aplicado_em IS NULL" + (" AND falhou_em IS NOT NULL" if apenas_falhas else "")
    with conn:
        return conn.execute("UPDATE outbox_evento SET publicado_em = NULL, falhou_em = NULL, erro = NULL "
                            f"WHERE {filtro}").rowcount


def contar_pendentes(conn) -> int:
    """Notas com mudança ainda não aplicada no Elasticsearch (falhas não contam)."""
    return conn.execute("SELECT COUNT(DISTINCT aggregate_id) FROM outbox_evento "
                        "WHERE aplicado_em IS NULL AND falhou_em IS NULL").fetchone()[0]


def listar_falhas(conn, limite: int = 100) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT aggregate_id AS id_nota, MAX(falhou_em) AS falhou_em, erro FROM outbox_evento "
        "WHERE aplicado_em IS NULL AND falhou_em IS NOT NULL GROUP BY aggregate_id "
        "ORDER BY falhou_em DESC LIMIT ?", (limite,))]


def situacao_da_nota(conn, id_nota) -> str:
    """'sincronizada' | 'pendente' | 'falha'."""
    pendentes, falhas = conn.execute(
        "SELECT COUNT(*), COUNT(falhou_em) FROM outbox_evento "
        "WHERE aggregate_id = ? AND aplicado_em IS NULL", (id_nota,)).fetchone()
    if not pendentes:
        return "sincronizada"
    return "falha" if falhas == pendentes else "pendente"


# ---------------------------------------------------------------------------
# Snapshot de UMA nota (mesmo formato de integrador.montar_documentos)
# ---------------------------------------------------------------------------
def montar_documento_nota(conn, id_nota: int) -> dict | None:
    nota = conn.execute(
        "SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador "
        "FROM nota_fiscal WHERE id_nota = ?", (id_nota,)).fetchone()
    if nota is None:
        return None

    def participante(id_p):
        r = conn.execute("SELECT id_participante, nome, documento FROM participante "
                         "WHERE id_participante = ?", (id_p,)).fetchone()
        return dict(r)

    itens = [dict(r) for r in conn.execute(
        """SELECT i.id_produto, p.nome_produto, p.gtin, p.unidade,
                  i.quantidade, i.valor_unitario, i.valor_total
           FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
           WHERE i.id_nota = ? ORDER BY i.id_produto""", (id_nota,))]
    return {"id_nota": nota["id_nota"],
            "data_emissao": nota["data_emissao"], "valor_total": nota["valor_total"],
            "vendedor": participante(nota["id_vendedor"]),
            "comprador": participante(nota["id_comprador"]), "itens": itens}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Outbox transacional (SQLite)")
    ap.add_argument("--instalar", action="store_true", help="prepara o SQLite local")
    ap.add_argument("--status", action="store_true", help="mostra quantas notas estão pendentes")
    a = ap.parse_args()
    if a.instalar:
        from src.integracao import controle

        print("[outbox] tabela e triggers instalados em", controle.preparar_banco())
    if a.status:
        with closing(conectar()) as conn:
            print("[outbox] notas pendentes:", contar_pendentes(conn))
