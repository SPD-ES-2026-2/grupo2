import gzip
import hashlib
import sqlite3
import threading
from contextlib import closing

import pytest

from database.scripts import inicializar_banco
from src import config
from src.integracao import integrador, outbox
from src.persistencia import orm


def _hash_da_carga() -> str:
    return hashlib.sha256(inicializar_banco.ARQUIVO_CARGA.read_bytes()).hexdigest()


def _como_banco_padrao(monkeypatch, destino):
    """Faz `destino` valer como a cópia local padrão do projeto (o padrão real é `database/db_relacional`)."""
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", destino)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", destino)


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


# --- garantir_banco: cópia local automática na primeira execução (T1.1, CA15) -----------------------------

def test_garantir_banco_cria_a_copia_local_no_caminho_padrao(tmp_path, monkeypatch, capsys):
    destino = tmp_path / "database" / "db_relacional"
    _como_banco_padrao(monkeypatch, destino)
    hash_antes = _hash_da_carga()

    assert inicializar_banco.garantir_banco() is True

    with closing(sqlite3.connect(destino)) as banco:
        assert banco.execute("SELECT COUNT(*) FROM nota_fiscal").fetchone() == (33699,)
        assert banco.execute("PRAGMA foreign_key_check").fetchall() == []
    assert "criando a cópia local do banco" in capsys.readouterr().out   # avisa que não travou
    assert _hash_da_carga() == hash_antes                                # a base versionada não muda (CA15)


def test_garantir_banco_nao_mexe_na_copia_que_ja_existe(tmp_path, monkeypatch, capsys):
    destino = tmp_path / "db_relacional"
    _como_banco_padrao(monkeypatch, destino)
    inicializar_banco.garantir_banco()
    with closing(sqlite3.connect(destino)) as banco, banco:
        banco.execute("UPDATE participante SET nome = 'Alterado localmente' WHERE id_participante = 1")
    capsys.readouterr()

    assert inicializar_banco.garantir_banco() is False   # roda a cada subida do servidor: não pode falhar nem recriar

    with closing(sqlite3.connect(destino)) as banco:
        assert banco.execute("SELECT nome FROM participante WHERE id_participante = 1").fetchone() == (
            "Alterado localmente",)
    assert capsys.readouterr().out == ""


def test_garantir_banco_nao_cria_fora_do_caminho_padrao(tmp_path, monkeypatch):
    """DB_RELACIONAL_PATH apontando para um arquivo inexistente continua falhando com FileNotFoundError."""
    configurado = tmp_path / "outro_banco"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", tmp_path / "db_relacional")
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", configurado)

    assert inicializar_banco.garantir_banco() is False

    assert not configurado.exists() and not (tmp_path / "db_relacional").exists()
    with pytest.raises(FileNotFoundError, match="inicializar_banco"):
        config.exigir_banco_relacional()


def test_garantir_banco_com_destino_explicito_cria_nesse_caminho(tmp_path):
    destino = tmp_path / "pasta_nova" / "banco"
    assert inicializar_banco.garantir_banco(destino) is True
    assert destino.is_file()
    assert inicializar_banco.garantir_banco(destino) is False


def test_garantir_banco_com_carga_invalida_nao_deixa_arquivo_nem_pasta_temporaria(tmp_path, monkeypatch):
    arquivo = tmp_path / "invalido.sql.gz"
    with gzip.open(arquivo, "wt", encoding="utf-8") as carga:
        carga.write("CREATE TABLE parcial (id INTEGER); INSERT INTO tabela_ausente VALUES (1);")
    monkeypatch.setattr(inicializar_banco, "ARQUIVO_CARGA", arquivo)
    pasta = tmp_path / "database"
    destino = pasta / "db_relacional"
    _como_banco_padrao(monkeypatch, destino)

    with pytest.raises(sqlite3.OperationalError):
        inicializar_banco.garantir_banco()

    assert list(pasta.iterdir()) == []   # nem o banco, nem a pasta `.restaurando_*`


def test_garantir_banco_aceita_que_outro_processo_tenha_criado_a_copia(tmp_path, monkeypatch):
    destino = tmp_path / "db_relacional"

    def outro_processo_publica_primeiro(caminho):
        caminho.write_bytes(b"banco do outro processo")
        raise FileExistsError(caminho)

    monkeypatch.setattr(inicializar_banco, "inicializar_banco", outro_processo_publica_primeiro)

    assert inicializar_banco.garantir_banco(destino) is False
    assert destino.read_bytes() == b"banco do outro processo"   # quem perdeu a corrida não apaga nem troca


def test_dois_processos_subindo_juntos_criam_uma_unica_copia_integra(tmp_path):
    destino = tmp_path / "db_relacional"
    largada = threading.Barrier(2)
    resultados, erros = [], []

    def subir():
        try:
            largada.wait()
            resultados.append(inicializar_banco.garantir_banco(destino))
        except Exception as erro:  # noqa: BLE001
            erros.append(erro)

    threads = [threading.Thread(target=subir) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert erros == []
    assert sorted(resultados) == [False, True]
    with closing(sqlite3.connect(destino)) as banco:
        assert banco.execute("SELECT COUNT(*) FROM nota_fiscal").fetchone() == (33699,)
        assert banco.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert [item.name for item in tmp_path.iterdir()] == ["db_relacional"]


def test_usa_banco_padrao_compara_caminhos_resolvidos(tmp_path, monkeypatch):
    padrao = tmp_path / "database" / "db_relacional"
    monkeypatch.setattr(config, "DB_RELACIONAL_PADRAO", padrao)
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", padrao)
    assert config.usa_banco_padrao()
    assert config.usa_banco_padrao(tmp_path / "database" / ".." / "database" / "db_relacional")
    assert not config.usa_banco_padrao(tmp_path / "outro")
