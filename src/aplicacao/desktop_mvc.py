"""
Integrante 3: Interface Desktop (Tkinter ou PyQt) seguindo o padrão MVC para o CRUD no banco
relacional, consumindo EXCLUSIVAMENTE src/persistencia/orm.py (sem ORM, sem SQL aqui).
Execute na raiz:  python -m src.aplicacao.desktop_mvc

Arquivos do integrante 3: este e a pasta src/aplicacao/desktop/ (models/, views/, controllers/).
Funções disponíveis em orm.py: create_/update_/delete_ de participante, produto, nota_fiscal,
item_nota; read_participantes, read_produtos, read_notas_fiscais, read_nota_fiscal_completa,
read_itens_nota etc. Trate orm.ErroIntegridade com mensagem amigável.
Telas sugeridas: Participantes, Produtos, Notas fiscais (com itens: N:N via item_nota).
Não edite orm.py (é do 4 depois): peça ao grupo.
"""


def main() -> None:
    # TODO (integrante 3): criar a janela raiz, instanciar controllers e iniciar o mainloop.
    raise NotImplementedError("Integrante 3: implemente a interface desktop.")


if __name__ == "__main__":
    main()
