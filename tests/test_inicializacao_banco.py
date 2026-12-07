import gzip
import sqlite3
from contextlib import closing

import pytest

from database.scripts import inicializar_banco
from src import config
from src.integracao import integrador, outbox
from src.persistencia import orm


# [E2 T1.1 CA15] Testes novos para `garantir_banco`: cria quando não existe (só no caminho padrão); NÃO mexe quando existe; não altera `carga_inicial.sql.gz` (comparar hash antes e depois);
# publicação atômica (nenhum arquivo parcial se a restauração falhar no meio). Mantenha os existentes: eles protegem o comportamento estrito.
def test_inicializacao_recria_a_base_e_preserva_dados_locais(tmp_path, monkeypatch):
    destino = tmp_path / "database" / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)

    inicializar_banco.main()

    with closing(sqlite3.connect(destino)) as banco, banco:
        assert banco.execute("SELECT COUNT(*) FROM nota_fiscal").fetchone() == (33699,)
        assert banco.execute("SELECT COUNT(*) FROM item_nota").fetchone() == (101308,)
        assert banco.execute("PRAGMA foreign_key_check").fetchall() == []
        banco.execute("UPDATE participante SET nome = ? WHERE id_participante = 1", ("Alterado localmente",))

    with pytest.raises(SystemExit, match="O banco já existe"):
        inicializar_banco.main()

    with closing(sqlite3.connect(destino)) as banco:
        assert banco.execute("SELECT nome FROM participante WHERE id_participante = 1").fetchone() == (
            "Alterado localmente",
        )


def test_carga_invalida_nao_publica_banco_parcial(tmp_path, monkeypatch):
    arquivo = tmp_path / "invalido.sql.gz"
    with gzip.open(arquivo, "wt", encoding="utf-8") as carga:
        carga.write("CREATE TABLE parcial (id INTEGER); INSERT INTO tabela_ausente VALUES (1);")
    monkeypatch.setattr(inicializar_banco, "ARQUIVO_CARGA", arquivo)
    destino = tmp_path / "db_relacional"

    with pytest.raises(sqlite3.OperationalError):
        inicializar_banco.inicializar_banco(destino)

    assert not destino.exists()


def test_processos_informam_base_ausente_sem_criar_arquivo_vazio(tmp_path, monkeypatch):
    destino = tmp_path / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)
    monkeypatch.setattr(orm, "DB_PATH", destino)

    for operacao in (integrador.montar_documentos, outbox.instalar, outbox.conectar):
        with pytest.raises(FileNotFoundError, match="inicializar_banco"):
            operacao()

    with pytest.raises(sqlite3.OperationalError, match="inicializar_banco"):
        orm.read_participantes()

    assert not destino.exists()
