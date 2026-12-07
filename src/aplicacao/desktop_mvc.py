"""Ponto de entrada do CRUD desktop do banco relacional."""

import tkinter as tk

from database.scripts.inicializar_banco import garantir_banco
from src import config
from src.aplicacao.desktop.controllers.controlador_principal import ControladorPrincipal
from src.aplicacao.desktop.views.janela_principal import JanelaPrincipal


def montar_aplicacao(raiz: tk.Tk) -> JanelaPrincipal:
    return JanelaPrincipal(raiz, ControladorPrincipal())


# Na primeira execução o desktop também cria a cópia local do banco (`garantir_banco`), senão só o servidor a criaria e o
# desktop acusaria "banco não encontrado". O ORM continua estrito: `exigir_banco_relacional` segue valendo, e com
# `DB_RELACIONAL_PATH` apontando para um arquivo inexistente nada é criado e o desktop informa o erro.
def main() -> None:
    try:
        garantir_banco()
        config.exigir_banco_relacional()
    except FileNotFoundError as erro:
        raise SystemExit(str(erro)) from None
    raiz = tk.Tk()
    montar_aplicacao(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    main()
