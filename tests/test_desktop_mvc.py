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


def test_crud_de_produto_com_campos_opcionais(desktop):
    chave = desktop.salvar("produto", {"unidade": "UN"})
    assert desktop.obter("produto", chave) == {
        "id_produto": chave[0], "nome_produto": None, "gtin": None, "unidade": "UN",
    }

    desktop.salvar("produto", {"nome_produto": "Café", "gtin": "0012345678905"}, chave)
    assert desktop.listar("produto", filtros={"busca": "0012345"}).registros[0]["nome_produto"] == "Café"
    desktop.salvar("produto", {"gtin": ""}, chave)
    assert desktop.obter("produto", chave)["gtin"] == ""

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


# [E2 T3.3 T3.5 RN08 RN09 RN27 RN28] Sem `valor_total` na nota: `salvar("nota_fiscal", ...)` do REF-A recebe os itens (`salvar_nota`). Este fixture precisa criar também um PRODUTO e passar itens.
# Testes novos obrigatórios (SEM REF-A): ordem "recentes" em participante/produto (e que a 2ª página continua na ordem); ordem de nota nas 3 opções; filtro por ID de cada aba;
# ID inválido ("abc", "0", "-1") recusado com mensagem e lista intacta; abrir a aba sem tocar na ordem = mesma ordem de hoje (CA21). Para a janela Tk use o fixture `janela` já existente.
@pytest.fixture
def dados_nota(desktop):
    vendedor, = desktop.salvar("participante", {"nome": "Vendedor", "documento": "100"})
    comprador, = desktop.salvar("participante", {"nome": "Comprador", "documento": "200"})
    return {"data_emissao": "2024-02-29", "valor_total": "49,90",
            "id_vendedor": str(vendedor), "id_comprador": str(comprador)}


def test_crud_de_nota_e_filtro_de_um_dia(desktop, dados_nota):
    chave = desktop.salvar("nota_fiscal", dados_nota)
    desktop.salvar("nota_fiscal", {**dados_nota, "data_emissao": "2024-03-01"})
    pagina = desktop.listar("nota_fiscal", filtros={"data_inicial": "2024-02-29", "data_final": "2024-02-29"})
    assert [registro["id_nota"] for registro in pagina.registros] == [chave[0]]
    assert pagina.registros[0]["valor_total"] == 49.9

    desktop.salvar("nota_fiscal", {"valor_total": "73.50"}, chave)
    assert desktop.obter("nota_fiscal", chave)["valor_total"] == 73.5
    desktop.excluir("nota_fiscal", chave)
    assert desktop.obter("nota_fiscal", chave) is None


def test_crud_de_item_usa_chave_composta_e_protege_vinculos(desktop, dados_nota):
    nota = desktop.salvar("nota_fiscal", dados_nota)
    outra_nota = desktop.salvar("nota_fiscal", dados_nota)
    produto = desktop.salvar("produto", {"nome_produto": "Café", "unidade": "UN"})
    dados = {"id_nota": str(nota[0]), "id_produto": str(produto[0]),
             "quantidade": "2,50", "valor_unitario": "19.96", "valor_total": "49,90"}
    item = desktop.salvar("item_nota", dados)
    outro_item = desktop.salvar("item_nota", {**dados, "id_nota": str(outra_nota[0])})
    assert item == (nota[0], produto[0])
    assert desktop.listar("item_nota", filtros={"id_nota": str(nota[0])}).registros == [
        {"id_nota": nota[0], "id_produto": produto[0], "quantidade": "2.50",
         "valor_unitario": "19.96", "valor_total": 49.9}
    ]

    with pytest.raises(ErroDesktop, match="uma vez por nota"):
        desktop.salvar("item_nota", dados)
    with pytest.raises(ErroDesktop, match="vinculado"):
        desktop.excluir("produto", produto)
    with pytest.raises(ErroDesktop, match="vinculado"):
        desktop.excluir("participante", (int(dados_nota["id_vendedor"]),))

    desktop.salvar("item_nota", {"quantidade": "3", "valor_total": "59.88"}, item)
    assert desktop.obter("item_nota", item)["quantidade"] == "3"
    assert desktop.obter("item_nota", outro_item)["quantidade"] == "2.50"
    desktop.excluir("item_nota", item)
    assert desktop.obter("item_nota", item) is None

    desktop.excluir("nota_fiscal", outra_nota)
    assert desktop.obter("item_nota", outro_item) is None


@pytest.mark.parametrize(("campo", "valor", "mensagem"), [
    ("data_emissao", "2023-02-29", "AAAA-MM-DD"),
    ("valor_total", "NaN", "número"),
    ("valor_total", "1.234,50", "separador de milhar"),
    ("id_vendedor", "0", "ID inteiro positivo"),
    ("id_vendedor", "99999", "participantes cadastrados"),
    ("id_comprador", "   ", "Preencha"),
])
def test_entrada_invalida_nao_cria_nota(desktop, dados_nota, campo, valor, mensagem):
    with pytest.raises(ErroDesktop, match=mensagem):
        desktop.salvar("nota_fiscal", {**dados_nota, campo: valor})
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


def test_janela_cria_edita_filtra_e_confirma_exclusao(janela, monkeypatch):
    from tkinter import messagebox, ttk

    caderno, = _controles(janela, ttk.Notebook)
    aba = caderno.nametowidget(caderno.select())
    tabela, = _controles(aba, ttk.Treeview)

    _botao(aba, "Novo").invoke()
    janela.update()
    editor, = _controles(aba, ttk.Labelframe)
    nome, documento = _controles(editor, ttk.Entry)
    _botao(editor, "Salvar").invoke()
    assert editor.winfo_exists()
    assert any("Preencha" in rotulo.cget("text") for rotulo in _controles(editor, ttk.Label))
    nome.insert(0, "Ana Antunes")
    documento.insert(0, "001.234.567-89")
    _botao(editor, "Salvar").invoke()
    linha, = tabela.get_children()
    assert tabela.item(linha, "values")[1:] == ("Ana Antunes", "001.234.567-89")

    _botao(aba, "Editar").invoke()
    janela.update()
    editor, = _controles(aba, ttk.Labelframe)
    nome, _ = _controles(editor, ttk.Entry)
    nome.delete(0, "end")
    nome.insert(0, "Ana da Silva")
    _botao(editor, "Salvar").invoke()

    filtro, = _controles(aba, ttk.Entry)
    filtro.insert(0, "Antunes")
    _botao(aba, "Filtrar").invoke()
    assert not tabela.get_children()
    filtro.delete(0, "end")
    filtro.insert(0, "Silva")
    _botao(aba, "Filtrar").invoke()
    linha, = tabela.get_children()
    assert tabela.item(linha, "values")[1] == "Ana da Silva"

    tabela.selection_set(linha)
    janela.update()
    monkeypatch.setattr(messagebox, "askyesno", lambda *args, **kwargs: False)
    _botao(aba, "Excluir").invoke()
    assert tabela.get_children() == (linha,)
    monkeypatch.setattr(messagebox, "askyesno", lambda *args, **kwargs: True)
    _botao(aba, "Excluir").invoke()
    assert not tabela.get_children()


def test_janela_abre_itens_da_nota_selecionada(janela, desktop, dados_nota):
    from tkinter import ttk

    nota, = desktop.salvar("nota_fiscal", dados_nota)
    outra_nota, = desktop.salvar("nota_fiscal", dados_nota)
    produto, = desktop.salvar("produto", {"unidade": "UN"})
    for id_nota in (nota, outra_nota):
        desktop.salvar("item_nota", {
            "id_nota": str(id_nota), "id_produto": str(produto), "quantidade": "1",
            "valor_unitario": "49,90", "valor_total": "49,90",
        })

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
