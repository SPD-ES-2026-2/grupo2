"""
Camada de persistência relacional (CRUD) — versão SQL puro (sqlite3).
- Integrante 3: consome estas funções na interface Desktop MVC.
- Integrante 4: refatora para SQLAlchemy (models.py) MANTENDO nomes, parâmetros e retornos.
- Integrante 6: testa o contrato abaixo.

CONTRATO
  create_*   -> id gerado (participante/produto/nota_fiscal) ou None (item_nota)
  read_*     -> dict | None (busca por id);  read_<plural> -> list[dict]
  update_*   -> True se alterou, False se o registro não existe
                (parâmetros None = "não alterar aquele campo")
  delete_*   -> True se apagou, False se não existia
  Violação de integridade (FK, NOT NULL, PK duplicada) -> ErroIntegridade.

quantidade e valor_unitario são VARCHAR no banco: sempre str.
"""
import sqlite3
from contextlib import contextmanager

from src.persistencia.models import DB_PATH  # testes: monkeypatch.setattr(orm, "DB_PATH", ...)


class ErroIntegridade(Exception):
    """FK violada, NOT NULL ausente, chave duplicada etc."""


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _conexao():
    """Commit no sucesso, rollback no erro, fecha sempre."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as e:
        conn.rollback()
        raise ErroIntegridade(str(e)) from e
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _dict(row):
    return dict(row) if row is not None else None


# =========================================================================
# PARTICIPANTE
# =========================================================================
def create_participante(nome: str, documento: str) -> int:
    with _conexao() as con:
        cur = con.execute("INSERT INTO participante (nome, documento) VALUES (?, ?)", (nome, documento))
        return cur.lastrowid


def read_participante(id_participante: int) -> dict | None:
    with _conexao() as con:
        return _dict(con.execute(
            "SELECT id_participante, nome, documento FROM participante WHERE id_participante = ?",
            (id_participante,)).fetchone())


def read_participantes(limit: int = 100, offset: int = 0, busca: str | None = None) -> list[dict]:
    """`busca` filtra por trecho do nome ou do documento (LIKE)."""
    like = f"%{busca}%" if busca else None
    with _conexao() as con:
        rows = con.execute(
            """SELECT id_participante, nome, documento FROM participante
               WHERE (? IS NULL OR nome LIKE ? OR documento LIKE ?)
               ORDER BY id_participante LIMIT ? OFFSET ?""",
            (like, like, like, limit, offset)).fetchall()
        return [dict(r) for r in rows]


def update_participante(id_participante: int, nome: str | None = None, documento: str | None = None) -> bool:
    with _conexao() as con:
        cur = con.execute(
            """UPDATE participante SET nome = COALESCE(?, nome), documento = COALESCE(?, documento)
               WHERE id_participante = ?""",
            (nome, documento, id_participante))
        return cur.rowcount > 0


def delete_participante(id_participante: int) -> bool:
    """ErroIntegridade se ainda for vendedor/comprador de alguma nota."""
    with _conexao() as con:
        cur = con.execute("DELETE FROM participante WHERE id_participante = ?", (id_participante,))
        return cur.rowcount > 0


# =========================================================================
# PRODUTO
# =========================================================================
def create_produto(nome_produto: str | None, gtin: str | None, unidade: str) -> int:
    with _conexao() as con:
        cur = con.execute("INSERT INTO produto (nome_produto, gtin, unidade) VALUES (?, ?, ?)",
                          (nome_produto, gtin, unidade))
        return cur.lastrowid


def read_produto(id_produto: int) -> dict | None:
    with _conexao() as con:
        return _dict(con.execute(
            "SELECT id_produto, nome_produto, gtin, unidade FROM produto WHERE id_produto = ?",
            (id_produto,)).fetchone())


def read_produtos(limit: int = 100, offset: int = 0, busca: str | None = None) -> list[dict]:
    """`busca` filtra por trecho do nome_produto ou do gtin (LIKE)."""
    like = f"%{busca}%" if busca else None
    with _conexao() as con:
        rows = con.execute(
            """SELECT id_produto, nome_produto, gtin, unidade FROM produto
               WHERE (? IS NULL OR nome_produto LIKE ? OR gtin LIKE ?)
               ORDER BY id_produto LIMIT ? OFFSET ?""",
            (like, like, like, limit, offset)).fetchall()
        return [dict(r) for r in rows]


def update_produto(id_produto: int, nome_produto: str | None = None, gtin: str | None = None,
                   unidade: str | None = None) -> bool:
    """None = não alterar (não dá para limpar gtin/nome por aqui)."""
    with _conexao() as con:
        cur = con.execute(
            """UPDATE produto SET nome_produto = COALESCE(?, nome_produto),
                                  gtin = COALESCE(?, gtin), unidade = COALESCE(?, unidade)
               WHERE id_produto = ?""",
            (nome_produto, gtin, unidade, id_produto))
        return cur.rowcount > 0


def delete_produto(id_produto: int) -> bool:
    """ErroIntegridade se o produto estiver em algum item de nota."""
    with _conexao() as con:
        cur = con.execute("DELETE FROM produto WHERE id_produto = ?", (id_produto,))
        return cur.rowcount > 0


# =========================================================================
# NOTA FISCAL (+ itens)
# =========================================================================
_CAMPOS_ITEM = ("id_produto", "quantidade", "valor_unitario", "valor_total")


def create_nota_fiscal(data_emissao: str, valor_total: float, id_vendedor: int, id_comprador: int,
                       itens: list[dict] | None = None) -> int:
    """Cria a nota e seus itens na MESMA transação (tudo ou nada). data_emissao = 'AAAA-MM-DD'.
    Cada item: {id_produto, quantidade, valor_unitario, valor_total}."""
    itens = itens or []
    for it in itens:
        faltando = [c for c in _CAMPOS_ITEM if c not in it]
        if faltando:
            raise ValueError(f"Item sem os campos: {', '.join(faltando)}")
    with _conexao() as con:
        cur = con.execute(
            """INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador)
               VALUES (?, ?, ?, ?)""",
            (data_emissao, valor_total, id_vendedor, id_comprador))
        id_nota = cur.lastrowid
        con.executemany(
            """INSERT INTO item_nota (id_nota, id_produto, quantidade, valor_unitario, valor_total)
               VALUES (?, ?, ?, ?, ?)""",
            [(id_nota, it["id_produto"], str(it["quantidade"]), str(it["valor_unitario"]),
              it["valor_total"]) for it in itens])
        return id_nota


def read_nota_fiscal(id_nota: int) -> dict | None:
    with _conexao() as con:
        return _dict(con.execute(
            """SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador
               FROM nota_fiscal WHERE id_nota = ?""", (id_nota,)).fetchone())


def read_nota_fiscal_completa(id_nota: int) -> dict | None:
    """Nota + vendedor + comprador + itens (com dados do produto), para telas de detalhe."""
    with _conexao() as con:
        nota = con.execute(
            """SELECT n.id_nota, n.data_emissao, n.valor_total,
                      v.id_participante AS id_vendedor,  v.nome AS nome_vendedor,
                      v.documento AS documento_vendedor,
                      c.id_participante AS id_comprador, c.nome AS nome_comprador,
                      c.documento AS documento_comprador
               FROM nota_fiscal n
               JOIN participante v ON v.id_participante = n.id_vendedor
               JOIN participante c ON c.id_participante = n.id_comprador
               WHERE n.id_nota = ?""", (id_nota,)).fetchone()
        if nota is None:
            return None
        itens = con.execute(
            """SELECT i.id_produto, p.nome_produto, p.gtin, p.unidade,
                      i.quantidade, i.valor_unitario, i.valor_total
               FROM item_nota i JOIN produto p ON p.id_produto = i.id_produto
               WHERE i.id_nota = ? ORDER BY i.id_produto""", (id_nota,)).fetchall()
        resultado = dict(nota)
        resultado["itens"] = [dict(i) for i in itens]
        return resultado


def read_notas_fiscais(limit: int = 100, offset: int = 0, data_inicial: str | None = None,
                       data_final: str | None = None) -> list[dict]:
    """Datas 'AAAA-MM-DD' inclusivas; None = sem limite naquele lado. Não traz os itens."""
    with _conexao() as con:
        rows = con.execute(
            """SELECT id_nota, data_emissao, valor_total, id_vendedor, id_comprador
               FROM nota_fiscal
               WHERE (? IS NULL OR data_emissao >= ?) AND (? IS NULL OR data_emissao <= ?)
               ORDER BY data_emissao, id_nota LIMIT ? OFFSET ?""",
            (data_inicial, data_inicial, data_final, data_final, limit, offset)).fetchall()
        return [dict(r) for r in rows]


def update_nota_fiscal(id_nota: int, data_emissao: str | None = None, valor_total: float | None = None,
                       id_vendedor: int | None = None, id_comprador: int | None = None) -> bool:
    with _conexao() as con:
        cur = con.execute(
            """UPDATE nota_fiscal SET data_emissao = COALESCE(?, data_emissao),
                                      valor_total  = COALESCE(?, valor_total),
                                      id_vendedor  = COALESCE(?, id_vendedor),
                                      id_comprador = COALESCE(?, id_comprador)
               WHERE id_nota = ?""",
            (data_emissao, valor_total, id_vendedor, id_comprador, id_nota))
        return cur.rowcount > 0


def delete_nota_fiscal(id_nota: int) -> bool:
    """Apaga os itens e depois a nota, na mesma transação."""
    with _conexao() as con:
        con.execute("DELETE FROM item_nota WHERE id_nota = ?", (id_nota,))
        cur = con.execute("DELETE FROM nota_fiscal WHERE id_nota = ?", (id_nota,))
        return cur.rowcount > 0


# =========================================================================
# ITEM_NOTA (PK composta: id_nota + id_produto)
# =========================================================================
def create_item_nota(id_nota: int, id_produto: int, quantidade: str, valor_unitario: str,
                     valor_total: float) -> None:
    with _conexao() as con:
        con.execute(
            """INSERT INTO item_nota (id_nota, id_produto, quantidade, valor_unitario, valor_total)
               VALUES (?, ?, ?, ?, ?)""",
            (id_nota, id_produto, str(quantidade), str(valor_unitario), valor_total))


def read_item_nota(id_nota: int, id_produto: int) -> dict | None:
    with _conexao() as con:
        return _dict(con.execute(
            """SELECT id_nota, id_produto, quantidade, valor_unitario, valor_total
               FROM item_nota WHERE id_nota = ? AND id_produto = ?""",
            (id_nota, id_produto)).fetchone())


def read_itens_nota(id_nota: int | None = None, limit: int = 500, offset: int = 0) -> list[dict]:
    """id_nota=None devolve itens de todas as notas."""
    with _conexao() as con:
        rows = con.execute(
            """SELECT id_nota, id_produto, quantidade, valor_unitario, valor_total
               FROM item_nota WHERE (? IS NULL OR id_nota = ?)
               ORDER BY id_nota, id_produto LIMIT ? OFFSET ?""",
            (id_nota, id_nota, limit, offset)).fetchall()
        return [dict(r) for r in rows]


def update_item_nota(id_nota: int, id_produto: int, quantidade: str | None = None,
                     valor_unitario: str | None = None, valor_total: float | None = None) -> bool:
    with _conexao() as con:
        cur = con.execute(
            """UPDATE item_nota SET quantidade = COALESCE(?, quantidade),
                                    valor_unitario = COALESCE(?, valor_unitario),
                                    valor_total = COALESCE(?, valor_total)
               WHERE id_nota = ? AND id_produto = ?""",
            (None if quantidade is None else str(quantidade),
             None if valor_unitario is None else str(valor_unitario),
             valor_total, id_nota, id_produto))
        return cur.rowcount > 0


def delete_item_nota(id_nota: int, id_produto: int) -> bool:
    with _conexao() as con:
        cur = con.execute("DELETE FROM item_nota WHERE id_nota = ? AND id_produto = ?",
                          (id_nota, id_produto))
        return cur.rowcount > 0
