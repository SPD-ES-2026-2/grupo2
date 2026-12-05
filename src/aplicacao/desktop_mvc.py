"""Ponto de entrada do CRUD desktop do banco relacional."""

import tkinter as tk

from src import config
from src.aplicacao.desktop.controllers.controlador_principal import ControladorPrincipal
from src.aplicacao.desktop.views.janela_principal import JanelaPrincipal


def montar_aplicacao(raiz: tk.Tk) -> JanelaPrincipal:
    return JanelaPrincipal(raiz, ControladorPrincipal())


def main() -> None:
    try:
        config.exigir_banco_relacional()
    except FileNotFoundError as erro:
        raise SystemExit(str(erro)) from None
    raiz = tk.Tk()
    montar_aplicacao(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
