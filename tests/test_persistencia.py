"""
Integrante 6: testes unitários das camadas de persistência (orm.py e odm.py).

Execute na raiz do projeto:
    python -m pytest tests/test_persistencia.py -v

O QUE É COBERTO
  1. Classes de domínio (models.py): colunas, chaves, obrigatoriedade e relacionamentos; e o
     alinhamento de tests/schema_teste.sql com os modelos.
  2. Repositório relacional (orm.py): CRUD das quatro entidades, integridade (NOT NULL, FK, PK
     composta), transação tudo-ou-nada, conversões de tipo e filtros. Usa SQLite temporário.
  3. Repositório documental (odm.py) SEM Elasticsearch: validação, mapping gerado, montagem das
     consultas e o CRUD contra um cliente simulado (MagicMock).
  4. Repositório documental (odm.py) COM Elasticsearch: mapping strict, nested, analyzers, CRUD,
     filtros e a carga do integrador. Usa um índice temporário e é PULADA se o Elastic estiver
     fora do ar (`docker compose -f infra/docker-compose.yml up -d elasticsearch`).
  5. Integrador (montar_documentos / normalizar_nota) sobre um SQLite de teste.

Os testes verificam o CONTRATO descrito no topo de orm.py e odm.py, não detalhes de implementação.
Nenhum teste grava em database/db_relacional nem no índice real (config.ES_INDEX).
"""
import sqlite3
import uuid
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import BadRequestError, NotFoundError

from src import config
from src.integracao import integrador
from src.persistencia import models, odm, orm
from src.persistencia.orm import ErroIntegridade

SCHEMA = Path(__file__).with_name("schema_teste.sql")
BANCO_REAL = Path(config.BASE_DIR) / "database" / "db_relacional"


# ===========================================================================
# Fixtures e auxiliares (relacional)
# ===========================================================================
@pytest.fixture
def banco(tmp_path, monkeypatch):
    """SQLite temporário criado por tests/schema_teste.sql; orm.DB_PATH aponta para ele."""
    caminho = tmp_path / "teste.sqlite"
    with closing(sqlite3.connect(caminho)) as conexao:
        conexao.executescript(SCHEMA.read_text(encoding="utf-8"))
    monkeypatch.setattr(orm, "DB_PATH", caminho)
    assert Path(orm.DB_PATH) != BANCO_REAL
    return caminho


def contar(banco: Path, tabela: str) -> int:
    """Conta linhas direto no arquivo, sem passar pelo orm (verificação independente)."""
    with closing(sqlite3.connect(banco)) as conexao:
        return conexao.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


# [E2 T6.1 T4.1 RN09] Os dicionários de item deixam de ter `valor_total` (o ORM o calcula e RECUSA o campo). Este helper e `nota(...)` abaixo são usados em ~42 chamadas: mude aqui primeiro.
# REF-A: tests/test_persistencia.py tem o mesmo arquivo já adaptado (a suíte do REF-A: 270 passam e 3 são pulados; aqui: 246 passam, 54 pulados e 2 xfail).
def item(id_produto, quantidade="1", valor_unitario="10.00", valor_total=10.0) -> dict:
    return {"id_produto": id_produto, "quantidade": quantidade,
            "valor_unitario": valor_unitario, "valor_total": valor_total}


@pytest.fixture
def vendedor(banco):
    return orm.create_participante("Loja Beta Ltda", "12.345.678/0001-90")


@pytest.fixture
def comprador(banco):
    return orm.create_participante("Ana Souza", "111.222.333-44")


@pytest.fixture
def produto(banco):
    return orm.create_produto("Café 500g", "7891000100103", "UN")


@pytest.fixture
def nota(vendedor, comprador, produto):
    """Nota de 2024-02-10 com um item."""
    id_nota = orm.create_nota_fiscal("2024-02-10", 30.0, vendedor, comprador,
                                     [item(produto, "2", "15.00", 30.0)])
    return {"id_nota": id_nota, "id_vendedor": vendedor, "id_comprador": comprador,
            "id_produto": produto}


# ===========================================================================
# 1. CLASSES DE DOMÍNIO (models.py)
# ===========================================================================
ESPERADO_MODELOS = {
    models.Participante: ("participante", {"id_participante", "nome", "documento"}),
    models.Produto: ("produto", {"id_produto", "nome_produto", "gtin", "unidade"}),
    models.NotaFiscal: ("nota_fiscal", {"id_nota", "data_emissao", "valor_total",
                                        "id_vendedor", "id_comprador"}),
    models.ItemNota: ("item_nota", {"id_nota", "id_produto", "quantidade", "valor_unitario",
                                    "valor_total"}),
}


@pytest.mark.parametrize("modelo", ESPERADO_MODELOS)
def test_modelo_tem_tabela_e_colunas_do_esquema_fisico(modelo):
    tabela, colunas = ESPERADO_MODELOS[modelo]
    assert modelo.__tablename__ == tabela
    assert {c.name for c in modelo.__table__.columns} == colunas


def test_chaves_primarias_dos_modelos():
    def pk(modelo):
        return [c.name for c in modelo.__table__.primary_key.columns]

    assert pk(models.Participante) == ["id_participante"]
    assert pk(models.Produto) == ["id_produto"]
    assert pk(models.NotaFiscal) == ["id_nota"]
    assert sorted(pk(models.ItemNota)) == ["id_nota", "id_produto"]   # PK composta


@pytest.mark.parametrize(("modelo", "coluna", "obrigatoria"), [
    (models.Participante, "nome", True),
    (models.Participante, "documento", True),
    (models.Produto, "nome_produto", False),
    (models.Produto, "gtin", False),
    (models.Produto, "unidade", True),
    (models.NotaFiscal, "data_emissao", True),
    (models.NotaFiscal, "valor_total", True),
    (models.NotaFiscal, "id_vendedor", True),
    (models.NotaFiscal, "id_comprador", True),
    (models.ItemNota, "quantidade", True),
    (models.ItemNota, "valor_unitario", True),
    (models.ItemNota, "valor_total", True),
])
def test_obrigatoriedade_das_colunas(modelo, coluna, obrigatoria):
    assert (not modelo.__table__.c[coluna].nullable) is obrigatoria


def test_chaves_estrangeiras_dos_modelos():
    def fks(modelo):
        return {(fk.parent.name, fk.column.table.name, fk.column.name)
                for fk in modelo.__table__.foreign_keys}

    assert fks(models.NotaFiscal) == {
        ("id_vendedor", "participante", "id_participante"),
        ("id_comprador", "participante", "id_participante")}
    assert fks(models.ItemNota) == {
        ("id_nota", "nota_fiscal", "id_nota"),
        ("id_produto", "produto", "id_produto")}


def test_tipos_das_colunas_seguem_o_contrato():
    """quantidade e valor_unitario são texto; valores monetários, float; data, Date."""
    assert models.ItemNota.__table__.c.quantidade.type.python_type is str
    assert models.ItemNota.__table__.c.valor_unitario.type.python_type is str
    assert models.ItemNota.__table__.c.valor_total.type.python_type is float
    assert models.NotaFiscal.__table__.c.valor_total.type.python_type is float
    assert models.NotaFiscal.__table__.c.data_emissao.type.python_type is date


def test_relacionamentos_dos_modelos():
    assert set(models.NotaFiscal.__mapper__.relationships.keys()) == {"vendedor", "comprador", "itens"}
    assert models.NotaFiscal.itens.property.cascade.delete_orphan
    assert models.NotaFiscal.itens.property.cascade.delete
    assert set(models.ItemNota.__mapper__.relationships.keys()) == {"nota", "produto"}


def _estrutura(conexao) -> dict:
    """{tabela: ({coluna: (obrigatoria, pk)}, {(origem, tabela_ref, coluna_ref)})} de um SQLite."""
    saida = {}
    tabelas = [r[0] for r in conexao.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "AND name != 'outbox_evento'")]
    for t in tabelas:
        colunas = {}
        for _cid, nome, _tipo, notnull, _padrao, pk in conexao.execute(f"PRAGMA table_info({t})"):
            colunas[nome] = (bool(notnull) or bool(pk), bool(pk))   # PK é sempre obrigatória
        fks = {(f[3], f[2], f[4]) for f in conexao.execute(f"PRAGMA foreign_key_list({t})")}
        saida[t] = (colunas, fks)
    return saida


def test_schema_teste_espelha_os_modelos(tmp_path):
    """Evita que tests/schema_teste.sql e models.py divirjam sem ninguém perceber."""
    from sqlalchemy import create_engine
    motor = create_engine(f"sqlite:///{tmp_path / 'modelos.sqlite'}")
    models.Base.metadata.create_all(motor)
    motor.dispose()
    with closing(sqlite3.connect(tmp_path / "modelos.sqlite")) as dos_modelos, \
            closing(sqlite3.connect(":memory:")) as do_sql:
        do_sql.executescript(SCHEMA.read_text(encoding="utf-8"))
        assert _estrutura(do_sql) == _estrutura(dos_modelos)


@pytest.mark.skipif(not BANCO_REAL.exists(), reason="database/db_relacional ausente")
def test_schema_teste_espelha_o_banco_real():
    """Lê só o esquema do banco real (modo somente leitura): nada é gravado nele."""
    with closing(sqlite3.connect(f"file:{BANCO_REAL}?mode=ro&immutable=1", uri=True)) as real, \
            closing(sqlite3.connect(":memory:")) as do_sql:
        do_sql.executescript(SCHEMA.read_text(encoding="utf-8"))
        assert _estrutura(do_sql) == _estrutura(real)


# ===========================================================================
# 2. REPOSITÓRIO RELACIONAL (orm.py)
# ===========================================================================
# ----- participante --------------------------------------------------------
def test_participante_ciclo_completo(banco):
    id_p = orm.create_participante("Lúcia da Silva", "001.234.567-89")
    assert isinstance(id_p, int)
    assert orm.read_participante(id_p) == {
        "id_participante": id_p, "nome": "Lúcia da Silva", "documento": "001.234.567-89"}

    assert orm.update_participante(id_p, nome="Lúcia Souza") is True
    assert orm.read_participante(id_p)["nome"] == "Lúcia Souza"

    assert orm.delete_participante(id_p) is True
    assert orm.read_participante(id_p) is None


def test_participante_inexistente(banco):
    assert orm.read_participante(999) is None
    assert orm.update_participante(999, nome="X") is False
    assert orm.delete_participante(999) is False


def test_participante_update_altera_so_os_campos_informados(banco):
    id_p = orm.create_participante("Ana", "100")
    orm.update_participante(id_p, documento="200")
    assert orm.read_participante(id_p) == {"id_participante": id_p, "nome": "Ana", "documento": "200"}
    orm.update_participante(id_p)                       # nada a alterar
    assert orm.read_participante(id_p)["documento"] == "200"


def test_participantes_banco_vazio(banco):
    assert orm.read_participantes() == []


def test_participantes_ordem_limit_offset_e_busca(banco):
    ids = [orm.create_participante(n, d) for n, d in
           [("Ana Lima", "111"), ("Bruno Lima", "222"), ("Carla Souza", "333"), ("Davi Souza", "444")]]
    assert [p["id_participante"] for p in orm.read_participantes()] == ids          # ordenado por id
    assert [p["nome"] for p in orm.read_participantes(limit=2)] == ["Ana Lima", "Bruno Lima"]
    assert [p["nome"] for p in orm.read_participantes(limit=2, offset=2)] == ["Carla Souza", "Davi Souza"]
    assert orm.read_participantes(limit=10, offset=10) == []
    assert [p["nome"] for p in orm.read_participantes(busca="Souza")] == ["Carla Souza", "Davi Souza"]
    assert [p["nome"] for p in orm.read_participantes(busca="222")] == ["Bruno Lima"]   # busca no documento
    assert orm.read_participantes(busca="inexistente") == []


@pytest.mark.parametrize(("nome", "documento"), [(None, "100"), ("Ana", None)])
def test_participante_sem_campo_obrigatorio_e_rejeitado(banco, nome, documento):
    with pytest.raises(ErroIntegridade):
        orm.create_participante(nome, documento)
    assert contar(banco, "participante") == 0


def test_participante_vendedor_ou_comprador_nao_pode_ser_apagado(banco, nota):
    for id_p in (nota["id_vendedor"], nota["id_comprador"]):
        with pytest.raises(ErroIntegridade):
            orm.delete_participante(id_p)
        assert orm.read_participante(id_p) is not None


def test_participante_pode_ser_apagado_depois_de_apagar_a_nota(banco, nota):
    orm.delete_nota_fiscal(nota["id_nota"])
    assert orm.delete_participante(nota["id_vendedor"]) is True
    assert orm.delete_participante(nota["id_comprador"]) is True


# ----- produto -------------------------------------------------------------
def test_produto_ciclo_completo(banco):
    id_p = orm.create_produto("Café 500g", "7891000100103", "UN")
    assert orm.read_produto(id_p) == {
        "id_produto": id_p, "nome_produto": "Café 500g", "gtin": "7891000100103", "unidade": "UN"}
    assert orm.update_produto(id_p, unidade="KG") is True
    assert orm.read_produto(id_p)["unidade"] == "KG"
    assert orm.read_produto(id_p)["nome_produto"] == "Café 500g"      # os demais campos ficam
    assert orm.delete_produto(id_p) is True
    assert orm.read_produto(id_p) is None


# [E2 T6.1 RN07] Passa a ser: nome vazio/None é RECUSADO (ErroRegra); só `gtin` aceita None. Mantenha o caso de GTIN opcional.
def test_produto_opcionais_aceitam_none(banco):
    id_p = orm.create_produto(None, None, "UN")
    assert orm.read_produto(id_p) == {"id_produto": id_p, "nome_produto": None, "gtin": None,
                                      "unidade": "UN"}


def test_produto_sem_unidade_e_rejeitado(banco):
    with pytest.raises(ErroIntegridade):
        orm.create_produto("Café", "123", None)
    assert contar(banco, "produto") == 0


def test_produto_inexistente(banco):
    assert orm.read_produto(999) is None
    assert orm.update_produto(999, unidade="UN") is False
    assert orm.delete_produto(999) is False


def test_produtos_listagem_limit_offset_e_busca(banco):
    assert orm.read_produtos() == []
    for n, g in [("Arroz", "111"), ("Feijão", "222"), ("Farinha", "333")]:
        orm.create_produto(n, g, "KG")
    assert [p["nome_produto"] for p in orm.read_produtos()] == ["Arroz", "Feijão", "Farinha"]
    assert [p["nome_produto"] for p in orm.read_produtos(limit=1, offset=1)] == ["Feijão"]
    assert [p["nome_produto"] for p in orm.read_produtos(busca="Fa")] == ["Farinha"]
    assert [p["nome_produto"] for p in orm.read_produtos(busca="222")] == ["Feijão"]   # busca no gtin


def test_produto_usado_em_item_nao_pode_ser_apagado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.delete_produto(nota["id_produto"])
    assert orm.read_produto(nota["id_produto"]) is not None


# ----- nota fiscal ---------------------------------------------------------
def test_nota_ciclo_completo(banco, vendedor, comprador):
    id_nota = orm.create_nota_fiscal("2024-03-05", 99.9, vendedor, comprador)
    assert isinstance(id_nota, int)
    assert orm.read_nota_fiscal(id_nota) == {
        "id_nota": id_nota, "data_emissao": "2024-03-05", "valor_total": 99.9,
        "id_vendedor": vendedor, "id_comprador": comprador}

    assert orm.update_nota_fiscal(id_nota, valor_total=120.0, data_emissao="2024-03-06") is True
    lida = orm.read_nota_fiscal(id_nota)
    assert (lida["valor_total"], lida["data_emissao"]) == (120.0, "2024-03-06")
    assert lida["id_vendedor"] == vendedor                       # não informado: permanece

    assert orm.delete_nota_fiscal(id_nota) is True
    assert orm.read_nota_fiscal(id_nota) is None


def test_nota_inexistente(banco):
    assert orm.read_nota_fiscal(999) is None
    assert orm.read_nota_fiscal_completa(999) is None
    assert orm.update_nota_fiscal(999, valor_total=1.0) is False
    assert orm.delete_nota_fiscal(999) is False


def test_nota_data_sai_como_str_e_entra_como_str_ou_date(banco, vendedor, comprador):
    a = orm.create_nota_fiscal("2024-01-01", 1.0, vendedor, comprador)
    b = orm.create_nota_fiscal(date(2024, 1, 2), 1.0, vendedor, comprador)
    assert orm.read_nota_fiscal(a)["data_emissao"] == "2024-01-01"
    assert orm.read_nota_fiscal(b)["data_emissao"] == "2024-01-02"
    assert isinstance(orm.read_nota_fiscal(b)["data_emissao"], str)


def test_nota_data_invalida_levanta_value_error_e_nao_grava(banco, vendedor, comprador):
    with pytest.raises(ValueError):
        orm.create_nota_fiscal("31/01/2024", 1.0, vendedor, comprador)
    assert contar(banco, "nota_fiscal") == 0


@pytest.mark.parametrize(("data", "valor"), [(None, 10.0), ("2024-01-01", None)])
def test_nota_sem_data_ou_valor_e_rejeitada(banco, vendedor, comprador, data, valor):
    with pytest.raises(ErroIntegridade):
        orm.create_nota_fiscal(data, valor, vendedor, comprador)
    assert contar(banco, "nota_fiscal") == 0


@pytest.mark.parametrize("quem", ["vendedor", "comprador"])
def test_nota_com_vendedor_ou_comprador_inexistente_e_rejeitada(banco, vendedor, comprador, quem):
    ids = {"id_vendedor": vendedor, "id_comprador": comprador}
    ids["id_" + quem] = 9999
    with pytest.raises(ErroIntegridade):
        orm.create_nota_fiscal("2024-01-01", 1.0, ids["id_vendedor"], ids["id_comprador"])
    assert contar(banco, "nota_fiscal") == 0


def test_nota_update_para_participante_inexistente_e_rejeitado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.update_nota_fiscal(nota["id_nota"], id_vendedor=9999)
    assert orm.read_nota_fiscal(nota["id_nota"])["id_vendedor"] == nota["id_vendedor"]


def test_nota_grava_itens_na_mesma_transacao(banco, vendedor, comprador):
    p1 = orm.create_produto("A", "1", "UN")
    p2 = orm.create_produto("B", "2", "UN")
    id_nota = orm.create_nota_fiscal("2024-01-01", 25.0, vendedor, comprador,
                                     [item(p1, "1", "10.00", 10.0), item(p2, "3", "5.00", 15.0)])
    assert [i["id_produto"] for i in orm.read_itens_nota(id_nota)] == [p1, p2]


def test_nota_com_item_de_produto_inexistente_nao_grava_nada(banco, vendedor, comprador, produto):
    """Tudo ou nada: a falha no segundo item desfaz a nota e o primeiro item."""
    with pytest.raises(ErroIntegridade):
        orm.create_nota_fiscal("2024-01-01", 20.0, vendedor, comprador,
                               [item(produto), item(9999)])
    assert contar(banco, "nota_fiscal") == 0
    assert contar(banco, "item_nota") == 0


def test_nota_com_item_incompleto_levanta_value_error_e_nao_grava(banco, vendedor, comprador, produto):
    with pytest.raises(ValueError, match="valor_total"):
        orm.create_nota_fiscal("2024-01-01", 1.0, vendedor, comprador,
                               [{"id_produto": produto, "quantidade": "1", "valor_unitario": "1"}])
    assert contar(banco, "nota_fiscal") == 0


def test_nota_com_o_mesmo_produto_duas_vezes_viola_a_pk_composta(banco, vendedor, comprador, produto):
    with pytest.raises(ErroIntegridade):
        orm.create_nota_fiscal("2024-01-01", 20.0, vendedor, comprador, [item(produto), item(produto)])
    assert contar(banco, "nota_fiscal") == 0


def test_delete_nota_apaga_tambem_os_itens(banco, nota):
    assert contar(banco, "item_nota") == 1
    assert orm.delete_nota_fiscal(nota["id_nota"]) is True
    assert contar(banco, "nota_fiscal") == 0
    assert contar(banco, "item_nota") == 0
    assert orm.read_item_nota(nota["id_nota"], nota["id_produto"]) is None


def test_delete_nota_preserva_participantes_e_produtos(banco, nota):
    orm.delete_nota_fiscal(nota["id_nota"])
    assert contar(banco, "participante") == 2
    assert contar(banco, "produto") == 1


def test_notas_banco_vazio(banco):
    assert orm.read_notas_fiscais() == []


# [E2 T6.4 T4.4 RN27 RN28 CA20 CA21 CA22 · SEM REF-A] Testes novos do ORM, ao lado deste: (1) `ordem="recentes"` em participantes/produtos = id decrescente e a 2ª página continua nela;
# (2) notas: "padrao" = data e id crescentes (igual a hoje), "data_recente" e "id_recente"; notas do MESMO dia desempatam por id; (3) `id_participante`/`id_produto`/`id_nota` por igualdade exata
# (ex.: id 7 não devolve 17 nem 70) e combinados por E com `busca` e com as datas; `read_itens_nota(id_produto=...)`; (4) `ordem` desconhecida = ValueError; (5) sem `ordem` nada muda.
def test_notas_ordem_limit_offset_e_filtros_de_data(banco, vendedor, comprador):
    ids = {d: orm.create_nota_fiscal(d, 1.0, vendedor, comprador)
           for d in ("2024-03-01", "2024-01-15", "2024-02-10", "2024-02-20")}
    datas = lambda **kw: [n["data_emissao"] for n in orm.read_notas_fiscais(**kw)]   # noqa: E731

    assert datas() == ["2024-01-15", "2024-02-10", "2024-02-20", "2024-03-01"]   # por data
    assert datas(limit=2) == ["2024-01-15", "2024-02-10"]
    assert datas(limit=2, offset=2) == ["2024-02-20", "2024-03-01"]
    assert datas(data_inicial="2024-02-10") == ["2024-02-10", "2024-02-20", "2024-03-01"]
    assert datas(data_final="2024-02-10") == ["2024-01-15", "2024-02-10"]
    assert datas(data_inicial="2024-02-01", data_final="2024-02-28") == ["2024-02-10", "2024-02-20"]
    assert datas(data_inicial="2024-02-10", data_final="2024-02-10") == ["2024-02-10"]   # um dia só
    assert datas(data_inicial="2025-01-01") == []
    assert datas(data_inicial=date(2024, 3, 1)) == ["2024-03-01"]
    assert ids["2024-02-10"] in [n["id_nota"] for n in orm.read_notas_fiscais()]


def test_notas_do_mesmo_dia_ordenam_por_id(banco, vendedor, comprador):
    a = orm.create_nota_fiscal("2024-01-01", 1.0, vendedor, comprador)
    b = orm.create_nota_fiscal("2024-01-01", 2.0, vendedor, comprador)
    assert [n["id_nota"] for n in orm.read_notas_fiscais()] == [a, b]


def test_notas_listagem_nao_traz_itens(banco, nota):
    assert "itens" not in orm.read_notas_fiscais()[0]


def test_nota_completa_traz_vendedor_comprador_e_itens_com_dados_do_produto(banco, nota):
    completa = orm.read_nota_fiscal_completa(nota["id_nota"])
    assert completa["nome_vendedor"] == "Loja Beta Ltda"
    assert completa["documento_vendedor"] == "12.345.678/0001-90"
    assert completa["nome_comprador"] == "Ana Souza"
    assert completa["documento_comprador"] == "111.222.333-44"
    assert completa["itens"] == [{
        "id_produto": nota["id_produto"], "nome_produto": "Café 500g", "gtin": "7891000100103",
        "unidade": "UN", "quantidade": "2", "valor_unitario": "15.00", "valor_total": 30.0}]


def test_nota_completa_ordena_itens_por_produto(banco, vendedor, comprador):
    p1, p2, p3 = (orm.create_produto(n, None, "UN") for n in "ABC")
    id_nota = orm.create_nota_fiscal("2024-01-01", 3.0, vendedor, comprador,
                                     [item(p3), item(p1), item(p2)])
    assert [i["id_produto"] for i in orm.read_nota_fiscal_completa(id_nota)["itens"]] == [p1, p2, p3]


def test_nota_sem_itens_e_valida(banco, vendedor, comprador):
    id_nota = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    assert orm.read_itens_nota(id_nota) == []
    assert orm.read_nota_fiscal_completa(id_nota)["itens"] == []


# ----- item_nota -----------------------------------------------------------
def test_item_ciclo_completo(banco, vendedor, comprador, produto):
    id_nota = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    assert orm.create_item_nota(id_nota, produto, "2.5", "4.00", 10.0) is None
    assert orm.read_item_nota(id_nota, produto) == {
        "id_nota": id_nota, "id_produto": produto, "quantidade": "2.5",
        "valor_unitario": "4.00", "valor_total": 10.0}

    assert orm.update_item_nota(id_nota, produto, quantidade="5", valor_total=20.0) is True
    atual = orm.read_item_nota(id_nota, produto)
    assert (atual["quantidade"], atual["valor_unitario"], atual["valor_total"]) == ("5", "4.00", 20.0)

    assert orm.delete_item_nota(id_nota, produto) is True
    assert orm.read_item_nota(id_nota, produto) is None
    assert orm.read_nota_fiscal(id_nota) is not None            # a nota continua


def test_item_inexistente(banco):
    assert orm.read_item_nota(1, 1) is None
    assert orm.update_item_nota(1, 1, quantidade="1") is False
    assert orm.delete_item_nota(1, 1) is False


def test_item_tipos_quantidade_e_valor_unitario_sao_str_e_valor_total_float(banco, nota):
    i = orm.read_item_nota(nota["id_nota"], nota["id_produto"])
    assert isinstance(i["quantidade"], str)
    assert isinstance(i["valor_unitario"], str)
    assert isinstance(i["valor_total"], float)


def test_item_converte_numeros_para_texto(banco, vendedor, comprador, produto):
    id_nota = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    orm.create_item_nota(id_nota, produto, 3, 2.5, 7.5)
    i = orm.read_item_nota(id_nota, produto)
    assert (i["quantidade"], i["valor_unitario"]) == ("3", "2.5")
    orm.update_item_nota(id_nota, produto, quantidade=4, valor_unitario=1.5)
    i = orm.read_item_nota(id_nota, produto)
    assert (i["quantidade"], i["valor_unitario"]) == ("4", "1.5")


def test_item_pk_composta_duplicada_e_rejeitada(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(nota["id_nota"], nota["id_produto"], "1", "1", 1.0)
    assert contar(banco, "item_nota") == 1


def test_item_com_nota_ou_produto_inexistente_e_rejeitado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(9999, nota["id_produto"], "1", "1", 1.0)
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(nota["id_nota"], 9999, "1", "1", 1.0)
    assert contar(banco, "item_nota") == 1


def test_item_sem_valor_total_e_rejeitado(banco, vendedor, comprador, produto):
    id_nota = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(id_nota, produto, "1", "1", None)


# [E2 T6.1 T4.1] Com `calcular_total_item` recusando None/vazio, estes 2 testes passam a PASSAR; como o xfail é `strict`, a suíte fica VERMELHA ("XPASS(strict)") até removerem o decorador.
# É o sinal de que a lacuna foi fechada: apague o `@pytest.mark.xfail(...)` e deixe o teste normal (esperando ErroRegra/ErroIntegridade).
@pytest.mark.xfail(strict=True, reason=(
    "LACUNA NO CONTRATO: create_item_nota faz str(quantidade)/str(valor_unitario), então None "
    "vira o texto 'None' e a restrição NOT NULL nunca dispara. Corrigir em orm.py (rejeitar None "
    "antes de converter); quando for corrigido, remova este xfail."))
@pytest.mark.parametrize("campo", ["quantidade", "valor_unitario"])
def test_item_sem_quantidade_ou_valor_unitario_deveria_ser_rejeitado(banco, vendedor, comprador,
                                                                     produto, campo):
    id_nota = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    dados = {"quantidade": "1", "valor_unitario": "1", campo: None}
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(id_nota, produto, dados["quantidade"], dados["valor_unitario"], 1.0)


def test_itens_filtram_por_nota_e_paginam(banco, vendedor, comprador):
    p = [orm.create_produto(n, None, "UN") for n in "ABC"]
    n1 = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador, [item(p[0]), item(p[1])])
    n2 = orm.create_nota_fiscal("2024-01-02", 0.0, vendedor, comprador, [item(p[2])])
    assert [(i["id_nota"], i["id_produto"]) for i in orm.read_itens_nota()] == [
        (n1, p[0]), (n1, p[1]), (n2, p[2])]                         # id_nota=None: todas as notas
    assert [i["id_produto"] for i in orm.read_itens_nota(n1)] == [p[0], p[1]]
    assert [i["id_produto"] for i in orm.read_itens_nota(n1, limit=1, offset=1)] == [p[1]]
    assert orm.read_itens_nota(9999) == []


def test_relacao_n_para_n_entre_notas_e_produtos(banco, vendedor, comprador):
    p1 = orm.create_produto("A", None, "UN")
    p2 = orm.create_produto("B", None, "UN")
    n1 = orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador, [item(p1), item(p2)])
    n2 = orm.create_nota_fiscal("2024-01-02", 0.0, vendedor, comprador, [item(p1)])
    assert len(orm.read_itens_nota(n1)) == 2                           # nota com vários produtos
    assert {i["id_nota"] for i in orm.read_itens_nota() if i["id_produto"] == p1} == {n1, n2}


# ----- robustez da camada --------------------------------------------------
def test_apos_um_erro_de_integridade_a_camada_continua_utilizavel(banco):
    with pytest.raises(ErroIntegridade):
        orm.create_participante(None, "1")
    id_p = orm.create_participante("Ana", "1")
    assert orm.read_participante(id_p)["nome"] == "Ana"


def test_chaves_estrangeiras_estao_ativas_no_sqlite_temporario(banco, vendedor, comprador):
    """Sem PRAGMA foreign_keys o SQLite aceitaria um id_vendedor inexistente."""
    with pytest.raises(ErroIntegridade):
        orm.create_nota_fiscal("2024-01-01", 1.0, 424242, comprador)


def test_erro_de_integridade_nao_e_sqlite_error():
    assert issubclass(ErroIntegridade, Exception)
    assert not issubclass(ErroIntegridade, sqlite3.Error)


def test_caracteres_especiais_e_acentos_sao_preservados(banco):
    id_p = orm.create_participante("José D'Ávila & Filhos — «ÇÃO» 日本", "CNPJ: 12.345.678/0001-90")
    lido = orm.read_participante(id_p)
    assert lido["nome"] == "José D'Ávila & Filhos — «ÇÃO» 日本"
    assert lido["documento"] == "CNPJ: 12.345.678/0001-90"


def test_busca_trata_aspas_como_texto_e_nao_como_sql(banco):
    orm.create_participante("Ana", "1")
    assert orm.read_participantes(busca="'; DROP TABLE participante; --") == []
    assert contar(banco, "participante") == 1


# ===========================================================================
# 3. REPOSITÓRIO DOCUMENTAL (odm.py) — SEM Elasticsearch
# ===========================================================================
def nota_exemplo(**sobrescritas) -> dict:
    """Documento válido de nota fiscal."""
    doc = {
        "data_emissao": "2024-02-10",
        "valor_total": 30.0,
        "vendedor": {"nome": "Loja Beta Ltda", "documento": "12.345.678/0001-90"},
        "comprador": {"nome": "José Almeida", "documento": "111.222.333-44"},
        "itens": [{"nome_produto": "Café Torrado", "gtin": "7891000100103", "unidade": "UN",
                   "quantidade": 2.0, "valor_unitario": 15.0, "valor_total": 30.0}],
    }
    doc.update(sobrescritas)
    return doc


def _erro_es(cls, status):
    meta = ApiResponseMeta(status=status, http_version="1.1", headers=HttpHeaders(),
                           duration=0.0, node=NodeConfig("http", "localhost", 9200))
    return cls("erro simulado", meta, {})


@pytest.fixture
def es_falso(monkeypatch):
    """Cliente Elasticsearch simulado: nenhuma chamada de rede."""
    cliente = MagicMock(name="es_falso")
    monkeypatch.setattr(odm, "_cliente", cliente)
    monkeypatch.setattr(odm, "_indices_verificados", {config.ES_INDEX})
    return cliente


# ----- validar_nota --------------------------------------------------------
def test_validar_nota_aceita_documento_valido():
    odm.validar_nota(nota_exemplo())


@pytest.mark.parametrize("campo", ["data_emissao", "valor_total", "vendedor", "comprador"])
def test_validar_nota_exige_campos_obrigatorios(campo):
    doc = nota_exemplo()
    del doc[campo]
    with pytest.raises(ValueError, match=campo):
        odm.validar_nota(doc)


@pytest.mark.parametrize("vazio", [None, ""])
def test_validar_nota_trata_none_e_vazio_como_ausente(vazio):
    with pytest.raises(ValueError, match="data_emissao"):
        odm.validar_nota(nota_exemplo(data_emissao=vazio))


def test_validar_nota_aceita_valor_total_zero():
    odm.validar_nota(nota_exemplo(valor_total=0))


@pytest.mark.parametrize("papel", ["vendedor", "comprador"])
@pytest.mark.parametrize("falta", ["nome", "documento"])
def test_validar_nota_exige_nome_e_documento_dos_participantes(papel, falta):
    doc = nota_exemplo()
    doc[papel] = {k: v for k, v in doc[papel].items() if k != falta}
    with pytest.raises(ValueError, match=papel):
        odm.validar_nota(doc)
    odm.validar_nota(doc, estrito=False)          # carga do relacional: só exige as chaves


@pytest.mark.parametrize("papel", ["vendedor", "comprador"])
def test_validar_nota_participante_deve_ser_objeto(papel):
    with pytest.raises(ValueError, match="objeto"):
        odm.validar_nota(nota_exemplo(**{papel: "Fulano"}))


@pytest.mark.parametrize("itens", ["x", {"a": 1}, 5])
def test_validar_nota_itens_deve_ser_lista(itens):
    with pytest.raises(ValueError, match="itens"):
        odm.validar_nota(nota_exemplo(itens=itens))


def test_validar_nota_sem_itens_e_valido():
    doc = nota_exemplo()
    del doc["itens"]
    odm.validar_nota(doc)


# ----- classes de domínio e mapping ---------------------------------------
def test_corpo_do_indice_e_strict_e_define_os_campos():
    mapeamento = odm.corpo_indice()["mappings"]
    assert mapeamento["dynamic"] == "strict"
    props = mapeamento["properties"]
    assert set(props) == {"id_nota", "origem", "data_emissao", "valor_total", "vendedor",
                          "comprador", "itens"}
    assert props["id_nota"]["type"] == "keyword"
    assert props["origem"]["type"] == "keyword"
    assert props["data_emissao"] == {"type": "date", "format": "yyyy-MM-dd"}
    assert props["valor_total"]["type"] == "double"
    assert props["itens"]["type"] == "nested"
    assert props["vendedor"]["type"] == "object" and props["comprador"]["type"] == "object"


@pytest.mark.parametrize("papel", ["vendedor", "comprador"])
def test_mapping_de_participante(papel):
    props = odm.corpo_indice()["mappings"]["properties"][papel]["properties"]
    assert set(props) == {"id_participante", "nome", "documento", "tipo_pessoa"}
    assert props["nome"]["analyzer"] == "texto_sem_acento"
    assert set(props["nome"]["fields"]) == {"keyword", "ngram"}
    assert props["documento"]["type"] == "keyword"
    assert set(props["documento"]["fields"]) == {"digitos", "ngram"}
    assert props["documento"]["fields"]["digitos"]["normalizer"] == "digitos_norm"


def test_mapping_de_item():
    props = odm.corpo_indice()["mappings"]["properties"]["itens"]["properties"]
    assert set(props) == {"id_produto", "nome_produto", "gtin", "unidade", "quantidade",
                          "valor_unitario", "valor_total"}
    for campo in ("quantidade", "valor_unitario", "valor_total"):
        assert props[campo]["type"] == "double"       # float de 32 bits distorceria valores em reais
    assert set(props["nome_produto"]["fields"]) == {"keyword", "ngram"}
    assert set(props["gtin"]["fields"]) == {"digitos", "ngram"}


def test_analyzers_e_normalizer_do_indice():
    analise = odm.corpo_indice()["settings"]["analysis"]
    assert set(analise["analyzer"]) == {"texto_sem_acento", "ngram_sem_acento", "ngram_digitos"}
    assert analise["analyzer"]["texto_sem_acento"]["filter"] == ["lowercase", "asciifolding"]
    assert set(analise["normalizer"]) == {"digitos_norm"}
    assert analise["tokenizer"]["ngram_3_4"]["min_gram"] == 3
    assert analise["tokenizer"]["ngram_3_4"]["max_gram"] == 4


def test_documento_de_nota_converte_para_dict_com_a_estrutura_do_mapping():
    doc = odm.NotaFiscalDoc(**nota_exemplo())
    d = doc.to_dict()
    assert d["vendedor"]["nome"] == "Loja Beta Ltda"
    assert d["itens"][0]["nome_produto"] == "Café Torrado"


def test_from_es_preserva_o_source_sem_converter():
    hit = {"_id": "7", "_index": config.ES_INDEX, "_source": {"id_nota": 7, "data_emissao": "2024-01-02"}}
    doc = odm.NotaFiscalDoc.from_es(hit)
    assert doc.meta.id == "7"
    assert doc.data_emissao == "2024-01-02"               # continua texto, sem virar datetime


# ----- _preparar -----------------------------------------------------------
# [E2 T6.1 T4.3 RN20] DAQUI até `test_filtro_de_origem` e nos testes do mapping (`test_mapping_de_participante`, `test_corpo_do_indice_e_strict_e_define_os_campos`): REMOVER as verificações de `origem` e `tipo_pessoa`
# (propriedades esperadas do índice, `_preparar` com `origem`, `_query_filtros` com `origem`). Atualize os conjuntos de campos esperados do mapping.
def test_preparar_aplica_valores_padrao():
    d = odm._preparar({k: v for k, v in nota_exemplo().items() if k != "itens"})
    assert d["itens"] == [] and d["origem"] == "elastico" and d["id_nota"] is None


def test_preparar_preserva_origem_e_id_informados():
    d = odm._preparar(nota_exemplo(origem="relacional", id_nota=5))
    assert d["origem"] == "relacional" and d["id_nota"] == 5


def test_preparar_nao_altera_o_dicionario_original():
    original = nota_exemplo()
    odm._preparar(original)
    assert "origem" not in original and "id_nota" not in original


# ----- _query_filtros ------------------------------------------------------
def test_filtros_vazios_viram_match_all():
    assert odm._query_filtros(None).to_dict() == {"match_all": {}}
    assert odm._query_filtros({}).to_dict() == {"match_all": {}}
    assert odm._query_filtros({"texto": "", "origem": None}).to_dict() == {"match_all": {}}


def test_filtro_de_origem():
    q = odm._query_filtros({"origem": "relacional"}).to_dict()
    assert q["bool"]["filter"] == [{"term": {"origem": "relacional"}}]


def test_filtro_de_datas_usa_o_formato_do_mapping():
    q = odm._query_filtros({"data_inicial": "2024-01-01", "data_final": "2024-01-31"}).to_dict()
    assert q["bool"]["filter"] == [{"range": {"data_emissao": {
        "format": "yyyy-MM-dd", "gte": "2024-01-01", "lte": "2024-01-31"}}}]


def test_filtro_de_um_so_lado_deixa_o_outro_aberto():
    so_inicial = odm._query_filtros({"data_inicial": "2024-01-01"}).to_dict()["bool"]["filter"][0]
    so_final = odm._query_filtros({"data_final": "2024-01-31"}).to_dict()["bool"]["filter"][0]
    assert set(so_inicial["range"]["data_emissao"]) == {"format", "gte"}
    assert set(so_final["range"]["data_emissao"]) == {"format", "lte"}


def test_filtro_de_texto_busca_nome_documento_e_produto():
    q = odm._query_filtros({"texto": "José 12.345"}).to_dict()
    should = q["bool"]["must"][0]["bool"]["should"]
    assert q["bool"]["must"][0]["bool"]["minimum_should_match"] == 1
    assert {"term": {"vendedor.documento.digitos": "12345"}} in should      # máscara é ignorada
    assert {"term": {"comprador.documento.digitos": "12345"}} in should
    assert should[0]["multi_match"]["fields"] == ["vendedor.nome", "comprador.nome"]
    assert any("nested" in c and c["nested"]["path"] == "itens" for c in should)


def test_filtro_de_texto_sem_digitos_nao_casa_documento_por_engano():
    should = odm._query_filtros({"texto": "Maria"}).to_dict()["bool"]["must"][0]["bool"]["should"]
    assert {"term": {"vendedor.documento.digitos": "-"}} in should          # valor impossível


def test_filtros_combinados():
    q = odm._query_filtros({"texto": "x", "origem": "elastico", "data_inicial": "2024-01-01"}).to_dict()
    assert len(q["bool"]["filter"]) == 2 and len(q["bool"]["must"]) == 1


# ----- CRUD com cliente simulado ------------------------------------------
def test_create_nota_doc_com_id_nota_usa_o_id_como_chave(es_falso):
    es_falso.index.return_value = {"_id": "10", "result": "created", "_version": 1}
    assert odm.create_nota_doc(nota_exemplo(id_nota=10, origem="relacional"), refresh=True) == "10"
    chamada = es_falso.index.call_args.kwargs
    assert chamada["id"] == "10" and chamada["index"] == config.ES_INDEX and chamada["refresh"] is True
    assert chamada["body"]["id_nota"] == 10 and chamada["body"]["origem"] == "relacional"


def test_create_nota_doc_sem_id_nota_deixa_o_id_para_o_elastic(es_falso):
    es_falso.index.return_value = {"_id": "gerado123", "result": "created", "_version": 1}
    assert odm.create_nota_doc(nota_exemplo()) == "gerado123"
    chamada = es_falso.index.call_args.kwargs
    assert chamada.get("id") is None
    assert chamada["body"]["id_nota"] is None and chamada["body"]["origem"] == "elastico"
    assert chamada["body"]["itens"][0]["nome_produto"] == "Café Torrado"


def test_create_nota_doc_invalida_nao_chama_o_elastic(es_falso):
    with pytest.raises(ValueError):
        odm.create_nota_doc(nota_exemplo(data_emissao=None))
    es_falso.index.assert_not_called()


def test_create_nota_doc_grava_null_em_vez_de_omitir_campos(es_falso):
    es_falso.index.return_value = {"_id": "1", "result": "created", "_version": 1}
    odm.create_nota_doc(nota_exemplo(id_nota=1))
    assert "id_nota" in es_falso.index.call_args.kwargs["body"]


def test_read_nota_doc_devolve_dict_com_id(es_falso):
    fonte = {"id_nota": 7, "origem": "relacional", "data_emissao": "2024-01-02", "valor_total": 5.0,
             "vendedor": {"nome": "A", "documento": "1"}, "comprador": {"nome": "B", "documento": "2"},
             "itens": []}
    es_falso.get.return_value = {"_index": config.ES_INDEX, "_id": "7", "found": True, "_source": fonte}
    assert odm.read_nota_doc(7) == {"_id": "7", **fonte}
    assert es_falso.get.call_args.kwargs["id"] == "7"           # aceita int, usa str


def test_read_nota_doc_inexistente_devolve_none(es_falso):
    es_falso.get.side_effect = _erro_es(NotFoundError, 404)
    assert odm.read_nota_doc(8) is None
    es_falso.get.side_effect = None
    es_falso.get.return_value = {"_id": "9", "found": False}
    assert odm.read_nota_doc(9) is None


def test_update_nota_doc_parcial(es_falso):
    es_falso.update.return_value = {"_version": 2, "result": "updated"}
    assert odm.update_nota_doc(7, {"valor_total": 9.0}, refresh=True) is True
    chamada = es_falso.update.call_args.kwargs
    assert chamada["id"] == "7" and chamada["refresh"] is True
    assert chamada["body"]["doc"] == {"valor_total": 9.0}       # só o que foi informado


def test_update_nota_doc_inexistente_devolve_false(es_falso):
    es_falso.update.side_effect = _erro_es(NotFoundError, 404)
    assert odm.update_nota_doc(7, {"valor_total": 9.0}) is False


def test_update_nota_doc_sem_campos_so_confere_a_existencia(es_falso):
    es_falso.get.return_value = {"_id": "7", "found": True, "_source": {"id_nota": 7}}
    assert odm.update_nota_doc(7, {}) is True
    es_falso.get.return_value = {"_id": "8", "found": False}
    assert odm.update_nota_doc(8, {}) is False
    es_falso.update.assert_not_called()


def test_delete_nota_doc(es_falso):
    es_falso.delete.return_value = {"result": "deleted"}
    assert odm.delete_nota_doc(7, refresh=True) is True
    assert es_falso.delete.call_args.kwargs["id"] == "7"
    es_falso.delete.side_effect = _erro_es(NotFoundError, 404)
    assert odm.delete_nota_doc(7) is False


def test_count_notas_doc(es_falso):
    es_falso.count.return_value = {"count": 4}
    assert odm.count_notas_doc({"origem": "relacional"}) == 4
    assert es_falso.count.call_args.kwargs["query"]["bool"]["filter"] == [
        {"term": {"origem": "relacional"}}]


def test_read_notas_doc_pagina_e_ordena_por_data_decrescente(es_falso):
    fonte = {"id_nota": 7, "origem": "relacional", "data_emissao": "2024-01-02", "valor_total": 5.0}
    resposta = MagicMock()
    resposta.body = {"took": 1, "timed_out": False, "_shards": {}, "hits": {
        "total": {"value": 1, "relation": "eq"}, "max_score": None,
        "hits": [{"_index": config.ES_INDEX, "_id": "7", "_score": None, "_source": fonte}]}}
    es_falso.search.return_value = resposta
    assert odm.read_notas_doc({"origem": "relacional"}, limit=3, offset=6) == [{"_id": "7", **fonte}]
    corpo = es_falso.search.call_args.kwargs["body"]
    assert corpo["from"] == 6 and corpo["size"] == 3
    assert corpo["sort"] == [{"data_emissao": {"order": "desc"}}]


def test_create_notas_em_lote_valida_de_forma_nao_estrita(es_falso, monkeypatch):
    capturado = {}

    def bulk_falso(cliente, acoes, **kw):
        capturado["acoes"] = list(acoes)
        return len(capturado["acoes"]), []

    monkeypatch.setattr(odm.helpers, "bulk", bulk_falso)
    docs = [nota_exemplo(id_nota=i, origem="relacional",
                         vendedor={"nome": None, "documento": None}) for i in (1, 2, 3)]
    assert odm.create_notas_doc_em_lote(docs) == 3
    assert [a["_id"] for a in capturado["acoes"]] == ["1", "2", "3"]      # _id estável = id_nota


def test_create_notas_em_lote_rejeita_documento_sem_chaves(es_falso, monkeypatch):
    monkeypatch.setattr(odm.helpers, "bulk", lambda c, acoes, **kw: (len(list(acoes)), []))
    with pytest.raises(ValueError):
        odm.create_notas_doc_em_lote([nota_exemplo(data_emissao=None)])


# ===========================================================================
# 4. REPOSITÓRIO DOCUMENTAL (odm.py) — COM Elasticsearch (índice temporário)
# ===========================================================================
def _es_ativo() -> bool:
    try:
        return bool(odm.get_client().ping())
    except Exception:
        return False


ES_ATIVO = _es_ativo()
requer_es = pytest.mark.skipif(not ES_ATIVO, reason=f"Elasticsearch indisponível em {config.ES_URL}")


@pytest.fixture
def indice(monkeypatch):
    """Índice exclusivo do teste; o índice real (config.ES_INDEX) nunca é tocado."""
    nome = f"notas_fiscais_teste_{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(config, "ES_INDEX", nome)
    odm._indices_verificados.discard(nome)
    es = odm.get_client()
    odm.recriar_indice(es)
    yield es
    es.indices.delete(index=nome, ignore_unavailable=True)
    odm._indices_verificados.discard(nome)


def gravar(**sobrescritas) -> str:
    return odm.create_nota_doc(nota_exemplo(**sobrescritas), refresh=True)


@requer_es
class TestOdmComElasticsearch:
    # ----- create ---------------------------------------------------------
    def test_create_com_id_nota_usa_o_id_como_chave(self, indice):
        assert gravar(id_nota=10, origem="relacional") == "10"
        assert odm.read_nota_doc(10)["_id"] == "10"

    def test_recriar_com_o_mesmo_id_nota_sobrescreve(self, indice):
        gravar(id_nota=10, valor_total=1.0)
        gravar(id_nota=10, valor_total=2.0)
        assert odm.count_notas_doc() == 1
        assert odm.read_nota_doc(10)["valor_total"] == 2.0

    def test_create_sem_id_nota_gera_id_e_marca_origem_elastico(self, indice):
        id_doc = gravar()
        lido = odm.read_nota_doc(id_doc)
        assert id_doc and lido["id_nota"] is None and lido["origem"] == "elastico"

    def test_create_invalido_levanta_value_error_e_nao_grava(self, indice):
        with pytest.raises(ValueError):
            odm.create_nota_doc(nota_exemplo(vendedor={"nome": "só nome"}), refresh=True)
        assert odm.count_notas_doc() == 0

    def test_create_em_lote_grava_n_documentos_e_nao_duplica(self, indice):
        docs = [nota_exemplo(id_nota=i, origem="relacional") for i in range(1, 6)]
        assert odm.create_notas_doc_em_lote(docs) == 5
        indice.indices.refresh(index=config.ES_INDEX)
        assert odm.count_notas_doc() == 5
        odm.create_notas_doc_em_lote(docs)                    # segunda execução
        indice.indices.refresh(index=config.ES_INDEX)
        assert odm.count_notas_doc() == 5

    # ----- mapping --------------------------------------------------------
    def test_mapping_strict_rejeita_campo_desconhecido(self, indice):
        with pytest.raises(BadRequestError):
            indice.index(index=config.ES_INDEX, document={**nota_exemplo(), "campo_novo": 1})

    def test_mapping_strict_rejeita_campo_desconhecido_dentro_do_item(self, indice):
        doc = nota_exemplo()
        doc["itens"][0]["campo_novo"] = "x"
        with pytest.raises(BadRequestError):
            indice.index(index=config.ES_INDEX, document=doc)

    @pytest.mark.parametrize("data", ["10/02/2024", "2024-2-10", "ontem", "2024-13-01"])
    def test_data_fora_de_aaaa_mm_dd_e_rejeitada(self, indice, data):
        with pytest.raises(BadRequestError):
            indice.index(index=config.ES_INDEX, document=nota_exemplo(data_emissao=data))

    def test_valor_total_nao_numerico_e_rejeitado(self, indice):
        with pytest.raises(BadRequestError):
            indice.index(index=config.ES_INDEX, document=nota_exemplo(valor_total="muito"))

    def test_itens_sao_nested(self, indice):
        """nome_produto A e gtin B só casam quando pertencem ao MESMO item."""
        itens = [
            {"nome_produto": "Arroz", "gtin": "7891000000011", "unidade": "KG",
             "quantidade": 1, "valor_unitario": 5, "valor_total": 5},
            {"nome_produto": "Feijão", "gtin": "7891000000022", "unidade": "KG",
             "quantidade": 1, "valor_unitario": 7, "valor_total": 7},
        ]
        gravar(itens=itens)

        def casa(nome, gtin):
            q = {"nested": {"path": "itens", "query": {"bool": {"must": [
                {"match": {"itens.nome_produto": nome}},
                {"term": {"itens.gtin": gtin}}]}}}}
            return indice.count(index=config.ES_INDEX, query=q)["count"]

        assert casa("Arroz", "7891000000011") == 1      # mesmo item
        assert casa("Arroz", "7891000000022") == 0      # itens diferentes: não casa

    def test_valores_monetarios_nao_perdem_precisao(self, indice):
        gravar(id_nota=1, valor_total=1234.56)
        assert odm.read_nota_doc(1)["valor_total"] == 1234.56
        res = indice.search(index=config.ES_INDEX, query={"term": {"valor_total": 1234.56}})
        assert res["hits"]["total"]["value"] == 1          # double, não float de 32 bits

    # ----- read -----------------------------------------------------------
    def test_read_devolve_o_documento_com_id(self, indice):
        gravar(id_nota=3, origem="relacional")
        lido = odm.read_nota_doc(3)
        assert lido["_id"] == "3" and lido["data_emissao"] == "2024-02-10"
        assert lido["vendedor"]["nome"] == "Loja Beta Ltda"
        assert lido["itens"][0]["nome_produto"] == "Café Torrado"

    def test_read_inexistente_devolve_none(self, indice):
        assert odm.read_nota_doc("nao-existe") is None

    def test_read_aceita_id_inteiro_ou_texto(self, indice):
        gravar(id_nota=4)
        assert odm.read_nota_doc(4)["_id"] == odm.read_nota_doc("4")["_id"] == "4"

    def test_listagem_vazia_em_indice_vazio(self, indice):
        assert odm.read_notas_doc() == [] and odm.count_notas_doc() == 0

    def test_listagem_ordena_por_data_desc_e_pagina(self, indice):
        for i, d in enumerate(["2024-01-05", "2024-03-01", "2024-02-10", "2024-04-15", "2024-01-20"], 1):
            gravar(id_nota=i, data_emissao=d)
        datas = lambda **kw: [n["data_emissao"] for n in odm.read_notas_doc(**kw)]   # noqa: E731
        assert datas() == ["2024-04-15", "2024-03-01", "2024-02-10", "2024-01-20", "2024-01-05"]
        assert datas(limit=2) == ["2024-04-15", "2024-03-01"]
        assert datas(limit=2, offset=2) == ["2024-02-10", "2024-01-20"]
        assert datas(limit=10, offset=10) == []
        assert odm.count_notas_doc() == 5               # o total ignora limit/offset

    def test_filtro_de_datas_e_de_um_dia(self, indice):
        for i, d in enumerate(["2024-01-05", "2024-02-10", "2024-02-20", "2024-03-01"], 1):
            gravar(id_nota=i, data_emissao=d)
        f = lambda **kw: sorted(n["data_emissao"] for n in odm.read_notas_doc(kw))   # noqa: E731
        assert f(data_inicial="2024-02-10") == ["2024-02-10", "2024-02-20", "2024-03-01"]
        assert f(data_final="2024-02-10") == ["2024-01-05", "2024-02-10"]
        assert f(data_inicial="2024-02-01", data_final="2024-02-28") == ["2024-02-10", "2024-02-20"]
        assert f(data_inicial="2024-02-10", data_final="2024-02-10") == ["2024-02-10"]
        assert odm.count_notas_doc({"data_inicial": "2024-02-10", "data_final": "2024-02-10"}) == 1

    def test_filtro_de_origem(self, indice):
        gravar(id_nota=1, origem="relacional")
        gravar(id_nota=2, origem="relacional")
        gravar()
        assert odm.count_notas_doc({"origem": "relacional"}) == 2
        assert odm.count_notas_doc({"origem": "elastico"}) == 1
        assert {n["origem"] for n in odm.read_notas_doc({"origem": "elastico"})} == {"elastico"}

    def test_filtro_de_texto_por_nome(self, indice):
        gravar(id_nota=1, comprador={"nome": "Carla Souza", "documento": "100"})
        gravar(id_nota=2, comprador={"nome": "Pedro Gomes", "documento": "200"})
        achados = odm.read_notas_doc({"texto": "Carla"})
        assert [n["_id"] for n in achados] == ["1"]

    def test_filtro_de_texto_por_nome_do_vendedor(self, indice):
        gravar(id_nota=1, vendedor={"nome": "Mercearia Aurora", "documento": "300"})
        gravar(id_nota=2)
        assert [n["_id"] for n in odm.read_notas_doc({"texto": "Aurora"})] == ["1"]

    def test_filtro_de_texto_por_documento_com_e_sem_mascara(self, indice):
        gravar(id_nota=1, vendedor={"nome": "Alfa", "documento": "CNPJ: 21.667.453/0001-46"})
        gravar(id_nota=2, vendedor={"nome": "Beta", "documento": "99999999000199"})
        for termo in ("21667453000146", "21.667.453/0001-46", "CNPJ: 21.667.453/0001-46"):
            assert [n["_id"] for n in odm.read_notas_doc({"texto": termo})] == ["1"], termo

    def test_filtro_de_texto_por_nome_de_produto(self, indice):
        item_a = {"nome_produto": "Parafuso Sextavado", "gtin": "111", "unidade": "UN",
                  "quantidade": 1, "valor_unitario": 1, "valor_total": 1}
        item_b = {**item_a, "nome_produto": "Martelo de Borracha", "gtin": "222"}
        gravar(id_nota=1, itens=[item_a])
        gravar(id_nota=2, itens=[item_b])
        assert [n["_id"] for n in odm.read_notas_doc({"texto": "Parafuso"})] == ["1"]

    def test_busca_ignora_acento_e_caixa(self, indice):
        gravar(id_nota=1, comprador={"nome": "José Almeida", "documento": "100"})
        for termo in ("jose", "JOSÉ", "José", "jOsE"):
            assert [n["_id"] for n in odm.read_notas_doc({"texto": termo})] == ["1"], termo

    def test_busca_tolera_erro_de_digitacao(self, indice):
        gravar(id_nota=1, comprador={"nome": "Fernando Albuquerque", "documento": "100"})
        assert [n["_id"] for n in odm.read_notas_doc({"texto": "Fernanda Albuquerque"})] == ["1"]

    def test_filtros_combinados(self, indice):
        gravar(id_nota=1, origem="relacional", data_emissao="2024-01-10",
               comprador={"nome": "Carla Souza", "documento": "100"})
        gravar(id_nota=2, origem="elastico", data_emissao="2024-01-10",
               comprador={"nome": "Carla Souza", "documento": "100"})
        gravar(id_nota=3, origem="relacional", data_emissao="2024-05-10",
               comprador={"nome": "Carla Souza", "documento": "100"})
        filtros = {"texto": "Carla", "origem": "relacional", "data_final": "2024-02-01"}
        assert [n["_id"] for n in odm.read_notas_doc(filtros)] == ["1"]
        assert odm.count_notas_doc(filtros) == 1

    # ----- update ---------------------------------------------------------
    def test_update_parcial_nao_perde_o_resto(self, indice):
        gravar(id_nota=1, origem="relacional")
        assert odm.update_nota_doc(1, {"valor_total": 99.5}, refresh=True) is True
        lido = odm.read_nota_doc(1)
        assert lido["valor_total"] == 99.5
        assert lido["vendedor"]["nome"] == "Loja Beta Ltda"
        assert lido["itens"][0]["nome_produto"] == "Café Torrado"
        assert lido["origem"] == "relacional"

    def test_update_de_itens_substitui_a_lista_inteira(self, indice):
        gravar(id_nota=1)
        novos = [{"nome_produto": "Novo A", "gtin": "1", "unidade": "UN",
                  "quantidade": 1, "valor_unitario": 1, "valor_total": 1},
                 {"nome_produto": "Novo B", "gtin": "2", "unidade": "UN",
                  "quantidade": 1, "valor_unitario": 1, "valor_total": 1}]
        assert odm.update_nota_doc(1, {"itens": novos}, refresh=True) is True
        assert [i["nome_produto"] for i in odm.read_nota_doc(1)["itens"]] == ["Novo A", "Novo B"]

    def test_update_inexistente_devolve_false(self, indice):
        assert odm.update_nota_doc("nao-existe", {"valor_total": 1.0}) is False

    def test_update_sem_campos_so_confere_a_existencia(self, indice):
        gravar(id_nota=1)
        assert odm.update_nota_doc(1, {}) is True
        assert odm.update_nota_doc(2, {}) is False

    def test_update_com_campo_fora_do_mapping_e_rejeitado(self, indice):
        gravar(id_nota=1)
        with pytest.raises(BadRequestError):
            odm.update_nota_doc(1, {"campo_novo": 1}, refresh=True)

    # ----- delete ---------------------------------------------------------
    def test_delete_remove_o_documento(self, indice):
        gravar(id_nota=1)
        assert odm.delete_nota_doc(1, refresh=True) is True
        assert odm.read_nota_doc(1) is None
        assert odm.count_notas_doc() == 0

    def test_segundo_delete_devolve_false(self, indice):
        gravar(id_nota=1)
        odm.delete_nota_doc(1, refresh=True)
        assert odm.delete_nota_doc(1, refresh=True) is False

    def test_ciclo_completo_create_read_update_delete(self, indice):
        id_doc = gravar()
        assert odm.read_nota_doc(id_doc)["valor_total"] == 30.0
        assert odm.update_nota_doc(id_doc, {"valor_total": 45.0}, refresh=True) is True
        assert odm.read_nota_doc(id_doc)["valor_total"] == 45.0
        assert odm.delete_nota_doc(id_doc, refresh=True) is True
        assert odm.read_nota_doc(id_doc) is None

    # ----- índice ---------------------------------------------------------
    def test_recriar_indice_apaga_os_documentos(self, indice):
        gravar(id_nota=1)
        odm.recriar_indice(indice)
        assert odm.count_notas_doc() == 0

    def test_garantir_indice_nao_apaga_nada(self, indice):
        gravar(id_nota=1)
        odm.garantir_indice(indice)
        assert odm.count_notas_doc() == 1

    def test_garantir_indice_cria_quando_nao_existe(self, indice):
        indice.indices.delete(index=config.ES_INDEX)
        odm.garantir_indice(indice)
        assert indice.indices.exists(index=config.ES_INDEX)

    def test_o_indice_real_nao_e_usado_pelos_testes(self, indice):
        assert config.ES_INDEX.startswith("notas_fiscais_teste_")


# ===========================================================================
# 5. INTEGRADOR sobre um SQLite de teste (relacional -> documento)
# ===========================================================================
@pytest.fixture
def banco_populado(banco, vendedor, comprador, produto):
    """Duas notas (a segunda com dois itens) e um participante que é vendedor e comprador."""
    p2 = orm.create_produto("Arroz 5kg", None, "KG")
    n1 = orm.create_nota_fiscal("2024-02-10", 30.0, vendedor, comprador,
                                [item(produto, "2", "15.00", 30.0)])
    n2 = orm.create_nota_fiscal("2024-03-05", 70.0, comprador, vendedor,
                                [item(produto, "1", "15.00", 15.0), item(p2, "11", "5.00", 55.0)])
    return {"banco": banco, "notas": [n1, n2], "vendedor": vendedor, "comprador": comprador,
            "produto": produto, "p2": p2}


def test_montar_documentos_gera_um_documento_por_nota(banco_populado):
    docs = integrador.montar_documentos(banco_populado["banco"])
    assert [d["id_nota"] for d in docs] == banco_populado["notas"]
    assert {d["origem"] for d in docs} == {"relacional"}


def test_montar_documentos_junta_participantes_e_itens(banco_populado):
    d1, d2 = integrador.montar_documentos(banco_populado["banco"])
    assert d1["data_emissao"] == "2024-02-10" and d1["valor_total"] == 30.0
    assert d1["vendedor"] == {"id_participante": banco_populado["vendedor"],
                              "nome": "Loja Beta Ltda", "documento": "12.345.678/0001-90"}
    assert d1["comprador"]["nome"] == "Ana Souza"
    assert [i["nome_produto"] for i in d1["itens"]] == ["Café 500g"]
    assert [i["nome_produto"] for i in d2["itens"]] == ["Café 500g", "Arroz 5kg"]
    assert d1["itens"][0]["gtin"] == "7891000100103" and d1["itens"][0]["unidade"] == "UN"


def test_montar_documentos_nota_sem_itens_tem_lista_vazia(banco, vendedor, comprador):
    orm.create_nota_fiscal("2024-01-01", 0.0, vendedor, comprador)
    assert integrador.montar_documentos(banco)[0]["itens"] == []


def test_montar_documentos_nao_compartilha_participantes_entre_notas(banco_populado):
    """O mesmo participante aparece em duas notas: alterar um documento não pode afetar o outro."""
    d1, d2 = integrador.montar_documentos(banco_populado["banco"])
    d1["vendedor"]["nome"] = "ALTERADO"         # na nota 2 a Loja Beta é a compradora
    assert d2["comprador"]["nome"] == "Loja Beta Ltda" and d2["vendedor"]["nome"] == "Ana Souza"


def test_montar_documentos_banco_vazio(banco):
    assert integrador.montar_documentos(banco) == []


def test_montar_documentos_gera_documentos_validos_para_o_odm(banco_populado):
    for d in integrador.montar_documentos(banco_populado["banco"]):
        odm.validar_nota(d)


# [E2 T6.1 T7.1] REMOVER os 3 testes de normalização do integrador (`..._desativada_...`, `test_montar_documentos_nao_normaliza_por_padrao`, `..._com_normalizacao_ligada_...`) e
# `test_carga_com_normalizacao_tambem_indexa`; `normalizar_nota` deixa de existir. `test_montar_documentos_*` permanece (sem `origem`).
def test_normalizar_nota_desativada_devolve_o_documento_inalterado(banco_populado):
    doc = integrador.montar_documentos(banco_populado["banco"])[0]
    copia = {**doc, "vendedor": dict(doc["vendedor"]), "itens": [dict(i) for i in doc["itens"]]}
    assert integrador.normalizar_nota(doc, desativar_normalizacao=True) == copia
    assert integrador.normalizar_nota(doc) == copia            # padrão: desativada


def test_montar_documentos_nao_normaliza_por_padrao(banco_populado):
    d = integrador.montar_documentos(banco_populado["banco"])[0]
    assert d["vendedor"]["documento"] == "12.345.678/0001-90"           # máscara preservada
    assert d["itens"][0]["quantidade"] == "2"                           # continua texto


def test_montar_documentos_com_normalizacao_ligada_limpa_os_dados(banco_populado):
    d = integrador.montar_documentos(banco_populado["banco"], desativar_normalizacao=False)[0]
    assert d["vendedor"]["documento"] == "12345678000190"
    assert d["itens"][0]["quantidade"] == 2.0


def test_montar_documentos_nao_altera_o_banco(banco_populado):
    antes = {t: contar(banco_populado["banco"], t) for t in ("participante", "produto", "nota_fiscal", "item_nota")}
    integrador.montar_documentos(banco_populado["banco"], desativar_normalizacao=False)
    depois = {t: contar(banco_populado["banco"], t) for t in antes}
    assert antes == depois


@requer_es
class TestIntegradorComElasticsearch:
    def test_carga_deixa_a_contagem_igual_a_do_relacional(self, indice, banco_populado):
        resumo = integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        assert resumo["notas_no_relacional"] == 2
        assert odm.count_notas_doc() == contar(banco_populado["banco"], "nota_fiscal") == 2

    def test_duas_execucoes_nao_duplicam(self, indice, banco_populado):
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        assert odm.count_notas_doc() == 2

    def test_id_do_documento_e_o_id_da_nota(self, indice, banco_populado):
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        for id_nota in banco_populado["notas"]:
            assert odm.read_nota_doc(id_nota)["_id"] == str(id_nota)

    def test_dados_antigos_do_elastic_somem(self, indice, banco_populado):
        gravar(id_nota=999, origem="elastico")
        gravar()
        assert odm.count_notas_doc() == 2
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        assert odm.read_nota_doc(999) is None
        assert odm.count_notas_doc({"origem": "elastico"}) == 0

    def test_documentos_carregados_sao_pesquisaveis(self, indice, banco_populado):
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice)
        assert len(odm.read_notas_doc({"texto": "Souza"})) == 2
        assert len(odm.read_notas_doc({"texto": "arroz"})) == 1
        assert len(odm.read_notas_doc({"texto": "12345678000190"})) == 2     # documento sem máscara

    def test_carga_com_normalizacao_tambem_indexa(self, indice, banco_populado):
        integrador.sincronizar_relacional_para_elastic(banco_populado["banco"], indice,
                                                       desativar_normalizacao=False)
        assert odm.count_notas_doc() == 2
        assert odm.read_nota_doc(banco_populado["notas"][0])["vendedor"]["documento"] == "12345678000190"
