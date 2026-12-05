"""
Camada de persistência relacional (CRUD) sobre SQLAlchemy.

CONTRATO
  create_*   -> id gerado (participante/produto/nota_fiscal) ou None (item_nota)
  read_*     -> dict | None (busca por id);  read_<plural> -> list[dict]
  update_*   -> True se alterou, False se o registro não existe
                (parâmetros None = "não alterar aquele campo")
  delete_*   -> True se apagou, False se não existia
  Violação de integridade (FK, NOT NULL, PK duplicada) -> ErroIntegridade.
  Falha de acesso ao SQLite -> sqlite3.Error.

Datas entram como 'AAAA-MM-DD' (str ou date) e saem como str.
quantidade e valor_unitario são VARCHAR no banco: sempre str.
"""
import sqlite3
from contextlib import contextmanager
from datetime import date

from sqlalchemy import create_engine, event, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import joinedload, selectinload, sessionmaker
from sqlalchemy.pool import NullPool

from src import config
from src.persistencia import models
from src.persistencia.models import DB_PATH, ItemNota, NotaFiscal, Participante, Produto


class ErroIntegridade(Exception):
    """FK violada, NOT NULL ausente, chave duplicada etc."""


def _ativar_chaves_estrangeiras(conexao, _registro):
    cursor = conexao.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


event.listen(models.engine, "connect", _ativar_chaves_estrangeiras)

_fabricas: dict[str, sessionmaker] = {}


def _fabrica_sessoes() -> sessionmaker:
    try:
        caminho = str(config.exigir_banco_relacional(DB_PATH))
    except FileNotFoundError as erro:
        raise sqlite3.OperationalError(str(erro)) from erro
    if caminho == str(models.DB_PATH):
        return models.SessionLocal
    if caminho not in _fabricas:
        motor = create_engine(f"sqlite:///{caminho}", poolclass=NullPool, future=True)
        event.listen(motor, "connect", _ativar_chaves_estrangeiras)
        _fabricas[caminho] = sessionmaker(bind=motor, autoflush=False)
    return _fabricas[caminho]


@contextmanager
def _sessao():
    """Commit no sucesso, rollback no erro, fecha sempre."""
    sessao = _fabrica_sessoes()()
    try:
        yield sessao
        sessao.commit()
    except IntegrityError as erro:
        sessao.rollback()
        raise ErroIntegridade(str(erro.orig)) from erro
    except DBAPIError as erro:
        sessao.rollback()
        raise erro.orig from erro
    except Exception:
        sessao.rollback()
        raise
    finally:
        sessao.close()


def _data(valor: str | date | None) -> date | None:
    if valor is None or isinstance(valor, date):
        return valor
    return date.fromisoformat(valor)


def _texto(valor) -> str | None:
    return None if valor is None else str(valor)


def _atualizar(sessao, modelo, chave, campos: dict) -> bool:
    registro = sessao.get(modelo, chave)
    if registro is None:
        return False
    for nome, valor in campos.items():
        if valor is not None:
            setattr(registro, nome, valor)
    return True


def _excluir(sessao, modelo, chave) -> bool:
    registro = sessao.get(modelo, chave)
    if registro is None:
        return False
    sessao.delete(registro)
    return True


def _participante(p: Participante | None) -> dict | None:
    if p is None:
        return None
    return {"id_participante": p.id_participante, "nome": p.nome, "documento": p.documento}


def _produto(p: Produto | None) -> dict | None:
    if p is None:
        return None
    return {"id_produto": p.id_produto, "nome_produto": p.nome_produto, "gtin": p.gtin,
            "unidade": p.unidade}


def _nota(n: NotaFiscal | None) -> dict | None:
    if n is None:
        return None
    return {"id_nota": n.id_nota, "data_emissao": n.data_emissao.isoformat(),
            "valor_total": n.valor_total, "id_vendedor": n.id_vendedor,
            "id_comprador": n.id_comprador}


def _item(i: ItemNota | None) -> dict | None:
    if i is None:
        return None
    return {"id_nota": i.id_nota, "id_produto": i.id_produto, "quantidade": i.quantidade,
            "valor_unitario": i.valor_unitario, "valor_total": i.valor_total}


def create_participante(nome: str, documento: str) -> int:
    with _sessao() as sessao:
        participante = Participante(nome=nome, documento=documento)
        sessao.add(participante)
        sessao.flush()
        return participante.id_participante


def read_participante(id_participante: int) -> dict | None:
    with _sessao() as sessao:
        return _participante(sessao.get(Participante, id_participante))


def read_participantes(limit: int = 100, offset: int = 0, busca: str | None = None) -> list[dict]:
    """`busca` filtra por trecho do nome ou do documento (LIKE)."""
    consulta = select(Participante).order_by(Participante.id_participante).limit(limit).offset(offset)
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Participante.nome.like(trecho),
                                      Participante.documento.like(trecho)))
    with _sessao() as sessao:
        return [_participante(p) for p in sessao.scalars(consulta)]


def update_participante(id_participante: int, nome: str | None = None, documento: str | None = None) -> bool:
    with _sessao() as sessao:
        return _atualizar(sessao, Participante, id_participante,
                          {"nome": nome, "documento": documento})


def delete_participante(id_participante: int) -> bool:
    """ErroIntegridade se ainda for vendedor/comprador de alguma nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Participante, id_participante)


def create_produto(nome_produto: str | None, gtin: str | None, unidade: str) -> int:
    with _sessao() as sessao:
        produto = Produto(nome_produto=nome_produto, gtin=gtin, unidade=unidade)
        sessao.add(produto)
        sessao.flush()
        return produto.id_produto


def read_produto(id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _produto(sessao.get(Produto, id_produto))


def read_produtos(limit: int = 100, offset: int = 0, busca: str | None = None) -> list[dict]:
    """`busca` filtra por trecho do nome_produto ou do gtin (LIKE)."""
    consulta = select(Produto).order_by(Produto.id_produto).limit(limit).offset(offset)
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Produto.nome_produto.like(trecho), Produto.gtin.like(trecho)))
    with _sessao() as sessao:
        return [_produto(p) for p in sessao.scalars(consulta)]


def update_produto(id_produto: int, nome_produto: str | None = None, gtin: str | None = None,
                   unidade: str | None = None) -> bool:
    """None = não alterar (não dá para limpar gtin/nome por aqui)."""
    with _sessao() as sessao:
        return _atualizar(sessao, Produto, id_produto,
                          {"nome_produto": nome_produto, "gtin": gtin, "unidade": unidade})


def delete_produto(id_produto: int) -> bool:
    """ErroIntegridade se o produto estiver em algum item de nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Produto, id_produto)


_CAMPOS_ITEM = ("id_produto", "quantidade", "valor_unitario", "valor_total")


def create_nota_fiscal(data_emissao: str, valor_total: float, id_vendedor: int, id_comprador: int,
                       itens: list[dict] | None = None) -> int:
    """Cria a nota e seus itens na MESMA transação (tudo ou nada). data_emissao = 'AAAA-MM-DD'.
    Cada item: {id_produto, quantidade, valor_unitario, valor_total}."""
    itens = itens or []
    for item in itens:
        faltando = [c for c in _CAMPOS_ITEM if c not in item]
        if faltando:
            raise ValueError(f"Item sem os campos: {', '.join(faltando)}")
    with _sessao() as sessao:
        nota = NotaFiscal(data_emissao=_data(data_emissao), valor_total=valor_total,
                          id_vendedor=id_vendedor, id_comprador=id_comprador)
        sessao.add(nota)
        sessao.flush()
        id_nota = nota.id_nota
        sessao.add_all(
            ItemNota(id_nota=id_nota, id_produto=item["id_produto"],
                     quantidade=str(item["quantidade"]), valor_unitario=str(item["valor_unitario"]),
                     valor_total=item["valor_total"])
            for item in itens)
        sessao.flush()
        return id_nota


def read_nota_fiscal(id_nota: int) -> dict | None:
    with _sessao() as sessao:
        return _nota(sessao.get(NotaFiscal, id_nota))


def read_nota_fiscal_completa(id_nota: int) -> dict | None:
    """Nota + vendedor + comprador + itens (com dados do produto), para telas de detalhe."""
    with _sessao() as sessao:
        nota = sessao.get(NotaFiscal, id_nota, options=[
            joinedload(NotaFiscal.vendedor),
            joinedload(NotaFiscal.comprador),
            selectinload(NotaFiscal.itens).joinedload(ItemNota.produto),
        ])
        if nota is None:
            return None
        return {
            "id_nota": nota.id_nota,
            "data_emissao": nota.data_emissao.isoformat(),
            "valor_total": nota.valor_total,
            "id_vendedor": nota.vendedor.id_participante,
            "nome_vendedor": nota.vendedor.nome,
            "documento_vendedor": nota.vendedor.documento,
            "id_comprador": nota.comprador.id_participante,
            "nome_comprador": nota.comprador.nome,
            "documento_comprador": nota.comprador.documento,
            "itens": [
                {"id_produto": i.id_produto, "nome_produto": i.produto.nome_produto,
                 "gtin": i.produto.gtin, "unidade": i.produto.unidade,
                 "quantidade": i.quantidade, "valor_unitario": i.valor_unitario,
                 "valor_total": i.valor_total}
                for i in sorted(nota.itens, key=lambda item: item.id_produto)
            ],
        }


def read_notas_fiscais(limit: int = 100, offset: int = 0, data_inicial: str | None = None,
                       data_final: str | None = None) -> list[dict]:
    """Datas 'AAAA-MM-DD' inclusivas; None = sem limite naquele lado. Não traz os itens."""
    consulta = (select(NotaFiscal).order_by(NotaFiscal.data_emissao, NotaFiscal.id_nota)
                .limit(limit).offset(offset))
    if data_inicial is not None:
        consulta = consulta.where(NotaFiscal.data_emissao >= _data(data_inicial))
    if data_final is not None:
        consulta = consulta.where(NotaFiscal.data_emissao <= _data(data_final))
    with _sessao() as sessao:
        return [_nota(n) for n in sessao.scalars(consulta)]


def update_nota_fiscal(id_nota: int, data_emissao: str | None = None, valor_total: float | None = None,
                       id_vendedor: int | None = None, id_comprador: int | None = None) -> bool:
    with _sessao() as sessao:
        return _atualizar(sessao, NotaFiscal, id_nota, {
            "data_emissao": _data(data_emissao), "valor_total": valor_total,
            "id_vendedor": id_vendedor, "id_comprador": id_comprador})


def delete_nota_fiscal(id_nota: int) -> bool:
    """Apaga os itens e depois a nota, na mesma transação."""
    with _sessao() as sessao:
        return _excluir(sessao, NotaFiscal, id_nota)


def create_item_nota(id_nota: int, id_produto: int, quantidade: str, valor_unitario: str,
                     valor_total: float) -> None:
    with _sessao() as sessao:
        sessao.add(ItemNota(id_nota=id_nota, id_produto=id_produto, quantidade=str(quantidade),
                            valor_unitario=str(valor_unitario), valor_total=valor_total))


def read_item_nota(id_nota: int, id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _item(sessao.get(ItemNota, (id_nota, id_produto)))


def read_itens_nota(id_nota: int | None = None, limit: int = 500, offset: int = 0) -> list[dict]:
    """id_nota=None devolve itens de todas as notas."""
    consulta = select(ItemNota).order_by(ItemNota.id_nota, ItemNota.id_produto).limit(limit).offset(offset)
    if id_nota is not None:
        consulta = consulta.where(ItemNota.id_nota == id_nota)
    with _sessao() as sessao:
        return [_item(i) for i in sessao.scalars(consulta)]


def update_item_nota(id_nota: int, id_produto: int, quantidade: str | None = None,
                     valor_unitario: str | None = None, valor_total: float | None = None) -> bool:
    with _sessao() as sessao:
        return _atualizar(sessao, ItemNota, (id_nota, id_produto), {
            "quantidade": _texto(quantidade), "valor_unitario": _texto(valor_unitario),
            "valor_total": valor_total})


def delete_item_nota(id_nota: int, id_produto: int) -> bool:
    with _sessao() as sessao:
        return _excluir(sessao, ItemNota, (id_nota, id_produto))
