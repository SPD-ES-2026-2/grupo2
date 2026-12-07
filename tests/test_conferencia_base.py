"""Conferência da base contra RN01, RN03 e RN08 (T1.3, integrante 1)."""

import hashlib
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from database.scripts import conferir_base, inicializar_banco

ESQUEMA = Path(__file__).with_name("schema_teste.sql").read_text(encoding="utf-8")


def _criar(caminho, esquema=ESQUEMA):
    with closing(sqlite3.connect(caminho)) as conn:
        conn.executescript(esquema)
    return caminho


def _nota_valida(conn, id_nota=1):
    """Duas notas de 2 itens cada, tudo conforme: 3 x 10,00 = 30,00 e 2 x 5,50 = 11,00 (total 41,00)."""
    conn.executemany("INSERT OR IGNORE INTO participante (id_participante, nome, documento) VALUES (?, ?, ?)",
                     [(1, "A", "1"), (2, "B", "2")])
    conn.executemany("INSERT OR IGNORE INTO produto (id_produto, nome_produto, unidade) VALUES (?, ?, 'UN')",
                     [(1, "P1"), (2, "P2")])
    conn.execute("INSERT INTO nota_fiscal (id_nota, data_emissao, valor_total, id_vendedor, id_comprador) "
                 "VALUES (?, '2026-01-01', 41.0, 1, 2)", (id_nota,))
    conn.executemany("INSERT INTO item_nota VALUES (?, ?, ?, ?, ?)",
                     [(id_nota, 1, "3", "10.00", 30.0), (id_nota, 2, "2", "5.50", 11.0)])


def _violacoes(resultado):
    return {regra: dados["violacoes"] for regra, dados in resultado["regras"].items() if dados["violacoes"]}


# --- RN08: o cálculo de referência ---------------------------------------------------------------------

@pytest.mark.parametrize("quantidade, unitario, esperado", [
    ("3", "10.555", "31.67"),     # CA06: 31,665 sobe para 31,67
    ("3", "10.554", "31.66"),
    ("1", "0.025", "0.03"),       # meio para cima (o arredondamento "do banco" daria 0,02)
    ("1", "0.015", "0.02"),
    ("6", "2419.32", "14515.92"),
    ("0.5", "3", "1.50"),
    ("1", "0", "0.00"),
])
def test_total_do_item_arredonda_meio_para_cima(quantidade, unitario, esperado):
    assert conferir_base.calcular_total_item(quantidade, unitario) == Decimal(esperado)


# --- a base de demonstração ----------------------------------------------------------------------------

def test_base_de_demonstracao_esta_de_acordo_com_rn01_rn03_e_rn08(tmp_path):
    banco = tmp_path / "db_relacional"
    inicializar_banco.inicializar_banco(banco)

    resultado = conferir_base.conferir(banco)

    assert resultado["totais"] == {"notas": 33699, "itens": 101308, "participantes": 33699, "produtos": 235,
                                   "notas_com_mesmo_vendedor_e_comprador": 0}
    assert _violacoes(resultado) == {}
    assert resultado["conforme"] is True


def test_conferir_nao_altera_o_banco(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
    antes = hashlib.sha256(banco.read_bytes()).hexdigest()

    conferir_base.conferir(banco)

    assert hashlib.sha256(banco.read_bytes()).hexdigest() == antes


def test_conferir_nao_cria_arquivo_quando_o_banco_nao_existe(tmp_path):
    with pytest.raises(FileNotFoundError, match="inicializar_banco"):
        conferir_base.conferir(tmp_path / "ausente")
    assert not (tmp_path / "ausente").exists()


# --- violações detectadas ------------------------------------------------------------------------------

def test_base_pequena_conforme_nao_tem_violacao(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn, 1)
        _nota_valida(conn, 2)
    assert conferir_base.conferir(banco)["conforme"] is True


def test_detecta_nota_sem_item_e_sem_vendedor_ou_comprador(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn, 1)
        conn.execute("INSERT INTO nota_fiscal VALUES (2, '2026-01-02', 0, 1, 2)")        # sem nenhum item
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("INSERT INTO nota_fiscal VALUES (3, '2026-01-03', 0, 1, 99)")       # comprador inexistente

    resultado = conferir_base.conferir(banco)

    assert _violacoes(resultado) == {"RN01.vendedor_comprador": 1, "RN01.pelo_menos_1_item": 2}
    assert resultado["regras"]["RN01.vendedor_comprador"]["exemplos"] == [
        {"id_nota": 3, "id_vendedor": 1, "id_comprador": 99}]
    assert resultado["conforme"] is False


def test_detecta_total_do_item_e_da_nota_divergentes(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn, 1)
        _nota_valida(conn, 2)
        conn.execute("UPDATE item_nota SET valor_total = 31.0 WHERE id_nota = 1 AND id_produto = 1")   # item errado
        conn.execute("UPDATE nota_fiscal SET valor_total = 40.0 WHERE id_nota = 2")                    # nota errada

    resultado = conferir_base.conferir(banco)

    assert _violacoes(resultado) == {"RN08.valor_total_do_item": 1, "RN08.valor_total_da_nota": 2}
    assert resultado["regras"]["RN08.valor_total_do_item"]["exemplos"] == [{
        "id_nota": 1, "id_produto": 1, "quantidade": "3", "valor_unitario": "10.00",
        "gravado": 31.0, "esperado": "30.00"}]
    notas = {e["id_nota"] for e in resultado["regras"]["RN08.valor_total_da_nota"]["exemplos"]}
    assert notas == {1, 2}    # a nota 1 também: com o item errado (31,00) a soma dos itens gravados passou a 42,00


def test_aceita_so_erro_de_representacao_do_float(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
        conn.execute("UPDATE item_nota SET valor_total = 30.000000001 WHERE id_produto = 1")
    assert conferir_base.conferir(banco)["conforme"] is True


def test_detecta_valores_que_nao_sao_numeros(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
        conn.execute("UPDATE item_nota SET quantidade = 'tres' WHERE id_produto = 1")

    resultado = conferir_base.conferir(banco)

    # o item ilegível é relatado uma vez; a nota não vira falso positivo de RN08 por causa dele
    assert _violacoes(resultado) == {"RN08.valores_nao_numericos": 1}


def test_detecta_item_repetido_e_falta_de_chave_unica(tmp_path):
    esquema_sem_chave = ESQUEMA.replace("PRIMARY KEY (id_nota, id_produto),", "")
    assert esquema_sem_chave != ESQUEMA
    banco = _criar(tmp_path / "db", esquema_sem_chave)
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
        conn.execute("INSERT INTO item_nota VALUES (1, 1, '1', '1.00', 1.0)")     # mesmo produto de novo

    resultado = conferir_base.conferir(banco)

    assert resultado["regras"]["RN03.chave_unica"]["violacoes"] == 1
    assert resultado["regras"]["RN03.item_duplicado"]["exemplos"] == [{"id_nota": 1, "id_produto": 1, "vezes": 2}]


def test_o_esquema_do_projeto_impoe_a_chave_unica_do_item(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO item_nota VALUES (1, 1, '1', '1.00', 1.0)")


def test_amostra_de_exemplos_e_limitada_mas_a_contagem_e_total(tmp_path):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        conn.executemany("INSERT INTO participante (nome, documento) VALUES (?, '1')", [("A",), ("B",)])
        conn.executemany("INSERT INTO nota_fiscal VALUES (?, '2026-01-01', 0, 1, 2)", [(n,) for n in range(1, 26)])

    dados = conferir_base.conferir(banco)["regras"]["RN01.pelo_menos_1_item"]

    assert dados["violacoes"] == 25
    assert len(dados["exemplos"]) == conferir_base.EXEMPLOS_POR_REGRA


# --- linha de comando ----------------------------------------------------------------------------------

def test_linha_de_comando_devolve_codigo_de_saida(tmp_path, capsys):
    conforme = _criar(tmp_path / "ok")
    with closing(sqlite3.connect(conforme)) as conn, conn:
        _nota_valida(conn)
    com_erro = _criar(tmp_path / "erro")
    with closing(sqlite3.connect(com_erro)) as conn, conn:
        conn.executemany("INSERT INTO participante (nome, documento) VALUES (?, '1')", [("A",), ("B",)])
        conn.execute("INSERT INTO nota_fiscal VALUES (1, '2026-01-01', 0, 1, 2)")

    assert conferir_base.main(["--banco", str(conforme)]) == 0
    assert "de acordo com RN01, RN03 e RN08" in capsys.readouterr().out
    assert conferir_base.main(["--banco", str(com_erro)]) == 1
    assert "[ERRO] RN01.pelo_menos_1_item: 1 violação" in capsys.readouterr().out
    assert conferir_base.main(["--banco", str(tmp_path / "ausente")]) == 2
    assert "inicializar_banco" in capsys.readouterr().err


def test_saida_json_e_valida(tmp_path, capsys):
    banco = _criar(tmp_path / "db")
    with closing(sqlite3.connect(banco)) as conn, conn:
        _nota_valida(conn)
    assert conferir_base.main(["--banco", str(banco), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["conforme"] is True
