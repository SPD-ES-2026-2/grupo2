"""Modelo do desktop sobre o contrato de persistência relacional."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from src.persistencia import orm


class ErroDesktop(ValueError):
    """Erro que a interface pode apresentar ao usuário."""


@dataclass(frozen=True)
class Repositorio:
    chave: tuple[str, ...]
    listar: Callable
    obter: Callable
    criar: Callable
    atualizar: Callable
    excluir: Callable


REPOSITORIOS = {
    "participante": Repositorio(
        ("id_participante",), orm.read_participantes, orm.read_participante,
        orm.create_participante, orm.update_participante, orm.delete_participante,
    ),
    "produto": Repositorio(
        ("id_produto",), orm.read_produtos, orm.read_produto,
        orm.create_produto, orm.update_produto, orm.delete_produto,
    ),
    "nota_fiscal": Repositorio(
        ("id_nota",), orm.read_notas_fiscais, orm.read_nota_fiscal,
        orm.create_nota_fiscal, orm.update_nota_fiscal, orm.delete_nota_fiscal,
    ),
    "item_nota": Repositorio(
        ("id_nota", "id_produto"), orm.read_itens_nota, orm.read_item_nota,
        orm.create_item_nota, orm.update_item_nota, orm.delete_item_nota,
    ),
}


def executar(operacao, *args, erro_integridade="Os dados violam uma restrição do banco.", **kwargs):
    try:
        return operacao(*args, **kwargs)
    except orm.ErroRegra as erro:
        raise ErroDesktop(str(erro)) from erro
    except orm.ErroIntegridade as erro:
        raise ErroDesktop(erro_integridade) from erro
    except sqlite3.Error as erro:
        raise ErroDesktop("Não foi possível acessar o SQLite. Confira se o banco está disponível.") from erro
