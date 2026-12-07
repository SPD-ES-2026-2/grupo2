"""Ponto de entrada do CRUD desktop do banco relacional."""

import tkinter as tk

from src import config
from src.aplicacao.desktop.controllers.controlador_principal import ControladorPrincipal
from src.aplicacao.desktop.views.janela_principal import JanelaPrincipal


def montar_aplicacao(raiz: tk.Tk) -> JanelaPrincipal:
    return JanelaPrincipal(raiz, ControladorPrincipal())


# [E2 T1.1 CA15] Antes de `config.exigir_banco_relacional()`, chame `garantir_banco()` (a criar em database/scripts/inicializar_banco.py): o desktop também cria a cópia local na
# primeira execução, senão só o servidor a cria e o desktop acusa "banco não encontrado". O REF-A tira a chamada a `exigir_banco_relacional` daqui porque o ORM já cria o banco; neste
# repositório NÃO tire: o ORM continua estrito.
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
