"""
Camada de persistência relacional (CRUD) sobre SQLAlchemy. É a única origem de escrita do sistema.

CONTRATO
  create_*   -> id gerado (participante/produto/nota_fiscal) ou None (item_nota)
  read_*     -> dict | None (busca por id);  read_<plural> -> list[dict]
  update_*   -> True se alterou, False se o registro não existe
                (parâmetros None = "não alterar aquele campo")
  delete_*   -> True se apagou, False se não existia
  Violação de integridade (FK, NOT NULL, PK duplicada) -> ErroIntegridade.
  Violação de regra de negócio -> ErroRegra (subclasse de ErroIntegridade), com `campo`.
  Falha de acesso ao SQLite -> sqlite3.Error.

REGRAS
  * Nota exige vendedor, comprador e ao menos 1 item; tudo é gravado ou nada é.
  * Vendedor/comprador/produto: OU o id de um registro existente OU os dados de um novo.
  * Os campos valor_total são sempre calculados aqui; ninguém os informa.
      item = quantidade x valor_unitario (2 casas, meio para cima);  nota = soma dos itens.

Datas entram como 'AAAA-MM-DD' (str ou date) e saem como str.
quantidade e valor_unitario são VARCHAR no banco: sempre str.
"""
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import create_engine, event, func, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import joinedload, selectinload, sessionmaker
from sqlalchemy.pool import NullPool

from src import config
from src.persistencia import models
from src.persistencia.models import DB_PATH, ItemNota, NotaFiscal, Participante, Produto


class ErroIntegridade(Exception):
    """FK violada, NOT NULL ausente, chave duplicada etc."""


class ErroRegra(ErroIntegridade):
    """Regra de negócio violada. `campo` localiza o erro, ex.: ("itens", 0, "quantidade")."""

    def __init__(self, mensagem: str, campo: tuple = ()):
        super().__init__(mensagem)
        self.campo = tuple(campo)


def _ativar_chaves_estrangeiras(conexao, _registro):
    cursor = conexao.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


event.listen(models.engine, "connect", _ativar_chaves_estrangeiras)

_fabricas: dict[str, sessionmaker] = {}


def _fabrica_sessoes() -> sessionmaker:
    try:
        caminho = str(config.exigir_banco_relacional(DB_PATH))
    except FileNotFoundError as erro:      # nunca deixa o SQLite criar um banco vazio no lugar da cópia
        raise sqlite3.OperationalError(str(erro)) from erro
    if caminho == str(models.DB_PATH):
        return models.SessionLocal
    if caminho not in _fabricas:
        motor = create_engine(f"sqlite:///{caminho}", poolclass=NullPool, future=True,
                              connect_args={"timeout": config.SQLITE_TIMEOUT_S})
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


ORDENS_CADASTRO = ("padrao", "recentes")
ORDENS_NOTA = ("padrao", "data_recente", "id_recente")


def _validar_ordem(ordem: str, validas: tuple[str, ...]) -> str:
    if ordem not in validas:
        raise ValueError(f"ordem inválida: {ordem!r} (use {', '.join(validas)})")
    return ordem


_CENTAVO = Decimal("0.01")


def _exigir_texto(valor, rotulo: str, campo: tuple) -> None:
    if valor is None or not str(valor).strip():
        raise ErroRegra(f"{rotulo} é obrigatório.", campo)


def _decimal(valor, rotulo: str, campo: tuple, *, permite_zero: bool) -> Decimal:
    _exigir_texto(valor, rotulo, campo)
    try:
        numero = Decimal(str(valor).strip())
    except InvalidOperation:
        numero = None
    if numero is None or not numero.is_finite() or numero.adjusted() > 15:
        raise ErroRegra(f"{rotulo} deve ser um número válido (use ponto decimal).", campo)
    if numero < 0 or (numero == 0 and not permite_zero):
        raise ErroRegra(f"{rotulo} deve ser {'maior ou igual a' if permite_zero else 'maior que'} zero.", campo)
    return numero


def calcular_total_item(quantidade, valor_unitario, campo: tuple = ()) -> float:
    produto = (_decimal(quantidade, "Quantidade", (*campo, "quantidade"), permite_zero=False)
               * _decimal(valor_unitario, "Valor unitário", (*campo, "valor_unitario"), permite_zero=True))
    return float(produto.quantize(_CENTAVO, rounding=ROUND_HALF_UP))


def _recalcular_total(sessao, id_nota: int) -> None:
    sessao.flush()
    totais = sessao.scalars(select(ItemNota.valor_total).where(ItemNota.id_nota == id_nota))
    soma = sum((Decimal(str(v)) for v in totais), Decimal(0))
    sessao.get(NotaFiscal, id_nota).valor_total = float(soma.quantize(_CENTAVO, rounding=ROUND_HALF_UP))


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


def _novo_participante(sessao, nome, documento, campo: tuple = ()) -> int:
    _exigir_texto(nome, "Nome", (*campo, "nome"))
    _exigir_texto(documento, "Documento", (*campo, "documento"))
    participante = Participante(nome=nome, documento=documento)
    sessao.add(participante)
    sessao.flush()
    return participante.id_participante


def create_participante(nome: str, documento: str) -> int:
    with _sessao() as sessao:
        return _novo_participante(sessao, nome, documento)


def read_participante(id_participante: int) -> dict | None:
    with _sessao() as sessao:
        return _participante(sessao.get(Participante, id_participante))


def read_participantes(limit: int = 100, offset: int = 0, busca: str | None = None,
                       id_participante: int | None = None, ordem: str = "padrao") -> list[dict]:
    """`busca` filtra por trecho do nome ou do documento (LIKE); `id_participante` filtra pelo id exato.
    `ordem`: "padrao" (id crescente) ou "recentes" (id decrescente), aplicada antes de limit/offset."""
    _validar_ordem(ordem, ORDENS_CADASTRO)
    coluna = Participante.id_participante
    consulta = (select(Participante).order_by(coluna.desc() if ordem == "recentes" else coluna)
                .limit(limit).offset(offset))
    if id_participante is not None:
        consulta = consulta.where(coluna == id_participante)
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Participante.nome.like(trecho),
                                      Participante.documento.like(trecho)))
    with _sessao() as sessao:
        return [_participante(p) for p in sessao.scalars(consulta)]


def update_participante(id_participante: int, nome: str | None = None, documento: str | None = None) -> bool:
    if nome is not None:
        _exigir_texto(nome, "Nome", ("nome",))
    if documento is not None:
        _exigir_texto(documento, "Documento", ("documento",))
    with _sessao() as sessao:
        return _atualizar(sessao, Participante, id_participante,
                          {"nome": nome, "documento": documento})


def delete_participante(id_participante: int) -> bool:
    """ErroIntegridade se ainda for vendedor/comprador de alguma nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Participante, id_participante)


def _gtin_ou_none(gtin):
    """RN07: GTIN é opcional. Vazio ou só com espaços significa "não informado" e vira NULL."""
    if gtin is None or not str(gtin).strip():
        return None
    return gtin


def _novo_produto(sessao, nome_produto, gtin, unidade, campo: tuple = ()) -> int:
    _exigir_texto(nome_produto, "Nome do produto", (*campo, "nome_produto"))
    _exigir_texto(unidade, "Unidade", (*campo, "unidade"))
    produto = Produto(nome_produto=nome_produto, gtin=_gtin_ou_none(gtin), unidade=unidade)
    sessao.add(produto)
    sessao.flush()
    return produto.id_produto


def create_produto(nome_produto: str, gtin: str | None, unidade: str) -> int:
    with _sessao() as sessao:
        return _novo_produto(sessao, nome_produto, gtin, unidade)


def read_produto(id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _produto(sessao.get(Produto, id_produto))


def _digitos(valor) -> str:
    return re.sub(r"\D", "", valor or "")


def parecidos_participante(documento: str, limite: int = 5) -> list[dict]:
    """Participantes com o mesmo documento, comparando só os dígitos (não altera nada)."""
    alvo = _digitos(documento)
    if not alvo:
        return []
    with _sessao() as sessao:
        consulta = select(Participante).order_by(Participante.id_participante)
        return [_participante(p) for p in sessao.scalars(consulta) if _digitos(p.documento) == alvo][:limite]


def parecidos_produto(gtin: str, limite: int = 5) -> list[dict]:
    alvo = _digitos(gtin)
    if not alvo:
        return []
    with _sessao() as sessao:
        consulta = select(Produto).order_by(Produto.id_produto)
        return [_produto(p) for p in sessao.scalars(consulta) if _digitos(p.gtin) == alvo][:limite]


def read_produtos(limit: int = 100, offset: int = 0, busca: str | None = None,
                  id_produto: int | None = None, ordem: str = "padrao") -> list[dict]:
    """`busca` filtra por trecho do nome_produto ou do gtin (LIKE); `id_produto` filtra pelo id exato.
    `ordem`: "padrao" (id crescente) ou "recentes" (id decrescente), aplicada antes de limit/offset."""
    _validar_ordem(ordem, ORDENS_CADASTRO)
    coluna = Produto.id_produto
    consulta = (select(Produto).order_by(coluna.desc() if ordem == "recentes" else coluna)
                .limit(limit).offset(offset))
    if id_produto is not None:
        consulta = consulta.where(coluna == id_produto)
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Produto.nome_produto.like(trecho), Produto.gtin.like(trecho)))
    with _sessao() as sessao:
        return [_produto(p) for p in sessao.scalars(consulta)]


def update_produto(id_produto: int, nome_produto: str | None = None, gtin: str | None = None,
                   unidade: str | None = None) -> bool:
    """None = não alterar. gtin vazio ou só com espaços limpa o GTIN (grava NULL)."""
    if nome_produto is not None:
        _exigir_texto(nome_produto, "Nome do produto", ("nome_produto",))
    if unidade is not None:
        _exigir_texto(unidade, "Unidade", ("unidade",))
    with _sessao() as sessao:
        achou = _atualizar(sessao, Produto, id_produto,
                           {"nome_produto": nome_produto, "unidade": unidade})
        if achou and gtin is not None:
            sessao.get(Produto, id_produto).gtin = _gtin_ou_none(gtin)
        return achou


def delete_produto(id_produto: int) -> bool:
    """ErroIntegridade se o produto estiver em algum item de nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Produto, id_produto)


_CAMPOS_PARTICIPANTE = ("nome", "documento")
_CAMPOS_PRODUTO = ("nome_produto", "gtin", "unidade")


def _resolver_participante(sessao, papel: str, id_participante, dados: dict | None) -> int:
    campo_id = (papel, "id_participante")
    if id_participante is not None and dados is not None:
        raise ErroRegra(f"Informe o id do {papel} OU os dados de um novo, nunca os dois.", campo_id)
    if id_participante is not None:
        if sessao.get(Participante, id_participante) is None:
            raise ErroRegra(f"Participante {id_participante} não existe ({papel}).", campo_id)
        return id_participante
    if dados is None:
        raise ErroRegra(f"Informe o {papel}.", campo_id)
    if set(dados) - set(_CAMPOS_PARTICIPANTE):
        raise ErroRegra(f"Campos não permitidos no {papel}.", (papel,))
    return _novo_participante(sessao, dados.get("nome"), dados.get("documento"), (papel,))


def _resolver_itens(sessao, itens: list[dict] | None) -> dict[int, tuple[str, str, float]]:
    """{id_produto: (quantidade, valor_unitario, valor_total)}; cria os produtos novos."""
    if not itens:
        raise ErroRegra("A nota precisa de pelo menos um item.", ("itens",))
    resolvidos: dict[int, tuple[str, str, float]] = {}
    for posicao, item in enumerate(itens):
        campo = ("itens", posicao)
        extras = set(item) - {"id_produto", "produto", "quantidade", "valor_unitario"}
        if extras:
            raise ErroRegra(f"Campos não permitidos no item: {', '.join(sorted(extras))}.", campo)
        id_produto, novo = item.get("id_produto"), item.get("produto")
        if (id_produto is None) == (novo is None):
            raise ErroRegra("Em cada item, informe o id do produto OU os dados de um novo.",
                            (*campo, "id_produto"))
        total = calcular_total_item(item.get("quantidade"), item.get("valor_unitario"), campo)
        if id_produto is not None:
            if sessao.get(Produto, id_produto) is None:
                raise ErroRegra(f"Produto {id_produto} não existe.", (*campo, "id_produto"))
        else:
            if set(novo) - set(_CAMPOS_PRODUTO):
                raise ErroRegra("Campos não permitidos no produto.", campo)
            id_produto = _novo_produto(sessao, novo.get("nome_produto"), novo.get("gtin"),
                                       novo.get("unidade"), campo)
        if id_produto in resolvidos:
            raise ErroRegra("Um produto só pode aparecer uma vez por nota.", (*campo, "id_produto"))
        resolvidos[id_produto] = (str(item["quantidade"]).strip(), str(item["valor_unitario"]).strip(), total)
    return resolvidos


def _gravar_itens(sessao, id_nota: int, resolvidos: dict) -> None:
    """Deixa os item_nota da nota exatamente iguais a `resolvidos`."""
    atuais = {i.id_produto: i for i in
              sessao.scalars(select(ItemNota).where(ItemNota.id_nota == id_nota))}
    for id_produto, item in atuais.items():
        if id_produto not in resolvidos:
            sessao.delete(item)
    for id_produto, (quantidade, valor_unitario, total) in resolvidos.items():
        item = atuais.get(id_produto)
        if item is None:
            sessao.add(ItemNota(id_nota=id_nota, id_produto=id_produto, quantidade=quantidade,
                                valor_unitario=valor_unitario, valor_total=total))
        else:
            item.quantidade, item.valor_unitario, item.valor_total = quantidade, valor_unitario, total
    _recalcular_total(sessao, id_nota)


def create_nota_fiscal(data_emissao: str, id_vendedor: int | None = None, id_comprador: int | None = None,
                       itens: list[dict] | None = None, *, vendedor: dict | None = None,
                       comprador: dict | None = None) -> int:
    """Cria a nota completa em UMA transação. data_emissao = 'AAAA-MM-DD'.
    vendedor/comprador: {nome, documento} para cadastrar um novo (em vez do id).
    Item: {id_produto | produto: {nome_produto, gtin, unidade}, quantidade, valor_unitario}."""
    if data_emissao in (None, ""):
        raise ErroRegra("Data de emissão é obrigatória.", ("data_emissao",))
    data_emissao = _data(data_emissao)
    with _sessao() as sessao:
        id_v = _resolver_participante(sessao, "vendedor", id_vendedor, vendedor)
        id_c = _resolver_participante(sessao, "comprador", id_comprador, comprador)
        resolvidos = _resolver_itens(sessao, itens)
        nota = NotaFiscal(data_emissao=data_emissao, valor_total=0.0, id_vendedor=id_v, id_comprador=id_c)
        sessao.add(nota)
        sessao.flush()
        _gravar_itens(sessao, nota.id_nota, resolvidos)
        return nota.id_nota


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
                       data_final: str | None = None, id_nota: int | None = None,
                       ordem: str = "padrao") -> list[dict]:
    """Datas 'AAAA-MM-DD' inclusivas; None = sem limite naquele lado. Não traz os itens.
    `id_nota` filtra pelo id exato (combina com as datas).
    `ordem`: "padrao" (data e id crescentes), "data_recente" (data e id decrescentes) ou
    "id_recente" (id decrescente), aplicada antes de limit/offset."""
    _validar_ordem(ordem, ORDENS_NOTA)
    ordenacao = {"padrao": (NotaFiscal.data_emissao, NotaFiscal.id_nota),
                 "data_recente": (NotaFiscal.data_emissao.desc(), NotaFiscal.id_nota.desc()),
                 "id_recente": (NotaFiscal.id_nota.desc(),)}[ordem]
    consulta = select(NotaFiscal).order_by(*ordenacao).limit(limit).offset(offset)
    if id_nota is not None:
        consulta = consulta.where(NotaFiscal.id_nota == id_nota)
    if data_inicial is not None:
        consulta = consulta.where(NotaFiscal.data_emissao >= _data(data_inicial))
    if data_final is not None:
        consulta = consulta.where(NotaFiscal.data_emissao <= _data(data_final))
    with _sessao() as sessao:
        return [_nota(n) for n in sessao.scalars(consulta)]


def update_nota_fiscal(id_nota: int, data_emissao: str | None = None, id_vendedor: int | None = None,
                       id_comprador: int | None = None, itens: list[dict] | None = None, *,
                       vendedor: dict | None = None, comprador: dict | None = None) -> bool:
    """None = não alterar. `itens`, quando informado, é a lista COMPLETA desejada (mínimo 1);
    os item_nota que saírem são apagados. Participantes e produtos nunca são apagados aqui."""
    data_emissao = _data(data_emissao)
    with _sessao() as sessao:
        nota = sessao.get(NotaFiscal, id_nota)
        if nota is None:
            return False
        if data_emissao is not None:
            nota.data_emissao = data_emissao
        if id_vendedor is not None or vendedor is not None:
            nota.id_vendedor = _resolver_participante(sessao, "vendedor", id_vendedor, vendedor)
        if id_comprador is not None or comprador is not None:
            nota.id_comprador = _resolver_participante(sessao, "comprador", id_comprador, comprador)
        if itens is not None:
            _gravar_itens(sessao, id_nota, _resolver_itens(sessao, itens))
        return True


def delete_nota_fiscal(id_nota: int) -> bool:
    """Apaga os itens e depois a nota, na mesma transação."""
    with _sessao() as sessao:
        return _excluir(sessao, NotaFiscal, id_nota)


def create_item_nota(id_nota: int, id_produto: int, quantidade: str, valor_unitario: str) -> None:
    total = calcular_total_item(quantidade, valor_unitario)
    with _sessao() as sessao:
        sessao.add(ItemNota(id_nota=id_nota, id_produto=id_produto, quantidade=str(quantidade).strip(),
                            valor_unitario=str(valor_unitario).strip(), valor_total=total))
        _recalcular_total(sessao, id_nota)


def read_item_nota(id_nota: int, id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _item(sessao.get(ItemNota, (id_nota, id_produto)))


def read_itens_nota(id_nota: int | None = None, limit: int = 500, offset: int = 0,
                    id_produto: int | None = None) -> list[dict]:
    """id_nota=None devolve itens de todas as notas; `id_produto` filtra pelo produto (combina com id_nota)."""
    consulta = select(ItemNota).order_by(ItemNota.id_nota, ItemNota.id_produto).limit(limit).offset(offset)
    if id_nota is not None:
        consulta = consulta.where(ItemNota.id_nota == id_nota)
    if id_produto is not None:
        consulta = consulta.where(ItemNota.id_produto == id_produto)
    with _sessao() as sessao:
        return [_item(i) for i in sessao.scalars(consulta)]


def update_item_nota(id_nota: int, id_produto: int, quantidade: str | None = None,
                     valor_unitario: str | None = None) -> bool:
    with _sessao() as sessao:
        item = sessao.get(ItemNota, (id_nota, id_produto))
        if item is None:
            return False
        quantidade = item.quantidade if quantidade is None else str(quantidade).strip()
        valor_unitario = item.valor_unitario if valor_unitario is None else str(valor_unitario).strip()
        item.valor_total = calcular_total_item(quantidade, valor_unitario)
        item.quantidade, item.valor_unitario = quantidade, valor_unitario
        _recalcular_total(sessao, id_nota)
        return True


def delete_item_nota(id_nota: int, id_produto: int) -> bool:
    """ErroRegra se for o último item da nota."""
    with _sessao() as sessao:
        item = sessao.get(ItemNota, (id_nota, id_produto))
        if item is None:
            return False
        quantos = sessao.scalar(select(func.count()).select_from(ItemNota).where(ItemNota.id_nota == id_nota))
        if quantos <= 1:
            raise ErroRegra("Não é possível excluir o último item da nota. Exclua a nota inteira.", ("itens",))
        sessao.delete(item)
        _recalcular_total(sessao, id_nota)
        return True
