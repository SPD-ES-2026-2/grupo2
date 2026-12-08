"""Janela Tkinter dos cadastros do banco relacional."""

import tkinter as tk
from tkinter import font, messagebox, ttk

from src.aplicacao.desktop.controllers.controlador_principal import (
    CADASTROS,
    CAMPOS_ITEM_DA_NOTA,
    ControladorPrincipal,
    ErroDesktop,
)


class EditorCadastro(ttk.Labelframe):
    def __init__(self, mestre, campos, *, iniciais, editando, chaves, salvar, cancelar):
        super().__init__(mestre, text="Editar registro" if editando else "Novo registro", padding=12)
        self.columnconfigure(0, weight=1)
        self._salvar = salvar
        self._cancelar = cancelar
        self._editando = editando
        self._originais = {}
        self._entradas = {}
        primeiro_editavel = None

        for linha, campo in enumerate(campos):
            rotulo = f"{campo.rotulo} (opcional)" if campo.opcional else campo.rotulo
            ttk.Label(self, text=rotulo).grid(row=2 * linha, column=0, sticky="w")
            entrada = ttk.Entry(self, width=30)
            valor = iniciais.get(campo.nome)
            texto = "" if valor is None else str(valor)
            entrada.insert(0, texto)
            entrada.grid(row=2 * linha + 1, column=0, sticky="ew", pady=(3, 8))
            if editando and campo.nome in chaves:
                entrada.state(["readonly"])
            elif primeiro_editavel is None:
                primeiro_editavel = entrada
            entrada.bind("<Return>", self._enviar)
            entrada.bind("<Escape>", self._desfazer)
            self._originais[campo.nome] = texto
            self._entradas[campo.nome] = entrada

        self._erro = tk.StringVar(master=self)
        ttk.Label(self, textvariable=self._erro, style="Erro.TLabel", wraplength=240).grid(
            row=2 * len(campos), column=0, sticky="ew", pady=(0, 8),
        )
        acoes = ttk.Frame(self)
        acoes.grid(row=2 * len(campos) + 1, column=0, sticky="w")
        ttk.Button(acoes, text="Salvar", command=self._enviar).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Cancelar", command=self._desfazer).pack(side="left")
        if primeiro_editavel is not None:
            self.after_idle(primeiro_editavel.focus_set)

    def _enviar(self, _evento=None):
        dados = {nome: entrada.get() for nome, entrada in self._entradas.items()}
        if self._editando:
            dados = {nome: texto for nome, texto in dados.items() if texto != self._originais[nome]}
        try:
            self._salvar(dados)
        except ErroDesktop as erro:
            self._erro.set(str(erro))

    def _desfazer(self, _evento=None):
        self._cancelar()


class EditorNota(ttk.Labelframe):
    """Nota e itens na mesma tela. Participantes e produtos precisam existir (use as outras abas)."""

    def __init__(self, mestre, *, iniciais, itens, editando, salvar, cancelar):
        super().__init__(mestre, text="Editar nota" if editando else "Nova nota", padding=12)
        self._salvar, self._cancelar = salvar, cancelar
        self._entradas = {}
        cadastro = CADASTROS["nota_fiscal"]
        for linha, campo in enumerate(cadastro.campos):
            ttk.Label(self, text=campo.rotulo).grid(row=2 * linha, column=0, columnspan=3, sticky="w")
            entrada = ttk.Entry(self, width=30)
            entrada.insert(0, "" if iniciais.get(campo.nome) is None else str(iniciais[campo.nome]))
            entrada.grid(row=2 * linha + 1, column=0, columnspan=3, sticky="ew", pady=(3, 8))
            self._entradas[campo.nome] = entrada
        base = 2 * len(cadastro.campos)
        nomes = tuple(campo.nome for campo in CAMPOS_ITEM_DA_NOTA)
        ttk.Label(self, text="Itens da nota").grid(row=base, column=0, columnspan=3, sticky="w")
        self._tabela = ttk.Treeview(self, columns=nomes, show="headings", height=4, selectmode="browse")
        for campo in CAMPOS_ITEM_DA_NOTA:
            self._tabela.heading(campo.nome, text=campo.rotulo)
            self._tabela.column(campo.nome, width=95, anchor="e")
        self._tabela.grid(row=base + 1, column=0, columnspan=3, sticky="ew", pady=(3, 6))
        barra = ttk.Scrollbar(self, orient="vertical", command=self._tabela.yview)
        barra.grid(row=base + 1, column=3, sticky="ns", pady=(3, 6))
        self._tabela.configure(yscrollcommand=barra.set)
        self._tabela.bind("<<TreeviewSelect>>", self._preencher_item)
        for item in itens:
            self._tabela.insert("", "end", values=tuple(item[nome] for nome in nomes))
        self._campos_item = {}
        for coluna, campo in enumerate(CAMPOS_ITEM_DA_NOTA):
            ttk.Label(self, text=campo.rotulo).grid(row=base + 2, column=coluna, sticky="w")
            entrada = ttk.Entry(self, width=10)
            entrada.grid(row=base + 3, column=coluna, sticky="ew", padx=(0, 4))
            self._campos_item[campo.nome] = entrada
        botoes = ttk.Frame(self)
        botoes.grid(row=base + 4, column=0, columnspan=4, sticky="w", pady=(6, 8))
        ttk.Button(botoes, text="Adicionar item", command=self._gravar_item).pack(side="left", padx=(0, 8))
        ttk.Button(botoes, text="Atualizar item", command=lambda: self._gravar_item(atualizar=True)).pack(
            side="left", padx=(0, 8))
        ttk.Button(botoes, text="Remover item", command=self._remover).pack(side="left")
        self._erro = tk.StringVar(master=self)
        ttk.Label(self, textvariable=self._erro, style="Erro.TLabel", wraplength=280).grid(
            row=base + 5, column=0, columnspan=3, sticky="ew")
        acoes = ttk.Frame(self)
        acoes.grid(row=base + 6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(acoes, text="Salvar", command=self._enviar).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Cancelar", command=self._cancelar).pack(side="left")

    def _valores_item(self, linha):
        return tuple(map(str, self._tabela.item(linha, "values")))

    def _preencher_item(self, _evento):
        if selecao := self._tabela.selection():
            for entrada, valor in zip(self._campos_item.values(), self._valores_item(selecao[0])):
                entrada.delete(0, "end")
                entrada.insert(0, valor)
            self._erro.set("")

    def _limpar_item(self):
        self._tabela.selection_remove(*self._tabela.selection())
        for entrada in self._campos_item.values():
            entrada.delete(0, "end")
        self._erro.set("")

    def _gravar_item(self, *, atualizar=False):
        selecao = self._tabela.selection()
        if atualizar and not selecao:
            self._erro.set("Selecione o item que deseja atualizar.")
            return
        valores = tuple(entrada.get().strip() for entrada in self._campos_item.values())
        if not all(valores):
            self._erro.set("Preencha o ID do produto, a quantidade e o valor unitário do item.")
            return
        if atualizar:
            self._tabela.item(selecao[0], values=valores)
        else:
            linha = self._tabela.insert("", "end", values=valores)
            self._tabela.see(linha)
        self._limpar_item()

    def _remover(self):
        selecao = self._tabela.selection()
        if not selecao:
            return
        if len(self._tabela.get_children()) == 1:
            self._erro.set("A nota precisa de pelo menos um item. Adicione outro antes de remover este.")
            return
        self._tabela.delete(selecao[0])
        self._limpar_item()

    def _enviar(self):
        valores = tuple(entrada.get().strip() for entrada in self._campos_item.values())
        selecao = self._tabela.selection()
        if any(valores) and (not selecao or valores != self._valores_item(selecao[0])):
            self._erro.set("Adicione ou atualize o item digitado antes de salvar a nota.")
            return
        dados = {nome: entrada.get() for nome, entrada in self._entradas.items()}
        itens = [dict(zip(self._campos_item, self._valores_item(linha)))
                 for linha in self._tabela.get_children()]
        try:
            self._salvar(dados, itens)
        except ErroDesktop as erro:
            self._erro.set(str(erro))


class AbaCadastro(ttk.Frame):
    def __init__(self, mestre, entidade, controlador, *, ver_itens=None):
        super().__init__(mestre, padding=12)
        self._entidade = entidade
        self._controlador = controlador
        self._cadastro = CADASTROS[entidade]
        self._chaves = controlador.campos_chave(entidade)
        self._pagina = 0
        self._filtros_aplicados = {}
        self._ordens = self._cadastro.ordens
        self._ordem = controlador.ordem_padrao(entidade)
        self._texto_ordem = tk.StringVar(master=self)
        self._registros = {}
        self._editor = None
        self._mensagem = tk.StringVar(master=self)
        self._indicador_pagina = tk.StringVar(master=self)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        filtros = ttk.Frame(self)
        filtros.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._filtros = {}
        for coluna, campo in enumerate(self._cadastro.filtros):
            ttk.Label(filtros, text=campo.rotulo).grid(row=0, column=coluna, sticky="w")
            entrada = ttk.Entry(filtros, width=10 if campo.nome.startswith("id_") else 24)
            entrada.grid(row=1, column=coluna, sticky="ew", padx=(0, 8), pady=(3, 0))
            entrada.bind("<Return>", self._filtrar)
            self._filtros[campo.nome] = entrada
        ttk.Button(filtros, text="Filtrar", command=self._filtrar).grid(row=1, column=len(self._filtros))

        acoes = ttk.Frame(self)
        acoes.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._novo = ttk.Button(acoes, text="Novo", command=self._abrir_editor)
        self._editar = ttk.Button(acoes, text="Editar", command=self._editar_registro)
        self._excluir = ttk.Button(acoes, text="Excluir", command=self._excluir_registro)
        for botao in (self._novo, self._editar, self._excluir):
            botao.pack(side="left", padx=(0, 8))
        self._botao_ordem = None
        if self._ordens:
            # um clique passa para a próxima ordem (a última volta à padrão)
            self._botao_ordem = ttk.Button(acoes, textvariable=self._texto_ordem, command=self._alternar_ordem)
            self._botao_ordem.pack(side="right")
            self._texto_ordem.set(self._rotulo_ordem())
        self._ver_itens = None
        if ver_itens is not None:
            self._ver_itens = ttk.Button(acoes, text="Ver itens da nota", command=lambda: self._abrir_itens(ver_itens))
            self._ver_itens.pack(side="left")

        tabela = ttk.Frame(self)
        tabela.grid(row=2, column=0, sticky="nsew")
        tabela.columnconfigure(0, weight=1)
        tabela.rowconfigure(0, weight=1)
        campos = {campo.nome: campo.rotulo for campo in (*self._cadastro.campos, *self._cadastro.leitura)}
        colunas = {**dict.fromkeys(self._chaves, "ID"), **campos}
        self._tabela = ttk.Treeview(tabela, columns=tuple(colunas), show="headings", selectmode="browse")
        for nome, rotulo in colunas.items():
            numerico = nome.startswith("id_") or nome in {"valor_total", "valor_unitario", "quantidade"}
            largura, minima = (220, 150) if nome in {"nome", "nome_produto"} else (126, 95)
            if nome == "data_emissao":
                largura, minima = 145, 132
            alinhamento = "e" if numerico else "w"
            self._tabela.heading(nome, text=rotulo, anchor=alinhamento)
            self._tabela.column(nome, width=largura, minwidth=minima, anchor=alinhamento)
        self._tabela.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(tabela, orient="vertical", command=self._tabela.yview)
        horizontal = ttk.Scrollbar(tabela, orient="horizontal", command=self._tabela.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self._tabela.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self._tabela.bind("<<TreeviewSelect>>", self._atualizar_acoes)
        self._tabela.bind("<Return>", self._editar_registro)

        paginacao = ttk.Frame(self)
        paginacao.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self._anterior = ttk.Button(paginacao, text="Anterior", command=lambda: self.atualizar(self._pagina - 1))
        self._proxima = ttk.Button(paginacao, text="Próxima", command=lambda: self.atualizar(self._pagina + 1))
        self._anterior.pack(side="left", padx=(0, 8))
        self._proxima.pack(side="left", padx=(0, 12))
        ttk.Label(paginacao, textvariable=self._indicador_pagina).pack(side="left")
        ttk.Label(self, textvariable=self._mensagem, wraplength=500).grid(
            row=4, column=0, sticky="w", pady=(8, 0),
        )
        for botao in (self._anterior, self._proxima):
            botao.state(["disabled"])
        self._atualizar_acoes()

    def _selecionado(self):
        selecao = self._tabela.selection()
        return self._registros.get(selecao[0]) if selecao else None

    def _chave(self, registro):
        return tuple(registro[nome] for nome in self._chaves)

    def _atualizar_acoes(self, _evento=None):
        selecionado = self._selecionado() is not None
        editando = self._editor is not None
        self._novo.state(["disabled" if editando else "!disabled"])
        for botao in (self._editar, self._excluir):
            botao.state(["!disabled" if selecionado and not editando else "disabled"])
        if self._ver_itens is not None:
            self._ver_itens.state(["!disabled" if selecionado else "disabled"])

    def _rotulo_ordem(self):
        rotulo = dict(self._ordens)[self._ordem]
        return f"Ordem: {rotulo}"

    def _alternar_ordem(self):
        chaves = [chave for chave, _ in self._ordens]
        proxima = chaves[(chaves.index(self._ordem) + 1) % len(chaves)]
        self._carregar(0, self._filtros_aplicados, ordem=proxima)

    def _filtrar(self, _evento=None):
        filtros = {nome: entrada.get() for nome, entrada in self._filtros.items()}
        self._carregar(0, filtros)

    def atualizar(self, pagina=None):
        registro = self._selecionado()
        chave = self._chave(registro) if registro is not None else None
        self._carregar(self._pagina if pagina is None else pagina, self._filtros_aplicados, chave=chave)

    def _carregar(self, pagina, filtros, *, mensagem="", chave=None, ordem=None):
        ordem = ordem or self._ordem
        try:
            resultado = self._controlador.listar(self._entidade, pagina, filtros, ordem)
            while pagina > 0 and not resultado.registros:
                pagina -= 1
                resultado = self._controlador.listar(self._entidade, pagina, filtros, ordem)
        except ErroDesktop as erro:
            self._mensagem.set(f"{mensagem} {erro}".strip())
            return

        self._filtros_aplicados = filtros
        self._pagina = pagina
        self._ordem = ordem
        if self._botao_ordem is not None:
            self._texto_ordem.set(self._rotulo_ordem())
        self._tabela.delete(*self._tabela.get_children())
        self._registros.clear()
        for registro in resultado.registros:
            valores = ["" if registro[nome] is None else registro[nome] for nome in self._tabela["columns"]]
            linha = self._tabela.insert("", "end", values=valores)
            self._registros[linha] = registro
            if self._chave(registro) == chave:
                self._tabela.selection_set(linha)
                self._tabela.focus(linha)
                self._tabela.see(linha)
        self._anterior.state(["!disabled" if pagina > 0 else "disabled"])
        self._proxima.state(["!disabled" if resultado.tem_proxima else "disabled"])
        quantidade = len(resultado.registros)
        self._indicador_pagina.set(f"Página {pagina + 1}   ·   {quantidade} nesta página")
        self._mensagem.set(mensagem or ("Nenhum registro encontrado." if not quantidade else ""))
        self._atualizar_acoes()

    def _abrir_editor(self, registro=None):
        editando = registro is not None
        chave = self._chave(registro) if editando else None
        iniciais = registro or {}
        if not editando and self._entidade == "item_nota":
            iniciais = {"id_nota": self._filtros_aplicados.get("id_nota", "")}

        def concluir(chave_salva):
            self._fechar_editor()
            identificador = " / ".join(map(str, chave_salva))
            self._carregar(self._pagina, self._filtros_aplicados, mensagem=f"Registro {identificador} salvo.",
                           chave=chave_salva)

        def salvar(dados):
            concluir(self._controlador.salvar(self._entidade, dados, chave))

        def salvar_nota(dados, itens):
            concluir(self._controlador.salvar_nota(dados, itens, chave))

        if self._entidade == "nota_fiscal":
            self._editor = EditorNota(self, iniciais=iniciais, itens=iniciais.get("itens", []), editando=editando,
                                      salvar=salvar_nota, cancelar=self._fechar_editor)
        else:
            self._editor = EditorCadastro(
                self, self._cadastro.campos, iniciais=iniciais, editando=editando, chaves=self._chaves,
                salvar=salvar, cancelar=self._fechar_editor,
            )
        self._editor.grid(row=0, column=1, rowspan=5, sticky="new", padx=(12, 0))
        self._atualizar_acoes()

    def _fechar_editor(self):
        self._editor.destroy()
        self._editor = None
        self._tabela.focus_set()
        self._atualizar_acoes()

    def _editar_registro(self, _evento=None):
        selecionado = self._selecionado()
        if selecionado is None or self._editor is not None:
            return
        try:
            chave = self._chave(selecionado)
            if self._entidade == "nota_fiscal":
                registro = self._controlador.obter_nota_com_itens(chave[0])
            else:
                registro = self._controlador.obter(self._entidade, chave)
        except ErroDesktop as erro:
            self._mensagem.set(str(erro))
            return
        if registro is None:
            self._carregar(self._pagina, self._filtros_aplicados, mensagem="O registro já foi removido.")
            return
        self._abrir_editor(registro)

    def _excluir_registro(self):
        registro = self._selecionado()
        if registro is None:
            return
        chave = self._chave(registro)
        identificador = " / ".join(map(str, chave))
        mensagem = f"Excluir o registro {identificador}?"
        if self._entidade == "nota_fiscal":
            mensagem += "\nOs itens vinculados também serão excluídos."
        if self._entidade == "item_nota":
            mensagem += "\nO último item de uma nota não pode ser excluído."
        if not messagebox.askyesno("Confirmar exclusão", mensagem, parent=self, default=messagebox.NO):
            return
        try:
            self._controlador.excluir(self._entidade, chave)
        except ErroDesktop as erro:
            self._mensagem.set(str(erro))
            return
        self._carregar(self._pagina, self._filtros_aplicados, mensagem=f"Registro {identificador} excluído.")

    def _abrir_itens(self, ver_itens):
        registro = self._selecionado()
        if registro is not None:
            ver_itens(registro["id_nota"])

    def filtrar_itens(self, id_nota):
        self._filtros["id_produto"].delete(0, "end")
        entrada = self._filtros["id_nota"]
        entrada.delete(0, "end")
        entrada.insert(0, str(id_nota))
        self._filtrar()


class JanelaPrincipal:
    def __init__(self, raiz: tk.Tk, controlador: ControladorPrincipal):
        raiz.title("Auditoria de notas fiscais")
        raiz.geometry("1000x660")
        raiz.minsize(825, 540)
        raiz.columnconfigure(0, weight=1)
        raiz.rowconfigure(1, weight=1)

        estilo = ttk.Style(raiz)
        fonte = font.nametofont("TkDefaultFont", root=raiz)
        estilo.configure("Titulo.TLabel", font=(fonte.actual("family"), 16, "bold"))
        estilo.configure("Erro.TLabel", foreground="#8b211a")
        estilo.configure("Treeview", rowheight=fonte.metrics("linespace") + 9)
        estilo.configure("TNotebook.Tab", padding=(12, 6))
        ttk.Label(raiz, text="Auditoria de notas fiscais", style="Titulo.TLabel").grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 10),
        )

        self._abas = ttk.Notebook(raiz)
        self._abas.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 16))
        self._cadastros = {}
        for entidade, cadastro in CADASTROS.items():
            ver_itens = self._ver_itens if entidade == "nota_fiscal" else None
            aba = AbaCadastro(self._abas, entidade, controlador, ver_itens=ver_itens)
            self._abas.add(aba, text=cadastro.titulo)
            self._cadastros[entidade] = aba
        self._abas.enable_traversal()
        self._abas.bind("<<NotebookTabChanged>>", self._atualizar_aba)

    def _atualizar_aba(self, _evento):
        selecionada = self._abas.select()
        if selecionada:
            self._abas.nametowidget(selecionada).atualizar()

    def _ver_itens(self, id_nota):
        aba = self._cadastros["item_nota"]
        aba.filtrar_itens(id_nota)
        self._abas.select(aba)
