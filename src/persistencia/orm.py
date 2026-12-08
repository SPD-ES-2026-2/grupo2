"""
Camada de persistência relacional (CRUD) sobre SQLAlchemy.

CONTRATO
  create_*   -> id gerado (participante/produto/nota_fiscal) ou None (item_nota)
  read_*     -> dict | None (busca por id);  read_<plural> -> list[dict]
  update_*   -> True se alterou, False se o registro não existe
                (parâmetros None = "não alterar aquele campo")
  delete_*   -> True se apagou, False se não existia
  Violação de integridade (FK, NOT NULL, PK duplicada) -> ErroIntegridade.
  Regra de negócio violada (RN01 a RN08: nota sem item, quantidade <= 0, produto repetido, último item,
  exclusão de cadastro em uso, id inexistente...) -> ErroRegra, subclasse de ErroIntegridade com `campo`.
  Falha de acesso ao SQLite -> sqlite3.Error.

Datas entram como 'AAAA-MM-DD' (str ou date) e saem como str.
quantidade e valor_unitario são VARCHAR no banco: sempre str (texto numérico com ponto decimal).
Totais (item e nota) são sempre CALCULADOS aqui (RN08): nenhum create_/update_ os recebe.
"""
# Entrega 2 (integrante 4: T4.1 a T4.4). O contrato público MUDOU em relação à entrega 1:
#   * totais (RN08/RN09): `valor_total` do item e da nota é SEMPRE calculado aqui; nenhuma função o recebe e `itens` com
#     `valor_total` são recusados;
#   * nota completa numa transação (RN01 a RN07): `create_nota_fiscal` e `update_nota_fiscal` aceitam ids existentes ou
#     cadastros novos (participante e produto) e gravam tudo ou nada; `parecidos_participante`/`parecidos_produto`
#     consultam cadastros com o mesmo documento/GTIN;
#   * regras de negócio violadas levantam `ErroRegra` (subclasse de `ErroIntegridade`) com `campo` indicando onde;
#   * listagens com ordem e filtro por id (RN27/RN28), aplicados antes de `limit/offset`.
# Quem chama as assinaturas que mudaram (desktop, API, testes) é ajustado pelos integrantes 3, 5 e 6.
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
    """Regra de negócio violada (RN01 a RN08). `campo` diz ONDE, ex.: ("itens", 0, "quantidade").

    Ser subclasse de `ErroIntegridade` é intencional: quem só trata `ErroIntegridade` continua funcionando.
    Quem trata os dois deve capturar `ErroRegra` ANTES, para não perder a mensagem específica.
    """

    def __init__(self, mensagem: str, campo=()):
        super().__init__(mensagem)
        self.campo = tuple(campo)


def _ativar_chaves_estrangeiras(conexao, _registro):
    cursor = conexao.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


event.listen(models.engine, "connect", _ativar_chaves_estrangeiras)

_fabricas: dict[str, sessionmaker] = {}


# Este trecho é ESTRITO: não cria a cópia do banco (isso é feito nos pontos de entrada, ver src/config.py).
# `tests/test_inicializacao_banco.py::test_processos_informam_base_ausente...` exige sqlite3.OperationalError
# citando "inicializar_banco" e nenhum arquivo criado. O motor secundário espera por bloqueio como `models.engine`.
def _fabrica_sessoes() -> sessionmaker:
    try:
        caminho = str(config.exigir_banco_relacional(DB_PATH))
    except FileNotFoundError as erro:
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


class _ErroDataInvalida(ErroRegra, ValueError):
    """Data fora do formato AAAA-MM-DD. É ValueError (contrato antigo) e ErroRegra (traz `campo`)."""


def _exigir_data(valor, campo=("data_emissao",)) -> date:
    """Data de emissão obrigatória (RN07): vazia = ErroRegra; mal formada = ErroRegra que também é ValueError."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        raise ErroRegra("Informe a data de emissão.", campo)
    try:
        return _data(valor)
    except (ValueError, TypeError) as erro:
        raise _ErroDataInvalida("A data de emissão deve estar no formato AAAA-MM-DD.", campo) from erro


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


# ---------------------------------------------------------------------------
# Totais (T4.1, RN08 e RN09)
# ---------------------------------------------------------------------------
CENTAVOS = Decimal("0.01")
_NUMERO = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?")   # mesma forma que o desktop grava: ponto decimal, sem milhar


def _numero_texto(valor) -> str:
    """Forma gravada no SQLite (TEXTO) de quantidade e valor unitário: como digitado, sem espaços nas pontas.
    `float` e `Decimal` (ex.: números vindos de JSON) saem em notação simples, nunca científica ("1e-05")."""
    if isinstance(valor, float):
        return format(Decimal(repr(valor)), "f")
    if isinstance(valor, Decimal):
        return format(valor, "f")
    return str(valor).strip()


def _decimal(valor, campo, rotulo: str) -> Decimal:
    """Texto/número -> Decimal. None, vazio ou não numérico = ErroRegra (nunca vira o texto "None")."""
    if valor is None or isinstance(valor, bool) or (isinstance(valor, str) and not valor.strip()):
        raise ErroRegra(f"Informe {rotulo}.", campo)
    texto = _numero_texto(valor)
    if not _NUMERO.fullmatch(texto):
        raise ErroRegra(f"{rotulo[0].upper()}{rotulo[1:]} deve ser um número com ponto decimal (ex.: 10.55).", campo)
    return Decimal(texto)


def calcular_total_item(quantidade, valor_unitario, campo=()) -> Decimal:
    """RN08: quantidade x valor unitário, 2 casas, arredondamento comercial (meio para cima), em Decimal (nunca float).

    quantidade > 0 e valor unitário >= 0 (RN07). Ex.: 3 x 10.555 = 31.665 -> 31.67 (com float daria 31.66).
    `campo` é o prefixo do caminho do item (ex.: ("itens", 0)) para o erro dizer ONDE.
    """
    campo = tuple(campo)
    qtd = _decimal(quantidade, (*campo, "quantidade"), "a quantidade")
    if qtd <= 0:
        raise ErroRegra("A quantidade deve ser maior que zero.", (*campo, "quantidade"))
    unitario = _decimal(valor_unitario, (*campo, "valor_unitario"), "o valor unitário")
    if unitario < 0:
        raise ErroRegra("O valor unitário não pode ser negativo.", (*campo, "valor_unitario"))
    try:
        return (qtd * unitario).quantize(CENTAVOS, ROUND_HALF_UP)
    except InvalidOperation as erro:
        raise ErroRegra("Quantidade e valor unitário resultam num total grande demais.", campo) from erro


def _somar(totais) -> float:
    """Soma de totais já arredondados (Decimal) -> valor gravado na nota (FLOAT no esquema)."""
    return float(sum(totais, Decimal(0)).quantize(CENTAVOS, ROUND_HALF_UP))


def _recalcular_total(sessao, id_nota: int) -> None:
    """nota.valor_total = soma dos valor_total dos itens (RN08). Chamar DEPOIS do flush dos itens."""
    sessao.flush()
    nota = sessao.get(NotaFiscal, id_nota)
    gravados = sessao.scalars(select(ItemNota.valor_total).where(ItemNota.id_nota == id_nota))
    nota.valor_total = _somar(Decimal(repr(float(total))) for total in gravados)


# ---------------------------------------------------------------------------
# Participante
# ---------------------------------------------------------------------------
def _exigir_texto(valor, campo, rotulo: str) -> str:
    """Texto obrigatório (RN07): None, vazio ou só espaços = ErroRegra. Devolve o valor COMO FOI DIGITADO (RN19)."""
    if valor is not None and not isinstance(valor, str):
        valor = str(valor)
    if valor is None or not valor.strip():
        raise ErroRegra(f"Informe {rotulo}.", campo)
    return valor


def _texto_opcional(valor) -> str | None:
    """Campo opcional (GTIN): None, vazio ou só espaços = sem valor."""
    if valor is None or not str(valor).strip():
        return None
    return str(valor)


def _novo_participante(sessao, nome, documento, campo=()) -> int:
    """Cria o participante NA SESSÃO recebida (a nota pode criar participantes na mesma transação: CA03)."""
    campo = tuple(campo)
    participante = Participante(
        nome=_exigir_texto(nome, (*campo, "nome"), "o nome do participante"),
        documento=_exigir_texto(documento, (*campo, "documento"), "o documento do participante"))
    sessao.add(participante)
    sessao.flush()
    return participante.id_participante


def create_participante(nome: str, documento: str) -> int:
    with _sessao() as sessao:
        return _novo_participante(sessao, nome, documento)


def read_participante(id_participante: int) -> dict | None:
    with _sessao() as sessao:
        return _participante(sessao.get(Participante, id_participante))


# [RN27 RN28] `ordem`: "padrao" = id crescente (como sempre foi); "recentes" = id decrescente. A ordem entra no `select`
# ANTES de `limit/offset` (vale antes da paginação). Nome desconhecido = ValueError (não é ignorado em silêncio).
ORDENS_PARTICIPANTE = {"padrao": (Participante.id_participante,),
                       "recentes": (Participante.id_participante.desc(),)}
ORDENS_PRODUTO = {"padrao": (Produto.id_produto,),
                  "recentes": (Produto.id_produto.desc(),)}
ORDENS_NOTA = {"padrao": (NotaFiscal.data_emissao, NotaFiscal.id_nota),
               "data_recente": (NotaFiscal.data_emissao.desc(), NotaFiscal.id_nota.desc()),
               "id_recente": (NotaFiscal.id_nota.desc(),)}
_ID_MAXIMO = 2**63 - 1   # maior inteiro que o SQLite aceita


def _ordem(ordens: dict, nome) -> tuple:
    if nome is None:
        nome = "padrao"
    try:
        return ordens[nome]
    except (KeyError, TypeError):
        raise ValueError(f"Ordem desconhecida: {nome!r}. Use uma de: {', '.join(ordens)}.") from None


def _id_exato(valor, nome: str) -> int:
    """Filtro por id (RN28): igualdade exata, só inteiro positivo."""
    if isinstance(valor, bool) or not isinstance(valor, int) or not 0 < valor <= _ID_MAXIMO:
        raise ValueError(f"{nome} deve ser um inteiro positivo.")
    return valor


def read_participantes(limit: int = 100, offset: int = 0, busca: str | None = None,
                       id_participante: int | None = None, ordem: str = "padrao") -> list[dict]:
    """`busca` filtra por trecho do nome ou do documento (LIKE). `id_participante` filtra por igualdade exata e
    combina (E) com `busca`. `ordem`: "padrao" (id crescente) ou "recentes" (id decrescente)."""
    consulta = select(Participante).order_by(*_ordem(ORDENS_PARTICIPANTE, ordem))
    if id_participante is not None:
        consulta = consulta.where(Participante.id_participante == _id_exato(id_participante, "id_participante"))
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Participante.nome.like(trecho),
                                      Participante.documento.like(trecho)))
    consulta = consulta.limit(limit).offset(offset)
    with _sessao() as sessao:
        return [_participante(p) for p in sessao.scalars(consulta)]


def update_participante(id_participante: int, nome: str | None = None, documento: str | None = None) -> bool:
    """None = não alterar. Nome e documento, se informados, não podem ser vazios (RN07). A correção se propaga a todas
    as notas do participante: o trigger do outbox gera o evento de cada uma."""
    if nome is not None:
        nome = _exigir_texto(nome, ("nome",), "o nome do participante")
    if documento is not None:
        documento = _exigir_texto(documento, ("documento",), "o documento do participante")
    with _sessao() as sessao:
        participante = sessao.get(Participante, id_participante)
        if participante is None:
            return False
        if nome is not None:
            participante.nome = nome
        if documento is not None:
            participante.documento = documento
        return True


# [RN04 CA05] Só o DESKTOP exclui participante e produto (a API REST não expõe este caminho). Participante usado em
# nota (como vendedor ou comprador) é recusado com a contagem de notas; sem uso, pode ser excluído. Nunca apagamos
# registros sem uso por conta própria (RN04: "são mantidos"). A chave estrangeira continua como rede de segurança.
def delete_participante(id_participante: int) -> bool:
    """ErroRegra (é ErroIntegridade) se ainda for vendedor/comprador de alguma nota."""
    with _sessao() as sessao:
        participante = sessao.get(Participante, id_participante)
        if participante is None:
            return False
        usos = sessao.scalar(select(func.count()).select_from(NotaFiscal).where(
            or_(NotaFiscal.id_vendedor == id_participante, NotaFiscal.id_comprador == id_participante)))
        if usos:
            raise ErroRegra(f"Participante {id_participante} é vendedor ou comprador de {usos} nota(s); "
                            "exclua ou altere essas notas antes.", ("id_participante",))
        sessao.delete(participante)
        return True


# ---------------------------------------------------------------------------
# Produto
# ---------------------------------------------------------------------------
def _novo_produto(sessao, nome_produto, gtin, unidade, campo=()) -> int:
    """Cria o produto NA SESSÃO recebida. RN07: nome e unidade obrigatórios; só o GTIN é opcional."""
    campo = tuple(campo)
    produto = Produto(
        nome_produto=_exigir_texto(nome_produto, (*campo, "nome_produto"), "o nome do produto"),
        gtin=_texto_opcional(gtin),
        unidade=_exigir_texto(unidade, (*campo, "unidade"), "a unidade do produto"))
    sessao.add(produto)
    sessao.flush()
    return produto.id_produto


def create_produto(nome_produto: str, gtin: str | None, unidade: str) -> int:
    """Nome e unidade obrigatórios (RN07); `gtin` opcional (None ou vazio = sem GTIN)."""
    with _sessao() as sessao:
        return _novo_produto(sessao, nome_produto, gtin, unidade)


def read_produto(id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _produto(sessao.get(Produto, id_produto))


def read_produtos(limit: int = 100, offset: int = 0, busca: str | None = None,
                  id_produto: int | None = None, ordem: str = "padrao") -> list[dict]:
    """`busca` filtra por trecho do nome_produto ou do gtin (LIKE). `id_produto` filtra por igualdade exata e combina
    (E) com `busca`. `ordem`: "padrao" (id crescente) ou "recentes" (id decrescente)."""
    consulta = select(Produto).order_by(*_ordem(ORDENS_PRODUTO, ordem))
    if id_produto is not None:
        consulta = consulta.where(Produto.id_produto == _id_exato(id_produto, "id_produto"))
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Produto.nome_produto.like(trecho), Produto.gtin.like(trecho)))
    consulta = consulta.limit(limit).offset(offset)
    with _sessao() as sessao:
        return [_produto(p) for p in sessao.scalars(consulta)]


def update_produto(id_produto: int, nome_produto: str | None = None, gtin: str | None = None,
                   unidade: str | None = None) -> bool:
    """None = não alterar. Nome e unidade, se informados, não podem ser vazios (RN07). `gtin=""` LIMPA o GTIN."""
    if nome_produto is not None:
        nome_produto = _exigir_texto(nome_produto, ("nome_produto",), "o nome do produto")
    if unidade is not None:
        unidade = _exigir_texto(unidade, ("unidade",), "a unidade do produto")
    with _sessao() as sessao:
        produto = sessao.get(Produto, id_produto)
        if produto is None:
            return False
        if nome_produto is not None:
            produto.nome_produto = nome_produto
        if gtin is not None:
            produto.gtin = _texto_opcional(gtin)
        if unidade is not None:
            produto.unidade = unidade
        return True


# [RN04 CA05] Mesma regra de `delete_participante`: produto em algum item de nota é recusado, dizendo em quantas notas.
def delete_produto(id_produto: int) -> bool:
    """ErroRegra (é ErroIntegridade) se o produto estiver em algum item de nota."""
    with _sessao() as sessao:
        produto = sessao.get(Produto, id_produto)
        if produto is None:
            return False
        usos = sessao.scalar(select(func.count(func.distinct(ItemNota.id_nota))).where(
            ItemNota.id_produto == id_produto))
        if usos:
            raise ErroRegra(f"Produto {id_produto} aparece em {usos} nota(s); "
                            "exclua ou altere essas notas antes.", ("id_produto",))
        sessao.delete(produto)
        return True


# ---------------------------------------------------------------------------
# Cadastros parecidos (RN02, fluxo "Inserir", passo 3): consulta pura, não altera nada
# ---------------------------------------------------------------------------
def _digitos(texto) -> str:
    return "".join(c for c in str(texto) if c.isascii() and c.isdigit())


def parecidos_participante(documento: str, limite: int = 5) -> list[dict]:
    """Participantes com o MESMO documento, comparando só os dígitos ("21.667.453/0001-46" == "21667453000146").
    Documento sem dígitos = []. A tela usa para oferecer "já existe o id X: usar este?"."""
    alvo = _digitos(documento) if documento is not None else ""
    if not alvo or limite <= 0:
        return []
    achados = []
    with _sessao() as sessao:
        linhas = sessao.execute(select(Participante.id_participante, Participante.nome, Participante.documento)
                                .order_by(Participante.id_participante))
        for id_participante, nome, doc in linhas:
            if _digitos(doc) == alvo:
                achados.append({"id_participante": id_participante, "nome": nome, "documento": doc})
                if len(achados) >= limite:
                    break
    return achados


def parecidos_produto(gtin: str, limite: int = 5) -> list[dict]:
    """Produtos com o MESMO GTIN, comparando só os dígitos. GTIN sem dígitos = []."""
    alvo = _digitos(gtin) if gtin is not None else ""
    if not alvo or limite <= 0:
        return []
    achados = []
    with _sessao() as sessao:
        linhas = sessao.execute(select(Produto.id_produto, Produto.nome_produto, Produto.gtin, Produto.unidade)
                                .where(Produto.gtin.is_not(None)).order_by(Produto.id_produto))
        for id_produto, nome, codigo, unidade in linhas:
            if _digitos(codigo) == alvo:
                achados.append({"id_produto": id_produto, "nome_produto": nome, "gtin": codigo,
                                "unidade": unidade})
                if len(achados) >= limite:
                    break
    return achados


# ---------------------------------------------------------------------------
# Nota fiscal completa numa transação (T4.2, RN01 a RN08)
# ---------------------------------------------------------------------------
# `campo` dos erros (para a API montar o `loc` do 422 e o /crud sublinhar o campo certo: CA02):
#   ("data_emissao",) · ("id_vendedor",) / ("id_comprador",) para id inexistente ou inválido ·
#   ("vendedor",) / ("comprador",) quando faltam os dois (id e dados) ou vêm os dois · ("vendedor", "nome") para dados novos ·
#   ("itens",) lista vazia/último item · ("itens", i, "id_produto") · ("itens", i, "produto", "nome_produto") ·
#   ("itens", i, "quantidade") · ("itens", i, "valor_unitario") · ("itens", i, "valor_total") campo proibido (RN09).
_CAMPOS_ITEM = ("id_produto", "produto", "quantidade", "valor_unitario")
_CAMPOS_PARTICIPANTE_NOVO = ("nome", "documento")
_CAMPOS_PRODUTO_NOVO = ("nome_produto", "gtin", "unidade")


def _dados_novos(dados, permitidos: tuple, campo: tuple, rotulo: str) -> dict:
    """Valida o dicionário de um cadastro novo: tem de ser dict e só pode ter os campos do cadastro."""
    if not isinstance(dados, dict):
        raise ErroRegra(f"Os dados {rotulo} devem ser um objeto.", campo)
    for chave in dados:
        if chave not in permitidos:
            raise ErroRegra(f"Campo não aceito {rotulo}: {chave}.", (*campo, chave))
    return dados


def _id_existente(sessao, modelo, valor, campo: tuple, rotulo: str) -> int:
    """Id informado pelo usuário: inteiro positivo que EXISTE (CA02: recusa com indicação do campo)."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ErroRegra(f"O id {rotulo} deve ser um inteiro positivo.", campo)
    if sessao.get(modelo, valor) is None:
        raise ErroRegra(f"Não existe {rotulo} com o id {valor}.", campo)
    return valor


def _resolver_participante(sessao, papel: str, id_participante, dados) -> int:
    """Id existente OU dados de um novo participante (criado nesta sessão), nunca os dois, nunca nenhum."""
    if id_participante is not None and dados is not None:
        raise ErroRegra(f"Informe o id do {papel} ou os dados de um novo, não os dois.", (papel,))
    if id_participante is None and dados is None:
        raise ErroRegra(f"Informe o {papel}: um id existente ou os dados de um novo participante.", (papel,))
    if id_participante is not None:
        return _id_existente(sessao, Participante, id_participante, (f"id_{papel}",), f"participante ({papel})")
    dados = _dados_novos(dados, _CAMPOS_PARTICIPANTE_NOVO, (papel,), f"do {papel}")
    return _novo_participante(sessao, dados.get("nome"), dados.get("documento"), (papel,))


def _resolver_itens(sessao, itens) -> list[dict]:
    """Valida e resolve a lista de itens: [{id_produto, quantidade, valor_unitario, total}] (RN01, RN03, RN07, RN08, RN09).

    Cada item traz `id_produto` OU `produto` (dados de um novo, criado nesta sessão), `quantidade` e `valor_unitario`.
    `valor_total` (ou qualquer campo fora da lista) é recusado: o total é calculado aqui. Produto repetido = recusado.
    """
    if not isinstance(itens, (list, tuple)) or not itens:
        raise ErroRegra("A nota precisa de pelo menos 1 item.", ("itens",))
    resolvidos, vistos = [], set()
    for posicao, item in enumerate(itens):
        campo = ("itens", posicao)
        if not isinstance(item, dict):
            raise ErroRegra("Cada item deve ser um objeto.", campo)
        for chave in item:
            if chave == "valor_total":
                raise ErroRegra("O valor total do item é calculado pelo sistema e não pode ser informado.",
                                (*campo, chave))
            if chave not in _CAMPOS_ITEM:
                raise ErroRegra(f"Campo não aceito no item: {chave}.", (*campo, chave))
        total = calcular_total_item(item.get("quantidade"), item.get("valor_unitario"), campo)
        id_produto, novo = item.get("id_produto"), item.get("produto")
        if id_produto is not None and novo is not None:
            raise ErroRegra("Informe o id do produto ou os dados de um novo, não os dois.", (*campo, "id_produto"))
        if id_produto is None and novo is None:
            raise ErroRegra("Informe o produto do item: um id existente ou os dados de um novo produto.",
                            (*campo, "id_produto"))
        if id_produto is not None:
            id_produto = _id_existente(sessao, Produto, id_produto, (*campo, "id_produto"), "produto")
        else:
            novo = _dados_novos(novo, _CAMPOS_PRODUTO_NOVO, (*campo, "produto"), "do produto")
            id_produto = _novo_produto(sessao, novo.get("nome_produto"), novo.get("gtin"), novo.get("unidade"),
                                       (*campo, "produto"))
        if id_produto in vistos:
            raise ErroRegra(f"O produto {id_produto} aparece mais de uma vez na nota.", (*campo, "id_produto"))
        vistos.add(id_produto)
        resolvidos.append({"id_produto": id_produto, "quantidade": _numero_texto(item["quantidade"]),
                           "valor_unitario": _numero_texto(item["valor_unitario"]), "total": total})
    return resolvidos


def _gravar_itens(sessao, id_nota: int, resolvidos: list[dict]) -> None:
    """Deixa os item_nota da nota EXATAMENTE como `resolvidos`: insere os novos, atualiza os que mudaram e APAGA os que
    saíram (RN06). Participantes e produtos nunca são apagados aqui (RN05/RN06)."""
    atuais = {i.id_produto: i for i in sessao.scalars(select(ItemNota).where(ItemNota.id_nota == id_nota))}
    for r in resolvidos:
        item = atuais.pop(r["id_produto"], None)
        if item is None:
            sessao.add(ItemNota(id_nota=id_nota, id_produto=r["id_produto"], quantidade=r["quantidade"],
                                valor_unitario=r["valor_unitario"], valor_total=float(r["total"])))
        else:
            item.quantidade = r["quantidade"]
            item.valor_unitario = r["valor_unitario"]
            item.valor_total = float(r["total"])
    for sobra in atuais.values():
        sessao.delete(sobra)
    sessao.flush()


# [RN01 RN02 RN08 RN09 RN10 CA01 CA03] Tudo dentro de UM `with _sessao()`: participantes novos, produtos novos, nota,
# itens e total. Qualquer falha (inclusive de banco) desfaz TUDO: nenhum participante, produto ou nota sobra. O id da
# nota vem do SQLite (RN10); a função não aceita id de nota. Vendedor e comprador podem ser o MESMO (RN01).
def create_nota_fiscal(data_emissao: str | date, id_vendedor: int | None = None, id_comprador: int | None = None,
                       itens: list[dict] | None = None, *, vendedor: dict | None = None,
                       comprador: dict | None = None) -> int:
    """Cria a nota completa (tudo ou nada) e devolve o `id_nota` gerado pelo SQLite.

    * `id_vendedor`/`id_comprador`: id de participante existente; OU `vendedor`/`comprador` = {nome, documento} de um
      participante novo (criado na mesma transação). Nunca os dois, nunca nenhum.
    * `itens` (mínimo 1): {id_produto | produto: {nome_produto, gtin, unidade}, quantidade, valor_unitario}.
    * O total do item e o da nota são calculados (RN08); informar `valor_total` é recusado (RN09).
    Violação de regra = ErroRegra com `campo`.
    """
    with _sessao() as sessao:
        data = _exigir_data(data_emissao)
        id_vend = _resolver_participante(sessao, "vendedor", id_vendedor, vendedor)
        id_comp = _resolver_participante(sessao, "comprador", id_comprador, comprador)
        resolvidos = _resolver_itens(sessao, itens)
        nota = NotaFiscal(data_emissao=data, valor_total=_somar(r["total"] for r in resolvidos),
                          id_vendedor=id_vend, id_comprador=id_comp)
        sessao.add(nota)
        sessao.flush()
        id_nota = nota.id_nota
        _gravar_itens(sessao, id_nota, resolvidos)
        return id_nota


def read_nota_fiscal(id_nota: int) -> dict | None:
    with _sessao() as sessao:
        return _nota(sessao.get(NotaFiscal, id_nota))


# [E2 T5.1 RN14] É o que alimenta o formulário de ALTERAÇÃO do /crud (a lista vem do Elasticsearch, o formulário vem
# do SQLite, para ninguém editar uma versão atrasada). REF-A: api_rest.py::nota_para_edicao devolve isto + a situação
# de sincronização da nota. Os valores `quantidade`/`valor_unitario` saem como TEXTO: a tela converte para exibir.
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

    `id_nota` filtra por igualdade exata e combina (E) com as datas. `ordem` (aplicada antes de limit/offset):
    "padrao" = data e id crescentes (como sempre foi), "data_recente" = data e id decrescentes,
    "id_recente" = id decrescente."""
    consulta = select(NotaFiscal).order_by(*_ordem(ORDENS_NOTA, ordem))
    if id_nota is not None:
        consulta = consulta.where(NotaFiscal.id_nota == _id_exato(id_nota, "id_nota"))
    if data_inicial is not None:
        consulta = consulta.where(NotaFiscal.data_emissao >= _data(data_inicial))
    if data_final is not None:
        consulta = consulta.where(NotaFiscal.data_emissao <= _data(data_final))
    consulta = consulta.limit(limit).offset(offset)
    with _sessao() as sessao:
        return [_nota(n) for n in sessao.scalars(consulta)]


# [RN01 RN02 RN06 RN08] `None` = não alterar. `itens`, se informado, é a lista COMPLETA desejada (mínimo 1): o que ficar
# de fora tem o `item_nota` apagado (RN06) e o total é recalculado. Participantes e produtos NUNCA são apagados aqui
# (RN05/RN06). Trocar vendedor/comprador = trocar o id (existente) ou criar um cadastro novo na mesma transação.
# Corrigir NOME, DOCUMENTO ou GTIN é outra operação (`update_participante`/`update_produto`, pelo desktop) e se propaga
# sozinha a todas as notas: os triggers `trg_outbox_part_upd` e `trg_outbox_prod_upd` geram o evento de cada nota.
def update_nota_fiscal(id_nota: int, data_emissao: str | date | None = None, id_vendedor: int | None = None,
                       id_comprador: int | None = None, itens: list[dict] | None = None, *,
                       vendedor: dict | None = None, comprador: dict | None = None) -> bool:
    """Altera a nota (tudo ou nada). False se a nota não existe. Não há `valor_total` para informar: com `itens`, o total
    é recalculado (RN08). Mesmas regras e mesmo formato de `itens`/`vendedor`/`comprador` de `create_nota_fiscal`."""
    with _sessao() as sessao:
        nota = sessao.get(NotaFiscal, id_nota)
        if nota is None:
            return False
        if data_emissao is not None:
            nota.data_emissao = _exigir_data(data_emissao)
        if id_vendedor is not None or vendedor is not None:
            nota.id_vendedor = _resolver_participante(sessao, "vendedor", id_vendedor, vendedor)
        if id_comprador is not None or comprador is not None:
            nota.id_comprador = _resolver_participante(sessao, "comprador", id_comprador, comprador)
        if itens is not None:
            _gravar_itens(sessao, id_nota, _resolver_itens(sessao, itens))
            _recalcular_total(sessao, id_nota)
        return True


# [RN05] Apaga a nota e seus `item_nota` (cascata do relacionamento `NotaFiscal.itens`); participantes e produtos ficam.
# A regra "não excluir o último item" (RN03) vale para `delete_item_nota`, NÃO para esta função: a cascata usa
# `sessao.delete(nota)` e não passa por lá. Efeito no outbox: N linhas de item + 1 linha `nota.excluida`;
# `agrupar_por_nota` dá prioridade à exclusão quando ela é a última (CA08).
def delete_nota_fiscal(id_nota: int) -> bool:
    """Apaga os itens e depois a nota, na mesma transação."""
    with _sessao() as sessao:
        return _excluir(sessao, NotaFiscal, id_nota)


# [RN03 RN08] Sem `valor_total`: o total do item é calculado e o da nota é recalculado na mesma transação.
# `quantidade`/`valor_unitario` None, vazios ou não numéricos são recusados (ErroRegra) ANTES de gravar: o `None`
# nunca mais vira o texto "None".
def create_item_nota(id_nota: int, id_produto: int, quantidade: str, valor_unitario: str) -> None:
    """Acrescenta um item a uma nota existente. Produto repetido na nota é recusado (RN03)."""
    with _sessao() as sessao:
        total = calcular_total_item(quantidade, valor_unitario)
        if sessao.get(NotaFiscal, id_nota) is None:
            raise ErroRegra(f"Não existe nota com o id {id_nota}.", ("id_nota",))
        if sessao.get(Produto, id_produto) is None:
            raise ErroRegra(f"Não existe produto com o id {id_produto}.", ("id_produto",))
        if sessao.get(ItemNota, (id_nota, id_produto)) is not None:
            raise ErroRegra(f"O produto {id_produto} já está na nota {id_nota}.", ("id_produto",))
        sessao.add(ItemNota(id_nota=id_nota, id_produto=id_produto, quantidade=_numero_texto(quantidade),
                            valor_unitario=_numero_texto(valor_unitario), valor_total=float(total)))
        _recalcular_total(sessao, id_nota)


def read_item_nota(id_nota: int, id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _item(sessao.get(ItemNota, (id_nota, id_produto)))


def read_itens_nota(id_nota: int | None = None, limit: int = 500, offset: int = 0,
                    id_produto: int | None = None) -> list[dict]:
    """id_nota=None devolve itens de todas as notas. `id_produto` filtra por igualdade exata e combina (E) com
    `id_nota`. Itens de nota não têm ordenação escolhível (RN27): sempre por id_nota e id_produto."""
    consulta = select(ItemNota).order_by(ItemNota.id_nota, ItemNota.id_produto).limit(limit).offset(offset)
    if id_nota is not None:
        consulta = consulta.where(ItemNota.id_nota == id_nota)
    if id_produto is not None:
        consulta = consulta.where(ItemNota.id_produto == _id_exato(id_produto, "id_produto"))
    with _sessao() as sessao:
        return [_item(i) for i in sessao.scalars(consulta)]


# [RN08] Sem `valor_total`. Quantidade/valor None = manter o atual; o total do item é recalculado com os valores finais
# e depois o total da nota, na mesma transação.
def update_item_nota(id_nota: int, id_produto: int, quantidade: str | None = None,
                     valor_unitario: str | None = None) -> bool:
    with _sessao() as sessao:
        item = sessao.get(ItemNota, (id_nota, id_produto))
        if item is None:
            return False
        nova_qtd = item.quantidade if quantidade is None else quantidade
        novo_unitario = item.valor_unitario if valor_unitario is None else valor_unitario
        total = calcular_total_item(nova_qtd, novo_unitario)
        item.quantidade = _numero_texto(nova_qtd)
        item.valor_unitario = _numero_texto(novo_unitario)
        item.valor_total = float(total)
        _recalcular_total(sessao, id_nota)
        return True


# [RN03 RN06 CA04] Conta os itens da nota ANTES de apagar: o último não pode sair (exclua a nota inteira). Depois de
# apagar, o total da nota é recalculado.
def delete_item_nota(id_nota: int, id_produto: int) -> bool:
    with _sessao() as sessao:
        item = sessao.get(ItemNota, (id_nota, id_produto))
        if item is None:
            return False
        restantes = sessao.scalar(select(func.count()).select_from(ItemNota).where(ItemNota.id_nota == id_nota))
        if restantes <= 1:
            raise ErroRegra("Não é possível excluir o último item da nota. Exclua a nota inteira.", ("itens",))
        sessao.delete(item)
        _recalcular_total(sessao, id_nota)
        return True
