"""
Transactional Outbox no SQLite.

COMO FUNCIONA
  * Tabela `outbox_evento` + TRIGGERS nas tabelas de negócio. Quando qualquer programa (Desktop,
    scripts, o próprio sync inverso) faz INSERT/UPDATE/DELETE, o SQLite grava a linha do outbox
    NA MESMA TRANSAÇÃO. Se o commit acontecer, o evento existe; se der rollback, some junto.
    Assim o Desktop MVC não precisa conhecer RabbitMQ nem chamar nada (zero acoplamento).
  * A linha do outbox guarda só a INTENÇÃO (tipo + id da nota). O documento completo é montado
    pelo publicador no momento da publicação (`montar_documento_nota`), já com itens finais.
  * `publicado_em` NULL = pendente. O publicador marca depois que o RabbitMQ confirmou.

Instalar (uma vez por banco; é idempotente):   python -m src.integracao.outbox --instalar
"""
import argparse
import sqlite3
from collections import OrderedDict

from src import config

_MS = ("(CAST(strftime('%s','now') AS INTEGER) * 1000 "
       "+ CAST(substr(strftime('%f','now'), 4, 3) AS INTEGER))")


def _inserir(tipo: str, id_expr: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"VALUES (lower(hex(randomblob(16))), '{tipo}', {id_expr}, {_MS});")


def _inserir_para_varias(tipo: str, select_ids: str) -> str:
    return (f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"SELECT lower(hex(randomblob(16))), '{tipo}', id_nota, {_MS} FROM ({select_ids});")


DDL = [
    """CREATE TABLE IF NOT EXISTS outbox_evento (
         id            INTEGER PRIMARY KEY AUTOINCREMENT,
         event_id      TEXT    NOT NULL UNIQUE,
         event_type    TEXT    NOT NULL,
         aggregate_id  INTEGER NOT NULL,
         criado_em_ms  INTEGER NOT NULL,
         publicado_em  TEXT)""",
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
]


def instalar(db_path=None) -> None:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path))
    try:
        with conn:
            for comando in DDL:
                conn.execute(comando)
    finally:
        conn.close()


def conectar(db_path=None) -> sqlite3.Connection:
    conn = sqlite3.connect(config.exigir_banco_relacional(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ---------------------------------------------------------------------------
# Leitura / agrupamento
# ---------------------------------------------------------------------------
def buscar_pendentes(conn, limite: int = 500) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM outbox_evento WHERE publicado_em IS NULL ORDER BY id LIMIT ?", (limite,)
    ).fetchall()


def agrupar_por_nota(linhas) -> list[dict]:
    """Junta as linhas pendentes da MESMA nota em um único evento (nota criada com 3 itens gera 4
    linhas, mas só 1 evento `nota.criada`). Regras:
      * a última linha define o evento; se for `nota.excluida`, vale a exclusão;
      * senão, se alguma linha do grupo for `nota.criada`, o evento é `criada`; senão `atualizada`.
    Cada grupo traz: aggregate_id, event_type, event_id e criado_em_ms (da última linha) e `ids`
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
        resultado.append({"aggregate_id": aggregate_id, "event_type": tipo,
                          "event_id": ultima["event_id"], "criado_em_ms": ultima["criado_em_ms"],
                          "ids": [g["id"] for g in grupo]})
    return resultado


def marcar_publicados(conn, ids: list[int]) -> None:
    if not ids:
        return
    marcas = ",".join("?" * len(ids))
    with conn:
        conn.execute(f"UPDATE outbox_evento SET publicado_em = datetime('now') WHERE id IN ({marcas})", ids)


def registrar_evento(conn, tipo: str, id_nota: int) -> None:
    """Enfileira manualmente um evento (usado pela reconciliação para corrigir divergências)."""
    with conn:
        conn.execute(
            f"INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
            f"VALUES (lower(hex(randomblob(16))), ?, ?, {_MS})", (tipo, id_nota))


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
    return {"id_nota": nota["id_nota"], "origem": "relacional",
            "data_emissao": nota["data_emissao"], "valor_total": nota["valor_total"],
            "vendedor": participante(nota["id_vendedor"]),
            "comprador": participante(nota["id_comprador"]), "itens": itens}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Outbox transacional (SQLite)")
    ap.add_argument("--instalar", action="store_true", help="cria a tabela e os triggers")
    ap.add_argument("--status", action="store_true", help="mostra quantos eventos estão pendentes")
    a = ap.parse_args()
    if a.instalar:
        instalar()
        print("[outbox] tabela e triggers instalados em", config.DB_RELACIONAL_PATH)
    if a.status:
        c = conectar()
        print("[outbox] pendentes:", c.execute(
            "SELECT COUNT(*) FROM outbox_evento WHERE publicado_em IS NULL").fetchone()[0])
