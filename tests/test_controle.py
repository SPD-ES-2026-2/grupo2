"""Tabelas de controle, modo WAL, espera por bloqueio e pontos de entrada (T1.1 e T1.2, integrante 1)."""

import hashlib
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from database.scripts import inicializar_banco
from src import config
from src.integracao import controle, outbox
from src.persistencia import orm

ESQUEMA = Path(__file__).with_name("schema_teste.sql")


@pytest.fixture
def banco(tmp_path):
    """SQLite temporário com o esquema físico das quatro tabelas (sem outbox nem controle)."""
    caminho = tmp_path / "db_relacional"
    with closing(sqlite3.connect(caminho)) as conn:
        conn.executescript(ESQUEMA.read_text(encoding="utf-8"))
    return caminho


def _consulta(caminho, sql, *args):
    with closing(sqlite3.connect(caminho)) as conn:
        return conn.execute(sql, args).fetchall()


# --- preparar_banco ------------------------------------------------------------------------------------

def test_preparar_banco_cria_tabelas_liga_wal_e_semeia_o_estado(banco):
    assert controle.preparar_banco(banco) == banco

    tabelas = {linha[0] for linha in _consulta(banco, "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"integracao_estado", "processo_sinal", "outbox_evento"} <= tabelas
    assert _consulta(banco, "PRAGMA journal_mode") == [("wal",)]
    estado = dict(_consulta(banco, "SELECT chave, valor FROM integracao_estado"))
    assert {k: v for k, v in estado.items() if k != "banco_id"} == {
        "ativada": "1", "consistente": "0", "forcar_carga": "0", "resincronizar": "0", "carga_em_andamento": "0"}
    assert len(estado["banco_id"]) == 32


def test_preparar_banco_e_idempotente_e_nao_sobrescreve_o_estado_salvo(banco):
    controle.preparar_banco(banco)
    banco_id = controle.ler("banco_id", db_path=banco)
    controle.gravar("ativada", 0, db_path=banco)
    controle.gravar("carga_em_andamento", 1, db_path=banco)
    controle.registrar_sinal("publicador", True, db_path=banco)

    controle.preparar_banco(banco)

    assert controle.ler("ativada", db_path=banco) == "0"
    assert controle.ler("carga_em_andamento", db_path=banco) == "1"
    assert controle.ler("banco_id", db_path=banco) == banco_id
    assert "publicador" in controle.ler_sinais(banco)
    assert _consulta(banco, "PRAGMA journal_mode") == [("wal",)]


def test_cada_copia_do_banco_tem_o_seu_banco_id(tmp_path):
    ids = []
    for nome in ("a", "b"):
        caminho = tmp_path / nome
        with closing(sqlite3.connect(caminho)) as conn:
            conn.executescript(ESQUEMA.read_text(encoding="utf-8"))
        controle.preparar_banco(caminho)
        ids.append(controle.ler("banco_id", db_path=caminho))
    assert ids[0] != ids[1]


def test_preparar_banco_nao_cria_arquivo_quando_o_caminho_nao_existe(tmp_path):
    ausente = tmp_path / "ausente"
    with pytest.raises(FileNotFoundError, match="inicializar_banco"):
        controle.preparar_banco(ausente)
    assert not ausente.exists()


def test_preparar_banco_cria_a_copia_local_no_caminho_padrao(tmp_path, monkeypatch):
    destino = tmp_path / "database" / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", destino)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)
    hash_antes = hashlib.sha256(inicializar_banco.ARQUIVO_CARGA.read_bytes()).hexdigest()

    controle.preparar_banco()

    assert _consulta(destino, "SELECT COUNT(*) FROM nota_fiscal") == [(33699,)]
    assert _consulta(destino, "PRAGMA journal_mode") == [("wal",)]
    assert _consulta(destino, "SELECT COUNT(*) FROM integracao_estado WHERE chave = 'ativada'") == [(1,)]
    assert hashlib.sha256(inicializar_banco.ARQUIVO_CARGA.read_bytes()).hexdigest() == hash_antes   # CA15


def test_preparar_banco_nao_cria_a_copia_fora_do_caminho_padrao(tmp_path, monkeypatch):
    outro = tmp_path / "outro_banco"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", tmp_path / "db_relacional")
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", outro)
    with pytest.raises(FileNotFoundError, match="inicializar_banco"):
        controle.preparar_banco()
    assert not outro.exists()


# --- leitura e gravação do estado e dos sinais ---------------------------------------------------------

def test_ler_e_gravar_guardam_texto(banco):
    controle.preparar_banco(banco)

    assert controle.ler("inexistente", db_path=banco) is None
    assert controle.ler("inexistente", "padrao", db_path=banco) == "padrao"
    controle.gravar("ativada", 0, db_path=banco)
    assert controle.ler("ativada", db_path=banco) == "0"
    controle.gravar("consistente", True, db_path=banco)      # booleano vira "1"/"0", não "True"
    assert controle.ler("consistente", db_path=banco) == "1"
    controle.gravar("consistente", False, db_path=banco)
    assert controle.ler("consistente", db_path=banco) == "0"
    controle.gravar("nova_chave", "x", db_path=banco)
    assert controle.ler("nova_chave", db_path=banco) == "x"
    assert _consulta(banco, "SELECT COUNT(*) FROM integracao_estado WHERE chave = 'ativada'") == [(1,)]


def test_registrar_sinal_atualiza_o_mesmo_processo(banco):
    controle.preparar_banco(banco)
    antes = int(time.time() * 1000)

    controle.registrar_sinal("consumidor", False, db_path=banco)
    controle.registrar_sinal("consumidor", True, db_path=banco)
    controle.registrar_sinal("publicador", db_path=banco)

    sinais = controle.ler_sinais(banco)
    assert set(sinais) == {"consumidor", "publicador"}
    assert sinais["consumidor"]["rabbitmq_ok"] is True
    assert sinais["publicador"]["rabbitmq_ok"] is False
    assert sinais["consumidor"]["visto_em_ms"] >= antes


# --- falhas de envio no outbox -------------------------------------------------------------------------

def test_outbox_guarda_aplicacao_e_falha_de_envio(banco):
    controle.preparar_banco(banco)
    colunas = [linha[1] for linha in _consulta(banco, "PRAGMA table_info(outbox_evento)")]
    assert colunas[-3:] == ["aplicado_em", "falhou_em", "erro"]

    with closing(sqlite3.connect(banco)) as conn, conn:
        conn.execute("INSERT INTO participante (nome, documento) VALUES ('A', '1')")
        conn.execute("INSERT INTO participante (nome, documento) VALUES ('B', '2')")
        conn.execute("INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador) "
                     "VALUES ('2026-01-01', 0, 1, 2)")
        conn.execute("UPDATE outbox_evento SET falhou_em = datetime('now'), erro = 'DLQ' WHERE aggregate_id = 1")
    assert _consulta(banco, "SELECT falhou_em IS NOT NULL, erro, aplicado_em FROM outbox_evento") == [
        (1, "DLQ", None)]


def test_instalar_acrescenta_as_colunas_de_falha_a_um_outbox_antigo_sem_perder_eventos(banco):
    with closing(sqlite3.connect(banco)) as conn, conn:
        conn.execute("""CREATE TABLE outbox_evento (
            id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, event_type TEXT NOT NULL,
            aggregate_id INTEGER NOT NULL, criado_em_ms INTEGER NOT NULL, publicado_em TEXT)""")
        conn.execute("INSERT INTO outbox_evento (event_id, event_type, aggregate_id, criado_em_ms) "
                     "VALUES ('antigo', 'nota.criada', 7, 1)")

    outbox.instalar(banco)
    outbox.instalar(banco)   # idempotente

    colunas = [linha[1] for linha in _consulta(banco, "PRAGMA table_info(outbox_evento)")]
    assert colunas[-3:] == ["aplicado_em", "falhou_em", "erro"]
    assert _consulta(banco, "SELECT event_id, aggregate_id, aplicado_em FROM outbox_evento") == [("antigo", 7, None)]
    assert _consulta(banco, "SELECT name FROM sqlite_master WHERE name = 'ix_outbox_abertos'") == [("ix_outbox_abertos",)]


# --- WAL e espera por bloqueio -------------------------------------------------------------------------

def test_conexoes_do_projeto_esperam_pelo_bloqueio(banco, monkeypatch):
    assert config.SQLITE_TIMEOUT_S == 30
    with closing(outbox.conectar(banco)) as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000

    monkeypatch.setattr(orm, "DB_PATH", banco)
    with closing(orm._fabrica_sessoes()()) as sessao:   # motor secundário (caminho diferente do padrão)
        assert sessao.connection().exec_driver_sql("PRAGMA busy_timeout").fetchone()[0] == 30000


def test_escritor_espera_o_bloqueio_acabar_em_vez_de_falhar(banco):
    controle.preparar_banco(banco)
    segurando = threading.Event()

    def outro_processo():
        with closing(outbox.conectar(banco)) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            segurando.set()
            time.sleep(0.6)
            conn.execute("COMMIT")

    thread = threading.Thread(target=outro_processo)
    thread.start()
    segurando.wait()
    inicio = time.monotonic()
    with closing(outbox.conectar(banco)) as conn, conn:   # sem o timeout falharia na hora com "database is locked"
        conn.execute("INSERT INTO participante (nome, documento) VALUES ('Esperou', '1')")
    espera = time.monotonic() - inicio
    thread.join()

    assert espera >= 0.3
    assert _consulta(banco, "SELECT COUNT(*) FROM participante") == [(1,)]


def test_sem_espera_o_mesmo_bloqueio_falha_na_hora(banco):
    """Contraprova do teste anterior: o padrão do sqlite3 sem `timeout` não espera."""
    controle.preparar_banco(banco)
    with closing(outbox.conectar(banco)) as dono:
        dono.isolation_level = None
        dono.execute("BEGIN IMMEDIATE")
        with closing(sqlite3.connect(banco, timeout=0)) as impaciente:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                impaciente.execute("INSERT INTO participante (nome, documento) VALUES ('X', '1')")
        dono.execute("ROLLBACK")


def test_com_wal_quem_le_nao_e_bloqueado_por_quem_escreve(banco):
    controle.preparar_banco(banco)
    with closing(outbox.conectar(banco)) as escritor:
        escritor.isolation_level = None
        escritor.execute("BEGIN IMMEDIATE")
        escritor.execute("INSERT INTO participante (nome, documento) VALUES ('Nao confirmado', '1')")
        with closing(sqlite3.connect(banco, timeout=0)) as leitor:   # timeout 0: qualquer bloqueio falharia
            assert leitor.execute("SELECT COUNT(*) FROM participante").fetchone() == (0,)
        escritor.execute("COMMIT")
    assert _consulta(banco, "SELECT COUNT(*) FROM participante") == [(1,)]


# --- pontos de entrada ---------------------------------------------------------------------------------

def _subir_o_servidor(monkeypatch, durante=None):
    """Executa o `lifespan` do servidor (é nele que `controle.preparar_banco` roda, T2.1), sem subir o uvicorn.

    O publicador e o consumidor viram tarefas ociosas: aqui só interessa o preparo do banco.
    """
    import asyncio
    import importlib
    import types

    from fastapi import APIRouter

    # `servidor.py` importa `api_integracao` (T2.2, integrante 2). Enquanto esse módulo não existir, um roteador
    # vazio ocupa o lugar só durante o teste, para que a entrega do integrante 1 não dependa da de outro.
    try:
        importlib.import_module("src.aplicacao.api_integracao")
    except ModuleNotFoundError:
        substituto = types.ModuleType("src.aplicacao.api_integracao")
        substituto.router = APIRouter()
        monkeypatch.setitem(sys.modules, "src.aplicacao.api_integracao", substituto)

    from src.aplicacao import servidor
    from src.integracao import consumidor, publicador

    async def ocioso():
        await asyncio.sleep(3600)

    monkeypatch.setattr(publicador, "executar", ocioso)
    monkeypatch.setattr(consumidor, "executar", ocioso)

    async def rodar():
        async with servidor.ciclo_de_vida(servidor.app):
            return durante() if durante else None

    return asyncio.run(rodar())


def test_servidor_prepara_o_banco_antes_de_subir(tmp_path, monkeypatch):
    destino = tmp_path / "database" / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", destino)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)

    # no momento em que o servidor está no ar, a cópia já existe e está em WAL
    modo = _subir_o_servidor(monkeypatch, durante=lambda: _consulta(destino, "PRAGMA journal_mode"))

    assert modo == [("wal",)]


def test_servidor_informa_banco_ausente_sem_criar_arquivo(tmp_path, monkeypatch):
    outro = tmp_path / "outro_banco"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", tmp_path / "db_relacional")
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", outro)

    with pytest.raises(FileNotFoundError, match="inicializar_banco"):
        _subir_o_servidor(monkeypatch, durante=lambda: pytest.fail("não deveria subir sem banco"))
    assert not outro.exists()


def test_desktop_cria_a_copia_local_antes_de_abrir_a_janela(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from src.aplicacao import desktop_mvc

    destino = tmp_path / "database" / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", destino)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)

    class AbriuAJanela(Exception):
        pass

    def abrir_janela(*_):
        assert destino.is_file()     # a cópia já existia quando o Tk foi criado
        raise AbriuAJanela

    monkeypatch.setattr(tk, "Tk", abrir_janela)
    with pytest.raises(AbriuAJanela):
        desktop_mvc.main()
    assert _consulta(destino, "SELECT COUNT(*) FROM nota_fiscal") == [(33699,)]


def test_desktop_informa_banco_ausente_fora_do_caminho_padrao(tmp_path, monkeypatch):
    pytest.importorskip("tkinter")
    from src.aplicacao import desktop_mvc

    outro = tmp_path / "outro_banco"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", tmp_path / "db_relacional")
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", outro)

    with pytest.raises(SystemExit, match="inicializar_banco"):
        desktop_mvc.main()
    assert not outro.exists()