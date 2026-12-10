"""Fluxos do desktop usando o contrato relacional e um SQLite temporário."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src.aplicacao.desktop.controllers.controlador_principal import ControladorPrincipal
from src.aplicacao.desktop.models.modelo_base import ErroDesktop
from src.persistencia import orm


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    banco = tmp_path / "desktop.sqlite"
    esquema = Path(__file__).with_name("schema_teste.sql").read_text(encoding="utf-8")
    with closing(sqlite3.connect(banco)) as conexao:
        conexao.executescript(esquema)
    monkeypatch.setattr(orm, "DB_PATH", banco)
    return ControladorPrincipal()


def test_cria_consulta_edita_e_exclui_participante(desktop):
    chave = desktop.salvar("participante", {"nome": "Lúcia da Silva", "documento": "001.234.567-89"})
    pagina = desktop.listar("participante", filtros={"busca": "Silva"})
    assert pagina.registros == [
        {"id_participante": chave[0], "nome": "Lúcia da Silva", "documento": "001.234.567-89"}
    ]

    desktop.salvar("participante", {"nome": "Lúcia Silva"}, chave)
    assert desktop.obter("participante", chave)["nome"] == "Lúcia Silva"
    assert desktop.obter("participante", chave)["documento"] == "001.234.567-89"

    desktop.excluir("participante", chave)
    assert desktop.obter("participante", chave) is None


def test_crud_de_produto_gtin_opcional_mas_nome_obrigatorio(desktop):
    with pytest.raises(ErroDesktop, match="Nome do produto"):
        desktop.salvar("produto", {"unidade": "UN"})
    chave = desktop.salvar("produto", {"nome_produto": "Café", "unidade": "UN"})
    assert desktop.obter("produto", chave) == {
        "id_produto": chave[0], "nome_produto": "Café", "gtin": None, "unidade": "UN",
    }

    desktop.salvar("produto", {"gtin": "0012345678905"}, chave)
    assert desktop.listar("produto", filtros={"busca": "0012345"}).registros[0]["nome_produto"] == "Café"
    desktop.salvar("produto", {"gtin": ""}, chave)
    assert desktop.obter("produto", chave)["gtin"] is None  # RN07: GTIN em branco limpa (NULL)

    desktop.excluir("produto", chave)
    assert desktop.obter("produto", chave) is None


def test_paginacao_conserva_ordem_e_respeita_filtro(desktop):
    controlador = ControladorPrincipal(tamanho_pagina=2)
    for nome in ("Pessoa A", "Pessoa B", "Pessoa C", "Empresa D"):
        desktop.salvar("participante", {"nome": nome, "documento": "100"})

    primeira = controlador.listar("participante", filtros={"busca": "Pessoa"})
    segunda = controlador.listar("participante", pagina=1, filtros={"busca": "Pessoa"})
    assert [registro["nome"] for registro in primeira.registros] == ["Pessoa A", "Pessoa B"]
    assert primeira.tem_proxima
    assert [registro["nome"] for registro in segunda.registros] == ["Pessoa C"]
    assert not segunda.tem_proxima


@pytest.fixture
def dados_nota(desktop):
    vendedor, = desktop.salvar("participante", {"nome": "Vendedor", "documento": "100"})
    comprador, = desktop.salvar("participante", {"nome": "Comprador", "documento": "200"})
    produto, = desktop.salvar("produto", {"nome_produto": "Café", "unidade": "UN"})
    return {"data_emissao": "2024-02-29", "id_vendedor": str(vendedor), "id_comprador": str(comprador),
            "_produto": produto}


def _nota(dados, **mudancas):
    """(dados da nota, linhas de item) como a tela os envia: tudo em texto, sem totais."""
    produto = dados["_produto"]
    campos = {k: v for k, v in dados.items() if not k.startswith("_")}
    return {**campos, **mudancas}, [{"id_produto": str(produto), "quantidade": "2,50", "valor_unitario": "19,96"}]


def test_crud_de_nota_calcula_total_e_filtra_um_dia(desktop, dados_nota):
    chave = desktop.salvar_nota(*_nota(dados_nota))
    desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-03-01"))
    pagina = desktop.listar("nota_fiscal", filtros={"data_inicial": "2024-02-29", "data_final": "2024-02-29"})
    assert [registro["id_nota"] for registro in pagina.registros] == [chave[0]]
    assert pagina.registros[0]["valor_total"] == 49.9          # 2,5 × 19,96, calculado

    dados, itens = _nota(dados_nota)
    itens[0]["quantidade"] = "3"
    desktop.salvar_nota(dados, itens, chave)
    assert desktop.obter("nota_fiscal", chave)["valor_total"] == 59.88
    desktop.excluir("nota_fiscal", chave)
    assert desktop.obter("nota_fiscal", chave) is None
    assert desktop.itens_da_nota(chave[0]) == []


def test_nota_exige_pelo_menos_um_item_e_nao_aceita_linha_incompleta(desktop, dados_nota):
    dados, _ = _nota(dados_nota)
    with pytest.raises(ErroDesktop, match="pelo menos um item"):
        desktop.salvar_nota(dados, [])
    with pytest.raises(ErroDesktop, match="Item 1"):
        desktop.salvar_nota(dados, [{"id_produto": "1", "quantidade": "", "valor_unitario": "1"}])
    assert desktop.listar("nota_fiscal").registros == []


def test_nota_com_produto_repetido_e_rejeitada(desktop, dados_nota):
    dados, itens = _nota(dados_nota)
    with pytest.raises(ErroDesktop, match="uma vez"):
        desktop.salvar_nota(dados, itens + itens)
    assert desktop.listar("nota_fiscal").registros == []


def test_vendedor_pode_ser_o_mesmo_que_o_comprador(desktop, dados_nota):
    chave = desktop.salvar_nota(*_nota(dados_nota, id_comprador=dados_nota["id_vendedor"]))
    assert desktop.obter("nota_fiscal", chave)["id_comprador"] == int(dados_nota["id_vendedor"])


def test_item_protege_vinculos_e_ultimo_item(desktop, dados_nota):
    nota = desktop.salvar_nota(*_nota(dados_nota))
    produto = (dados_nota["_produto"],)
    with pytest.raises(ErroDesktop, match="vinculado"):
        desktop.excluir("produto", produto)
    with pytest.raises(ErroDesktop, match="vinculado"):
        desktop.excluir("participante", (int(dados_nota["id_vendedor"]),))

    outro, = desktop.salvar("produto", {"nome_produto": "Arroz", "unidade": "KG"})
    item2 = desktop.salvar("item_nota", {"id_nota": str(nota[0]), "id_produto": str(outro),
                                         "quantidade": "1", "valor_unitario": "5"})
    assert desktop.obter("nota_fiscal", nota)["valor_total"] == 54.9
    desktop.excluir("item_nota", item2)
    assert desktop.obter("nota_fiscal", nota)["valor_total"] == 49.9
    with pytest.raises(ErroDesktop, match="último item"):
        desktop.excluir("item_nota", (nota[0], produto[0]))


@pytest.mark.parametrize(("campo", "valor", "mensagem"), [
    ("data_emissao", "2023-02-29", "AAAA-MM-DD"),
    ("id_vendedor", "0", "ID inteiro positivo"),
    ("id_vendedor", "99999", "não existe"),
    ("id_comprador", "   ", "Preencha"),
])
def test_entrada_invalida_nao_cria_nota(desktop, dados_nota, campo, valor, mensagem):
    with pytest.raises(ErroDesktop, match=mensagem):
        desktop.salvar_nota(*_nota(dados_nota, **{campo: valor}))
    assert desktop.listar("nota_fiscal").registros == []


def test_intervalo_invertido_de_datas_e_rejeitado(desktop):
    with pytest.raises(ErroDesktop, match="data final"):
        desktop.listar("nota_fiscal", filtros={"data_inicial": "2024-04-01", "data_final": "2024-03-01"})


def test_edicao_de_registro_removido_informa_que_ele_sumiu(desktop):
    chave = desktop.salvar("participante", {"nome": "Ana", "documento": "100"})
    desktop.excluir("participante", chave)
    with pytest.raises(ErroDesktop, match="não está mais disponível"):
        desktop.salvar("participante", {"nome": "Ana Maria"}, chave)


@pytest.fixture
def janela(desktop):
    tk = pytest.importorskip("tkinter")

    try:
        raiz = tk.Tk()
    except tk.TclError as erro:
        pytest.skip(f"Tkinter sem ambiente gráfico: {erro}")
    try:
        raiz.withdraw()
        from src.aplicacao.desktop_mvc import montar_aplicacao

        montar_aplicacao(raiz)
        raiz.update()
        yield raiz
    finally:
        raiz.destroy()


def _controles(pai, tipo):
    for filho in pai.winfo_children():
        if isinstance(filho, tipo):
            yield filho
        yield from _controles(filho, tipo)


def _botao(pai, texto):
    from tkinter import ttk

    return next(botao for botao in _controles(pai, ttk.Button) if botao.cget("text") == texto)


def test_janela_tkinter_abre_os_quatro_cadastros(janela):
    from tkinter import ttk

    caderno, = _controles(janela, ttk.Notebook)
    assert [caderno.tab(aba, "text") for aba in caderno.tabs()] == [
        "Participantes", "Produtos", "Notas fiscais", "Itens de nota",
    ]


def test_janela_abre_itens_da_nota_selecionada(janela, desktop, dados_nota):
    from tkinter import ttk

    nota, = desktop.salvar_nota(*_nota(dados_nota))
    outra_nota, = desktop.salvar_nota(*_nota(dados_nota))
    produto = dados_nota["_produto"]

    caderno, = _controles(janela, ttk.Notebook)
    caderno.select(2)
    janela.update()
    aba_notas = caderno.nametowidget(caderno.select())
    tabela, = _controles(aba_notas, ttk.Treeview)
    tabela.selection_set(tabela.get_children()[0])
    janela.update()
    _botao(aba_notas, "Ver itens da nota").invoke()
    janela.update()

    assert caderno.tab(caderno.select(), "text") == "Itens de nota"
    aba_itens = caderno.nametowidget(caderno.select())
    tabela, = _controles(aba_itens, ttk.Treeview)
    linha, = tabela.get_children()
    assert tabela.item(linha, "values")[:2] == (str(nota), str(produto))
    _botao(aba_itens, "Novo").invoke()
    janela.update()
    editor, = _controles(aba_itens, ttk.Labelframe)
    assert next(_controles(editor, ttk.Entry)).get() == str(nota)


# ---------------------------------------------------------------------------
# Ordenação por "mais recentes" e filtros por ID
# ---------------------------------------------------------------------------
def test_produtos_e_participantes_ordenam_por_id_mais_recente(desktop):
    for nome in ("A", "B", "C"):
        desktop.salvar("participante", {"nome": nome, "documento": "1"})
        desktop.salvar("produto", {"nome_produto": nome, "unidade": "UN"})
    for entidade, id_ in (("participante", "id_participante"), ("produto", "id_produto")):
        padrao = [r[id_] for r in desktop.listar(entidade).registros]
        recentes = [r[id_] for r in desktop.listar(entidade, ordem="recentes").registros]
        assert padrao == sorted(padrao) and recentes == padrao[::-1]
        assert desktop.ordem_padrao(entidade) == "padrao"


def test_ordem_vale_antes_da_paginacao(desktop):
    controlador = ControladorPrincipal(tamanho_pagina=2)
    for nome in ("A", "B", "C", "D", "E"):
        desktop.salvar("produto", {"nome_produto": nome, "unidade": "UN"})
    primeira = controlador.listar("produto", ordem="recentes")
    segunda = controlador.listar("produto", pagina=1, ordem="recentes")
    assert [r["nome_produto"] for r in primeira.registros] == ["E", "D"]
    assert [r["nome_produto"] for r in segunda.registros] == ["C", "B"]


def test_notas_tem_tres_ordens_e_padrao_continua_o_atual(desktop, dados_nota):
    a = desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-03-01"))[0]
    b = desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-01-01"))[0]
    c = desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-02-01"))[0]
    ids = lambda ordem: [r["id_nota"] for r in desktop.listar("nota_fiscal", ordem=ordem).registros]
    assert ids(None) == ids("padrao") == [b, c, a]            # data crescente, como antes
    assert ids("data_recente") == [a, c, b]
    assert ids("id_recente") == [c, b, a]


def test_ordem_invalida_e_recusada_e_abas_sem_ordem_ignoram(desktop):
    with pytest.raises(ErroDesktop, match="Ordem"):
        desktop.listar("produto", ordem="inexistente")
    assert desktop.ordem_padrao("item_nota") is None
    assert desktop.listar("item_nota", ordem="recentes").registros == []   # sem botão: ordem ignorada


def test_filtro_de_id_em_participantes_e_produtos(desktop):
    p1, = desktop.salvar("participante", {"nome": "Ana", "documento": "1"})
    p2, = desktop.salvar("participante", {"nome": "Bia", "documento": "2"})
    g1, = desktop.salvar("produto", {"nome_produto": "X", "unidade": "UN"})
    desktop.salvar("produto", {"nome_produto": "Y", "unidade": "UN"})
    assert [r["nome"] for r in desktop.listar("participante", filtros={"id_participante": str(p2)}).registros] == ["Bia"]
    assert [r["id_produto"] for r in desktop.listar("produto", filtros={"id_produto": str(g1)}).registros] == [g1]
    # combina (E) com o outro filtro
    assert desktop.listar("participante", filtros={"id_participante": str(p1), "busca": "Bia"}).registros == []
    assert desktop.listar("produto", filtros={"id_produto": "9999"}).registros == []


def test_filtro_de_id_em_notas_combina_com_datas_e_em_itens_por_produto(desktop, dados_nota):
    n1 = desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-02-01"))[0]
    n2 = desktop.salvar_nota(*_nota(dados_nota, data_emissao="2024-03-01"))[0]
    assert [r["id_nota"] for r in desktop.listar("nota_fiscal", filtros={"id_nota": str(n2)}).registros] == [n2]
    assert desktop.listar("nota_fiscal", filtros={"id_nota": str(n2), "data_final": "2024-02-28"}).registros == []
    produto = dados_nota["_produto"]
    itens = desktop.listar("item_nota", filtros={"id_produto": str(produto)}).registros
    assert {r["id_nota"] for r in itens} == {n1, n2}
    assert len(desktop.listar("item_nota", filtros={"id_nota": str(n1), "id_produto": str(produto)}).registros) == 1
    assert desktop.listar("item_nota", filtros={"id_produto": "9999"}).registros == []


@pytest.mark.parametrize("texto", ["abc", "0", "-3", "1.5"])
def test_filtro_de_id_invalido_e_recusado(desktop, texto):
    with pytest.raises(ErroDesktop, match="ID"):
        desktop.listar("produto", filtros={"id_produto": texto})
