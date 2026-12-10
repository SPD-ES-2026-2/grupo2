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
  4. Integrador (montar_documentos) sobre um SQLite de teste.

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
from elasticsearch import NotFoundError

from src import config
from src.integracao import integrador
from src.persistencia import models, odm, orm
from src.persistencia.orm import ErroIntegridade, ErroRegra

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


def item(id_produto, quantidade="1", valor_unitario="10.00") -> dict:
    """Item de entrada: o valor_total NUNCA é informado, é sempre calculado pelo orm."""
    return {"id_produto": id_produto, "quantidade": quantidade, "valor_unitario": valor_unitario}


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
    id_nota = orm.create_nota_fiscal("2024-02-10", vendedor, comprador,
                                     [item(produto, "2", "15.00")])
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
        "AND name NOT IN ('outbox_evento', 'integracao_estado', 'processo_sinal')")]   # só as tabelas de negócio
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
def test_participante_ciclo_completo(banco):
    id_p = orm.create_participante("Maria", "123")
    assert orm.read_participante(id_p) == {"id_participante": id_p, "nome": "Maria", "documento": "123"}
    assert orm.update_participante(id_p, nome="Maria S.") is True
    assert orm.read_participante(id_p)["nome"] == "Maria S." and orm.read_participante(id_p)["documento"] == "123"
    assert orm.delete_participante(id_p) is True
    assert orm.read_participante(id_p) is None
    assert orm.delete_participante(id_p) is False
    assert orm.update_participante(id_p, nome="x") is False


def test_participantes_ordem_limit_offset_e_busca(banco):
    ids = [orm.create_participante(f"Pessoa {i}", f"doc{i}") for i in range(5)]
    assert [p["id_participante"] for p in orm.read_participantes()] == ids
    assert [p["id_participante"] for p in orm.read_participantes(limit=2, offset=1)] == ids[1:3]
    assert [p["id_participante"] for p in orm.read_participantes(busca="doc3")] == [ids[3]]
    assert orm.read_participantes(busca="nada") == []


@pytest.mark.parametrize(("nome", "documento"), [(None, "1"), ("", "1"), ("  ", "1"), ("A", None), ("A", "")])
def test_participante_sem_campo_obrigatorio_e_rejeitado(banco, nome, documento):
    with pytest.raises(ErroIntegridade):
        orm.create_participante(nome, documento)
    assert contar(banco, "participante") == 0


def test_participante_em_uso_nao_pode_ser_apagado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.delete_participante(nota["id_vendedor"])
    assert orm.read_participante(nota["id_vendedor"]) is not None


def test_participante_pode_ser_apagado_depois_de_apagar_a_nota(banco, nota):
    orm.delete_nota_fiscal(nota["id_nota"])
    assert orm.delete_participante(nota["id_vendedor"]) is True


def test_produto_ciclo_completo(banco):
    id_p = orm.create_produto("Café", "789", "UN")
    assert orm.read_produto(id_p) == {"id_produto": id_p, "nome_produto": "Café", "gtin": "789", "unidade": "UN"}
    assert orm.update_produto(id_p, unidade="KG") is True
    assert orm.read_produto(id_p)["unidade"] == "KG"
    assert orm.delete_produto(id_p) is True
    assert orm.read_produto(id_p) is None and orm.delete_produto(id_p) is False


def test_produto_gtin_e_opcional_mas_nome_e_unidade_sao_obrigatorios(banco):
    assert orm.read_produto(orm.create_produto("Sem GTIN", None, "UN"))["gtin"] is None
    for args in [(None, "1", "UN"), ("", "1", "UN"), ("A", "1", None), ("A", "1", " ")]:
        with pytest.raises(ErroIntegridade):
            orm.create_produto(*args)


def test_produtos_listagem_limit_offset_e_busca(banco):
    ids = [orm.create_produto(f"Prod {i}", f"78910{i}", "UN") for i in range(4)]
    assert [p["id_produto"] for p in orm.read_produtos(limit=2, offset=2)] == ids[2:]
    assert [p["id_produto"] for p in orm.read_produtos(busca="Prod 1")] == [ids[1]]
    assert [p["id_produto"] for p in orm.read_produtos(busca="789103")] == [ids[3]]


def test_produto_usado_em_item_nao_pode_ser_apagado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.delete_produto(nota["id_produto"])


def test_parecidos_comparam_so_os_digitos(banco, vendedor, produto):
    assert [p["id_participante"] for p in orm.parecidos_participante("12345678000190")] == [vendedor]
    assert orm.parecidos_participante("abc") == []
    assert [p["id_produto"] for p in orm.parecidos_produto("7891000100103")] == [produto]
    assert orm.parecidos_produto("") == []


# ----- nota ----------------------------------------------------------------
def test_nota_calcula_totais(banco, vendedor, comprador, produto):
    p2 = orm.create_produto("Arroz", None, "KG")
    id_nota = orm.create_nota_fiscal("2024-03-01", vendedor, comprador,
                                     [item(produto, "2", "15.00"), item(p2, "1.5", "3.33")])
    n = orm.read_nota_fiscal_completa(id_nota)
    assert [i["valor_total"] for i in n["itens"]] == [30.0, 5.0]      # 1.5 × 3.33 = 4.995 → 5.00
    assert n["valor_total"] == 35.0


def test_calcular_total_item_arredonda_meio_para_cima():
    assert orm.calcular_total_item("1", "0.125") == 0.13
    assert orm.calcular_total_item("3", "0.1") == 0.3
    assert orm.calcular_total_item("2", "0") == 0.0


@pytest.mark.parametrize(("quantidade", "valor"), [
    (None, "1"), ("", "1"), ("0", "1"), ("-1", "1"), ("abc", "1"), ("1,5", "1"),
    ("1", None), ("1", ""), ("1", "-0.01"), ("1", "x"), ("NaN", "1"), ("1", "Infinity")])
def test_calcular_total_item_rejeita_valores_invalidos(quantidade, valor):
    with pytest.raises(ErroRegra):
        orm.calcular_total_item(quantidade, valor)


def test_nota_ciclo_completo(banco, vendedor, comprador, produto):
    id_nota = orm.create_nota_fiscal("2024-02-10", vendedor, comprador, [item(produto)])
    assert orm.read_nota_fiscal(id_nota) == {"id_nota": id_nota, "data_emissao": "2024-02-10",
                                             "valor_total": 10.0, "id_vendedor": vendedor,
                                             "id_comprador": comprador}
    assert orm.update_nota_fiscal(id_nota, data_emissao="2024-02-11") is True
    assert orm.read_nota_fiscal(id_nota)["data_emissao"] == "2024-02-11"
    assert orm.delete_nota_fiscal(id_nota) is True
    assert orm.read_nota_fiscal(id_nota) is None and orm.delete_nota_fiscal(id_nota) is False
    assert orm.update_nota_fiscal(id_nota, data_emissao="2024-01-01") is False


def test_nota_inexistente(banco):
    assert orm.read_nota_fiscal(99) is None and orm.read_nota_fiscal_completa(99) is None


def test_nota_data_entra_como_str_ou_date(banco, vendedor, comprador, produto):
    a = orm.create_nota_fiscal(date(2024, 5, 6), vendedor, comprador, [item(produto)])
    assert orm.read_nota_fiscal(a)["data_emissao"] == "2024-05-06"


def test_nota_exige_data_valida(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("", vendedor, comprador, [item(produto)])
    with pytest.raises(ValueError):
        orm.create_nota_fiscal("32/13/2024", vendedor, comprador, [item(produto)])
    assert contar(banco, "nota_fiscal") == 0


def test_nota_exige_vendedor_comprador_e_pelo_menos_um_item(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra, match="vendedor"):
        orm.create_nota_fiscal("2024-01-01", None, comprador, [item(produto)])
    with pytest.raises(ErroRegra, match="comprador"):
        orm.create_nota_fiscal("2024-01-01", vendedor, None, [item(produto)])
    for itens in (None, []):
        with pytest.raises(ErroRegra, match="item"):
            orm.create_nota_fiscal("2024-01-01", vendedor, comprador, itens)
    assert contar(banco, "nota_fiscal") == 0


def test_vendedor_pode_ser_igual_ao_comprador(banco, vendedor, produto):
    id_nota = orm.create_nota_fiscal("2024-01-01", vendedor, vendedor, [item(produto)])
    n = orm.read_nota_fiscal(id_nota)
    assert n["id_vendedor"] == n["id_comprador"] == vendedor


def test_participante_inexistente_e_rejeitado(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", 999, comprador, [item(produto)])
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", vendedor, 999, [item(produto)])


def test_id_e_dados_do_mesmo_participante_sao_excludentes(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra, match="OU"):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [item(produto)],
                               vendedor={"nome": "N", "documento": "1"})


def test_nota_do_zero_cria_participantes_e_produtos_na_mesma_transacao(banco):
    id_nota = orm.create_nota_fiscal(
        "2024-01-01", vendedor={"nome": "V", "documento": "1"}, comprador={"nome": "C", "documento": "2"},
        itens=[{"produto": {"nome_produto": "P", "gtin": None, "unidade": "UN"},
                "quantidade": "2", "valor_unitario": "1.50"}])
    assert (contar(banco, "participante"), contar(banco, "produto"), contar(banco, "item_nota")) == (2, 1, 1)
    assert orm.read_nota_fiscal(id_nota)["valor_total"] == 3.0


def test_erro_no_meio_nao_grava_nada(banco, vendedor, produto):
    """Comprador novo + item inválido: tudo-ou-nada."""
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", vendedor, itens=[item(produto, "0", "1")],
                               comprador={"nome": "Novo", "documento": "9"})
    assert contar(banco, "participante") == 1 and contar(banco, "nota_fiscal") == 0


def test_item_com_produto_inexistente_ou_repetido_e_rejeitado(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [item(999)])
    with pytest.raises(ErroRegra, match="uma vez"):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [item(produto), item(produto, "2")])
    assert contar(banco, "nota_fiscal") == 0


def test_item_nao_aceita_total_nem_campos_extras(banco, vendedor, comprador, produto):
    with pytest.raises(ErroRegra, match="valor_total"):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [{**item(produto), "valor_total": 1.0}])
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [{"quantidade": "1", "valor_unitario": "1"}])
    with pytest.raises(ErroRegra):
        orm.create_nota_fiscal("2024-01-01", vendedor, comprador,
                               [{**item(produto), "produto": {"nome_produto": "x", "unidade": "UN"}}])


def test_update_nota_substitui_itens_e_recalcula(banco, nota):
    p2 = orm.create_produto("Novo", None, "UN")
    assert orm.update_nota_fiscal(nota["id_nota"], itens=[item(p2, "3", "2.00")]) is True
    n = orm.read_nota_fiscal_completa(nota["id_nota"])
    assert [i["id_produto"] for i in n["itens"]] == [p2] and n["valor_total"] == 6.0


def test_update_nota_nao_aceita_zero_itens_nem_participante_inexistente(banco, nota):
    with pytest.raises(ErroRegra):
        orm.update_nota_fiscal(nota["id_nota"], itens=[])
    with pytest.raises(ErroRegra):
        orm.update_nota_fiscal(nota["id_nota"], id_vendedor=999)
    assert len(orm.read_itens_nota(nota["id_nota"])) == 1


def test_delete_nota_apaga_itens_mas_preserva_cadastros(banco, nota):
    orm.delete_nota_fiscal(nota["id_nota"])
    assert contar(banco, "item_nota") == 0 and contar(banco, "nota_fiscal") == 0
    assert contar(banco, "participante") == 2 and contar(banco, "produto") == 1


def test_notas_ordem_limit_offset_e_filtros_de_data(banco, vendedor, comprador, produto):
    ids = [orm.create_nota_fiscal(d, vendedor, comprador, [item(produto)])
           for d in ("2024-03-01", "2024-01-01", "2024-02-01", "2024-02-01")]
    assert [n["id_nota"] for n in orm.read_notas_fiscais()] == [ids[1], ids[2], ids[3], ids[0]]
    assert [n["id_nota"] for n in orm.read_notas_fiscais(limit=2, offset=1)] == [ids[2], ids[3]]
    assert [n["id_nota"] for n in orm.read_notas_fiscais(data_inicial="2024-02-01", data_final="2024-02-01")] \
        == [ids[2], ids[3]]
    assert [n["id_nota"] for n in orm.read_notas_fiscais(data_inicial="2024-03-01")] == [ids[0]]


def test_nota_completa_traz_participantes_e_itens(banco, nota):
    n = orm.read_nota_fiscal_completa(nota["id_nota"])
    assert n["nome_vendedor"] == "Loja Beta Ltda" and n["documento_comprador"] == "111.222.333-44"
    assert n["itens"] == [{"id_produto": nota["id_produto"], "nome_produto": "Café 500g",
                           "gtin": "7891000100103", "unidade": "UN", "quantidade": "2",
                           "valor_unitario": "15.00", "valor_total": 30.0}]


# ----- item ----------------------------------------------------------------
def test_item_create_update_delete_recalculam_a_nota(banco, nota):
    p2 = orm.create_produto("Arroz", None, "KG")
    orm.create_item_nota(nota["id_nota"], p2, "2", "5.00")
    assert orm.read_nota_fiscal(nota["id_nota"])["valor_total"] == 40.0
    assert orm.update_item_nota(nota["id_nota"], p2, quantidade="4") is True
    assert orm.read_item_nota(nota["id_nota"], p2)["valor_total"] == 20.0
    assert orm.read_nota_fiscal(nota["id_nota"])["valor_total"] == 50.0
    assert orm.delete_item_nota(nota["id_nota"], p2) is True
    assert orm.read_nota_fiscal(nota["id_nota"])["valor_total"] == 30.0


def test_item_inexistente(banco):
    assert orm.read_item_nota(1, 1) is None
    assert orm.update_item_nota(1, 1, quantidade="2") is False
    assert orm.delete_item_nota(1, 1) is False


def test_ultimo_item_nao_pode_ser_apagado(banco, nota):
    with pytest.raises(ErroRegra, match="último"):
        orm.delete_item_nota(nota["id_nota"], nota["id_produto"])
    assert contar(banco, "item_nota") == 1


def test_item_duplicado_ou_orfao_e_rejeitado(banco, nota):
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(nota["id_nota"], nota["id_produto"], "1", "1")
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(999, nota["id_produto"], "1", "1")
    with pytest.raises(ErroIntegridade):
        orm.create_item_nota(nota["id_nota"], 999, "1", "1")


def test_item_com_quantidade_ou_valor_invalido_e_rejeitado(banco, nota):
    p2 = orm.create_produto("Outro", None, "UN")
    for q, v in [("0", "1"), ("abc", "1"), ("1", "-1"), ("", "1")]:
        with pytest.raises(ErroRegra):
            orm.create_item_nota(nota["id_nota"], p2, q, v)
    assert contar(banco, "item_nota") == 1


def test_itens_filtram_por_nota_e_paginam(banco, vendedor, comprador):
    ps = [orm.create_produto(f"P{i}", None, "UN") for i in range(3)]
    n1 = orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [item(p) for p in ps])
    n2 = orm.create_nota_fiscal("2024-01-02", vendedor, comprador, [item(ps[0])])
    assert len(orm.read_itens_nota(n1)) == 3 and len(orm.read_itens_nota(n2)) == 1
    assert len(orm.read_itens_nota()) == 4
    assert len(orm.read_itens_nota(n1, limit=2, offset=2)) == 1


def test_apos_um_erro_a_camada_continua_utilizavel(banco):
    with pytest.raises(ErroIntegridade):
        orm.create_participante(None, None)
    assert orm.create_participante("ok", "1")


def test_erro_de_integridade_nao_e_sqlite_error(banco):
    with pytest.raises(ErroIntegridade) as e:
        orm.create_item_nota(999, 999, "1", "1")
    assert not isinstance(e.value, sqlite3.Error)


def test_acentos_e_aspas_sao_preservados_e_busca_nao_vira_sql(banco):
    orm.create_participante("José D'Ávila \"Jr\"", "1")
    assert orm.read_participantes(busca="D'Ávila")[0]["nome"] == "José D'Ávila \"Jr\""
    assert orm.read_participantes(busca="' OR 1=1 --") == []
    assert contar(banco, "participante") == 1


# ===========================================================================
# 3. REPOSITÓRIO DOCUMENTAL (odm.py) SEM Elasticsearch
# ===========================================================================
def nota_exemplo(**sobrescritas) -> dict:
    doc = {
        "id_nota": 7,
        "data_emissao": "2024-02-10",
        "valor_total": 30.0,
        "vendedor": {"nome": "Loja Beta Ltda", "documento": "12.345.678/0001-90"},
        "comprador": {"nome": "José Almeida", "documento": "111.222.333-44"},
        "itens": [{"nome_produto": "Café Torrado", "gtin": "7891000100103", "unidade": "UN",
                   "quantidade": 2.0, "valor_unitario": 15.0, "valor_total": 30.0}],
    }
    doc.update(sobrescritas)
    return doc


@pytest.fixture
def es_falso(monkeypatch):
    cliente = MagicMock(name="es_falso")
    monkeypatch.setattr(odm, "_cliente", cliente)
    monkeypatch.setattr(odm, "_indices_verificados", {config.ES_INDEX})
    return cliente


def test_validar_nota_aceita_documento_valido():
    odm.validar_nota(nota_exemplo())


@pytest.mark.parametrize("campo", ["id_nota", "data_emissao", "valor_total", "vendedor", "comprador"])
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
    odm.validar_nota(doc, estrito=False)


@pytest.mark.parametrize("papel", ["vendedor", "comprador"])
def test_validar_nota_participante_deve_ser_objeto(papel):
    with pytest.raises(ValueError, match="objeto"):
        odm.validar_nota(nota_exemplo(**{papel: "Fulano"}))


@pytest.mark.parametrize("itens", ["x", {"a": 1}, 5])
def test_validar_nota_itens_deve_ser_lista(itens):
    with pytest.raises(ValueError, match="itens"):
        odm.validar_nota(nota_exemplo(itens=itens))


def test_corpo_do_indice_e_strict_e_sem_origem_nem_tipo_pessoa():
    mapeamento = odm.corpo_indice()["mappings"]
    assert mapeamento["dynamic"] == "strict"
    props = mapeamento["properties"]
    assert set(props) == {"id_nota", "data_emissao", "valor_total", "vendedor", "comprador", "itens"}
    assert props["id_nota"]["type"] == "keyword"
    assert props["data_emissao"] == {"type": "date", "format": "yyyy-MM-dd"}
    assert props["itens"]["type"] == "nested"


@pytest.mark.parametrize("papel", ["vendedor", "comprador"])
def test_mapping_de_participante(papel):
    props = odm.corpo_indice()["mappings"]["properties"][papel]["properties"]
    assert set(props) == {"id_participante", "nome", "documento"}
    assert props["nome"]["analyzer"] == "texto_sem_acento"
    assert set(props["nome"]["fields"]) == {"keyword", "ngram"}
    assert set(props["documento"]["fields"]) == {"digitos", "ngram"}
    assert props["documento"]["fields"]["digitos"]["normalizer"] == "digitos_norm"


def test_mapping_de_item():
    props = odm.corpo_indice()["mappings"]["properties"]["itens"]["properties"]
    assert set(props) == {"id_produto", "nome_produto", "gtin", "unidade", "quantidade",
                          "valor_unitario", "valor_total"}
    for campo in ("quantidade", "valor_unitario", "valor_total"):
        assert props[campo]["type"] == "double"


def test_analyzers_e_normalizer_do_indice_continuam():
    analise = odm.corpo_indice()["settings"]["analysis"]
    assert set(analise["analyzer"]) == {"texto_sem_acento", "ngram_sem_acento", "ngram_digitos"}
    assert set(analise["normalizer"]) == {"digitos_norm"}


def test_from_es_preserva_o_source_sem_converter():
    hit = {"_id": "7", "_index": config.ES_INDEX, "_source": {"id_nota": 7, "data_emissao": "2024-01-02"}}
    doc = odm.NotaFiscalDoc.from_es(hit)
    assert doc.meta.id == "7" and doc.data_emissao == "2024-01-02"


def test_preparar_aplica_itens_padrao_e_nao_altera_o_original():
    original = {k: v for k, v in nota_exemplo().items() if k != "itens"}
    assert odm._preparar(original)["itens"] == [] and "itens" not in original


def test_filtros_vazios_viram_match_all():
    assert odm._query_filtros(None).to_dict() == {"match_all": {}}
    assert odm._query_filtros({"texto": ""}).to_dict() == {"match_all": {}}


def test_filtro_de_datas_e_de_um_lado_so():
    q = odm._query_filtros({"data_inicial": "2024-01-01"}).to_dict()
    assert q["bool"]["filter"] == [{"range": {"data_emissao": {"format": "yyyy-MM-dd", "gte": "2024-01-01"}}}]


def test_filtro_de_texto_busca_nome_documento_produto_e_id():
    texto = str(odm._query_filtros({"texto": "123"}).to_dict())
    for parte in ("vendedor.nome", "comprador.documento.digitos", "itens.nome_produto", "id_nota"):
        assert parte in texto
    assert "id_nota" not in str(odm._query_filtros({"texto": "abc"}).to_dict())


def test_filtro_nao_tem_mais_origem():
    assert "origem" not in str(odm._query_filtros({"texto": "x", "origem": "relacional"}).to_dict())


def test_create_nota_doc_usa_id_nota_como_chave_e_nao_normaliza(monkeypatch):
    salvos = []
    monkeypatch.setattr(odm.NotaFiscalDoc, "save", lambda self, **kw: salvos.append((self, kw)))
    monkeypatch.setattr(odm, "_es", lambda: MagicMock())
    assert odm.create_nota_doc(nota_exemplo(id_nota=10), refresh=True) == "10"
    doc, kw = salvos[0]
    assert doc.vendedor.documento == "12.345.678/0001-90"            # máscara preservada
    assert "origem" not in doc.to_dict()


def test_create_nota_doc_sem_id_nota_nao_chama_o_elastic(es_falso):
    d = nota_exemplo()
    del d["id_nota"]
    with pytest.raises(ValueError, match="id_nota"):
        odm.create_nota_doc(d)
    es_falso.index.assert_not_called()


def test_create_notas_em_lote_valida_de_forma_nao_estrita(es_falso, monkeypatch):
    capturado = {}

    def bulk(es, acoes, **kw):
        capturado["acoes"] = list(acoes)
        return len(capturado["acoes"]), []

    monkeypatch.setattr(odm.helpers, "bulk", bulk)
    assert odm.create_notas_doc_em_lote([nota_exemplo(id_nota=1), nota_exemplo(id_nota=2)]) == 2
    assert [a["_id"] for a in capturado["acoes"]] == ["1", "2"]
    with pytest.raises(ValueError):
        odm.create_notas_doc_em_lote([{"vendedor": {}}])


# ===========================================================================
# 4. INTEGRADOR (montar_documentos) sobre um SQLite de teste
# ===========================================================================
@pytest.fixture
def banco_populado(banco, vendedor, comprador, produto):
    p2 = orm.create_produto("Arroz 5kg", None, "KG")
    n1 = orm.create_nota_fiscal("2024-02-10", vendedor, comprador, [item(produto, "2", "15.00")])
    n2 = orm.create_nota_fiscal("2024-03-05", comprador, vendedor,
                                [item(produto, "1", "15.00"), item(p2, "11", "5.00")])
    return {"banco": banco, "notas": [n1, n2], "vendedor": vendedor, "comprador": comprador,
            "produto": produto, "p2": p2}


def test_montar_documentos_gera_um_documento_por_nota_sem_origem(banco_populado):
    docs = integrador.montar_documentos(banco_populado["banco"])
    assert [d["id_nota"] for d in docs] == banco_populado["notas"]
    assert all("origem" not in d for d in docs)


def test_montar_documentos_junta_participantes_e_itens(banco_populado):
    d1, d2 = integrador.montar_documentos(banco_populado["banco"])
    assert d1["data_emissao"] == "2024-02-10" and d1["valor_total"] == 30.0 and d2["valor_total"] == 70.0
    assert d1["vendedor"] == {"id_participante": banco_populado["vendedor"],
                              "nome": "Loja Beta Ltda", "documento": "12.345.678/0001-90"}
    assert d1["comprador"]["nome"] == "Ana Souza"
    assert [i["nome_produto"] for i in d2["itens"]] == ["Café 500g", "Arroz 5kg"]
    assert d1["itens"][0]["gtin"] == "7891000100103" and d1["itens"][0]["valor_total"] == 30.0


def test_montar_documentos_nao_normaliza(banco_populado):
    d = integrador.montar_documentos(banco_populado["banco"])[0]
    assert d["vendedor"]["documento"] == "12.345.678/0001-90"
    assert d["itens"][0]["quantidade"] == "2" and d["itens"][0]["valor_unitario"] == "15.00"


def test_montar_documentos_nao_compartilha_participantes_entre_notas(banco_populado):
    d1, d2 = integrador.montar_documentos(banco_populado["banco"])
    d1["vendedor"]["nome"] = "ALTERADO"
    assert d2["comprador"]["nome"] == "Loja Beta Ltda"


def test_montar_documentos_banco_vazio(banco):
    assert integrador.montar_documentos(banco) == []


def test_montar_documentos_gera_documentos_validos_para_o_odm(banco_populado):
    for d in integrador.montar_documentos(banco_populado["banco"]):
        odm.validar_nota(d)


def test_montar_documentos_nao_altera_o_banco(banco_populado):
    tabelas = ("participante", "produto", "nota_fiscal", "item_nota")
    antes = {t: contar(banco_populado["banco"], t) for t in tabelas}
    integrador.montar_documentos(banco_populado["banco"])
    assert antes == {t: contar(banco_populado["banco"], t) for t in tabelas}


# ===========================================================================
# Ordem "mais recentes" e filtros por id (orm)
# ===========================================================================
def test_orm_ordem_recentes_de_participantes_e_produtos(banco):
    ids_p = [orm.create_participante(f"P{i}", str(i)) for i in range(3)]
    ids_g = [orm.create_produto(f"G{i}", None, "UN") for i in range(3)]
    assert [r["id_participante"] for r in orm.read_participantes(ordem="recentes")] == ids_p[::-1]
    assert [r["id_participante"] for r in orm.read_participantes()] == ids_p
    assert [r["id_produto"] for r in orm.read_produtos(ordem="recentes", limit=2)] == ids_g[::-1][:2]
    assert [r["id_produto"] for r in orm.read_produtos(ordem="recentes", limit=2, offset=2)] == [ids_g[0]]


def test_orm_ordem_das_notas_e_filtro_por_id(banco, vendedor, comprador, produto):
    a = orm.create_nota_fiscal("2024-03-01", vendedor, comprador, [item(produto)])
    b = orm.create_nota_fiscal("2024-01-01", vendedor, comprador, [item(produto)])
    c = orm.create_nota_fiscal("2024-02-01", vendedor, comprador, [item(produto)])
    ids = lambda **kw: [n["id_nota"] for n in orm.read_notas_fiscais(**kw)]
    assert ids() == [b, c, a]
    assert ids(ordem="data_recente") == [a, c, b]
    assert ids(ordem="id_recente") == [c, b, a]
    assert ids(id_nota=c) == [c]
    assert ids(id_nota=c, data_inicial="2024-03-01") == []
    with pytest.raises(ValueError):
        orm.read_notas_fiscais(ordem="qualquer")
    with pytest.raises(ValueError):
        orm.read_produtos(ordem="data_recente")


def test_orm_filtros_de_id_em_participantes_produtos_e_itens(banco, vendedor, comprador, produto):
    assert [r["id_participante"] for r in orm.read_participantes(id_participante=comprador)] == [comprador]
    assert orm.read_participantes(id_participante=99999) == []
    assert [r["id_produto"] for r in orm.read_produtos(id_produto=produto)] == [produto]
    n = orm.create_nota_fiscal("2024-02-10", vendedor, comprador, [item(produto)])
    assert len(orm.read_itens_nota(id_produto=produto)) == 1
    assert orm.read_itens_nota(n, id_produto=99999) == []


@pytest.mark.parametrize("gtin", [None, "", "   "])
def test_gtin_em_branco_vira_null(banco, gtin):
    """RN07 / T4.2: GTIN vazio ou só com espaços é gravado como NULL ao criar o produto."""
    id_p = orm.create_produto("Sem código", gtin, "UN")
    assert orm.read_produto(id_p)["gtin"] is None


def test_update_produto_gtin_em_branco_limpa(banco):
    """T4.2: gtin vazio ou só com espaços limpa o GTIN (NULL); None não altera."""
    id_p = orm.create_produto("Café", "789", "UN")
    assert orm.update_produto(id_p, unidade="KG") is True
    assert orm.read_produto(id_p)["gtin"] == "789"
    assert orm.update_produto(id_p, gtin="  ") is True
    assert orm.read_produto(id_p)["gtin"] is None
    assert orm.update_produto(999999, gtin="") is False
