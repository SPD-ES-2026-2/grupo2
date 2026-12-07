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
# [E2 T4.1 T4.2 T4.4 · MAPA DESTE ARQUIVO] Quase tudo da entrega 2 no ORM já existe no REF-A
# (src/persistencia/orm.py, 510 linhas contra as 328 daqui). Ordem sugerida de trabalho:
#   1. T4.1  `_decimal`, `calcular_total_item`, `_recalcular_total` e totais fora das assinaturas (RN08, RN09).
#   2. T4.2  `ErroRegra`, `_resolver_participante`, `_resolver_itens`, `_gravar_itens`, `create/update_nota_fiscal`
#            novos, `parecidos_*`, último item (RN01 a RN07). Tudo numa transação só (RN02).
#   3. T4.4  ordem e filtro por id nas leituras (RN27, RN28). SEM REF-A: o REF-A não tem; ver cada `read_*`.
# O contrato público muda: quem chama `create_nota_fiscal`, `update_nota_fiscal`, `create_item_nota` e
# `update_item_nota` deve ser ajustado junto (desktop: `modelo_base.py` e `controlador_principal.py`;
# API: `api_rest.py`; testes: `tests/test_persistencia.py` tem ~42 chamadas). Não deixe a base quebrada
# entre commits: combine com os integrantes 3, 5 e 6 antes de mudar as assinaturas.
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


# [E2 T4.2 RN02 CA02] Acrescente aqui (REF-A orm.py, logo após `ErroIntegridade`):
#     class ErroRegra(ErroIntegridade):  # regra de negócio violada; `campo` diz ONDE (ex.: ("itens", 0, "quantidade"))
#         def __init__(self, mensagem, campo=()): super().__init__(mensagem); self.campo = tuple(campo)
# Ser SUBCLASSE de ErroIntegridade é intencional: quem só trata ErroIntegridade continua funcionando.
# ARMADILHA: quem trata os dois deve capturar `ErroRegra` ANTES de `ErroIntegridade` (REF-A:
# desktop/models/modelo_base.py::executar), senão a mensagem específica se perde na genérica.
# A API usa `campo` para montar o `loc` do erro 422 e o /crud sublinhar o campo certo (CA02).
def _ativar_chaves_estrangeiras(conexao, _registro):
    cursor = conexao.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


event.listen(models.engine, "connect", _ativar_chaves_estrangeiras)

_fabricas: dict[str, sessionmaker] = {}


# [E2 T1.1 T1.2] Duas diferenças do REF-A que NÃO devem ser copiadas cegamente:
#   * O REF-A cria a cópia do banco AQUI (se o caminho é o padrão e não existe). Neste repositório a criação é feita
#     nos pontos de entrada (ver comentário em src/config.py). Mantenha este trecho estrito: `tests/test_inicializacao_banco.py
#     ::test_processos_informam_base_ausente...` exige sqlite3.OperationalError citando "inicializar_banco" e nenhum arquivo criado.
#   * Copie do REF-A a espera por bloqueio: `connect_args={"timeout": 30}` no `create_engine` do motor secundário
#     (abaixo), igual ao `models.engine`.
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


# [E2 T4.1 T4.2] `None` = "não alterar". Consequência: não dá para LIMPAR um campo opcional (GTIN) passando None.
# O REF-A resolve com string vazia (`update_produto(..., gtin="")` apaga o GTIN). O desktop já faz essa
# conversão em `controlador_principal.salvar` (`"" if valor is None else valor`): mantenha os dois lados coerentes.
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


# [E2 T4.2 RN07 RN02] Nome e documento obrigatórios (vazio ou só espaços = recusado com ErroRegra e `campo`).
# REF-A: `_exigir_texto` + `_novo_participante(sessao, nome, documento, campo)` recebe a SESSÃO, para a nota poder criar
# participantes novos na mesma transação (CA03: se algo falhar, nenhum participante sobra). `create_participante`
# público apenas abre a sessão e delega. Não grave o documento "limpo": o SQLite guarda como foi digitado
# (RN19: nada de normalização antes do Elasticsearch).
def create_participante(nome: str, documento: str) -> int:
    with _sessao() as sessao:
        participante = Participante(nome=nome, documento=documento)
        sessao.add(participante)
        sessao.flush()
        return participante.id_participante


def read_participante(id_participante: int) -> dict | None:
    with _sessao() as sessao:
        return _participante(sessao.get(Participante, id_participante))


# [E2 T4.4 RN27 RN28 · SEM REF-A] Acrescentar DOIS parâmetros novos, ambos com padrão que preserva o comportamento de hoje:
#     read_participantes(limit=100, offset=0, busca=None, id_participante=None, ordem="padrao")
#   * `id_participante`: igualdade exata (`Participante.id_participante == valor`). Combina com `busca` por E (dois `.where`).
#   * `ordem`: "padrao" = id crescente (como hoje); "recentes" = id decrescente. Valor desconhecido = ValueError (não ignore em silêncio).
#   A ordem entra no `select` ANTES de `.limit().offset()` (RN27: "vale antes da paginação"). Hoje o `order_by` já está
#   antes, então só troque a coluna/direção em vez de reordenar a lista em Python depois do limit.
#   Os nomes `id_participante`, `id_produto`, `id_nota` e `ordem` são os usados pelo desktop como kwargs: o
#   `ControladorPrincipal.listar` repassa `**parametros` com o `nome` de cada filtro; mudar um nome aqui exige mudar lá.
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


# [E2 T4.2 RN04 CA05] Só o DESKTOP exclui participante e produto: a API REST não deve expor esse caminho. Hoje a
# recusa vem do SQLite (FK) como ErroIntegridade e o desktop mostra uma frase genérica. A T3.2 pede "explicar a recusa":
# ANTES de excluir, conte as notas que usam o registro (id_vendedor/id_comprador = id; para produto, item_nota.id_produto) e
# levante ErroRegra("Participante 12 é vendedor ou comprador de 3 nota(s); exclua ou altere essas notas antes.").
# SEM REF-A para esta mensagem (o REF-A mantém a frase genérica). A FK continua como rede de segurança.
# Registros sem uso (nenhuma nota) PODEM ser excluídos; não os apague automaticamente nunca (RN04: "são mantidos").
def delete_participante(id_participante: int) -> bool:
    """ErroIntegridade se ainda for vendedor/comprador de alguma nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Participante, id_participante)


# [E2 T4.2 RN07] MUDANÇA DE REGRA: aqui o nome do produto é opcional (`str | None`); na entrega 2 NOME E UNIDADE são
# obrigatórios e só o GTIN é opcional. REF-A: `_novo_produto` com `_exigir_texto` nos dois. Efeitos em cascata:
#   * desktop `CADASTROS["produto"]`: o Campo("nome_produto") deixa de ser `opcional=True`;
#   * `tests/test_persistencia.py::test_produto_opcionais_aceitam_none` passa a exigir ErroRegra para nome vazio.
# Dados antigos com nome nulo continuam existindo no SQLite; a regra vale para o que for criado/alterado daqui em diante.
def create_produto(nome_produto: str | None, gtin: str | None, unidade: str) -> int:
    with _sessao() as sessao:
        produto = Produto(nome_produto=nome_produto, gtin=gtin, unidade=unidade)
        sessao.add(produto)
        sessao.flush()
        return produto.id_produto


# [E2 T4.2 RN02 · REF-A orm.py linhas 252 a 273] Acrescente aqui `parecidos_participante(documento, limite=5)` e
# `parecidos_produto(gtin, limite=5)`: devolvem os cadastros com o MESMO documento/GTIN comparando SÓ OS DÍGITOS
# ("21.667.453/0001-46" == "21667453000146"). É consulta pura (não altera nada). A tela do /crud usa para mostrar
# "já existe o id X: usar este?" (fluxo "Inserir", passo 3). ARMADILHA: não compare com SQL `=` (as máscaras variam);
# o REF-A filtra em Python depois de `select`, aceitável para 33 mil participantes. Ignore GTIN/documento vazio (devolva []).
def read_produto(id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _produto(sessao.get(Produto, id_produto))


# [E2 T4.4 RN27 RN28 · SEM REF-A] Igual a `read_participantes`: acrescentar `id_produto=None` (igualdade exata) e
# `ordem="padrao"|"recentes"` (id crescente | id decrescente), aplicados antes de limit/offset.
def read_produtos(limit: int = 100, offset: int = 0, busca: str | None = None) -> list[dict]:
    """`busca` filtra por trecho do nome_produto ou do gtin (LIKE)."""
    consulta = select(Produto).order_by(Produto.id_produto).limit(limit).offset(offset)
    if busca:
        trecho = f"%{busca}%"
        consulta = consulta.where(or_(Produto.nome_produto.like(trecho), Produto.gtin.like(trecho)))
    with _sessao() as sessao:
        return [_produto(p) for p in sessao.scalars(consulta)]


# [E2 T4.2 RN07] Se `nome_produto` ou `unidade` vierem preenchidos, não podem ser vazios (ErroRegra). `gtin=""` limpa o GTIN.
def update_produto(id_produto: int, nome_produto: str | None = None, gtin: str | None = None,
                   unidade: str | None = None) -> bool:
    """None = não alterar (não dá para limpar gtin/nome por aqui)."""
    with _sessao() as sessao:
        return _atualizar(sessao, Produto, id_produto,
                          {"nome_produto": nome_produto, "gtin": gtin, "unidade": unidade})


# [E2 T4.2 RN04 CA05] Mesma regra de `delete_participante`: recusa com mensagem que diga em quantas notas o produto aparece.
def delete_produto(id_produto: int) -> bool:
    """ErroIntegridade se o produto estiver em algum item de nota."""
    with _sessao() as sessao:
        return _excluir(sessao, Produto, id_produto)


# [E2 T4.1 T4.2 RN01 RN02 RN03 RN07 RN08 · ANTES DE ESCREVER create_nota_fiscal, leia REF-A orm.py linhas 110 a 366]
# Peças que o REF-A acrescenta (copie e adapte; cada uma é pequena):
#   _decimal / calcular_total_item(quantidade, valor_unitario, campo=())
#         quantidade > 0, valor unitário >= 0; Decimal, nunca float; `quantize(Decimal("0.01"), ROUND_HALF_UP)`.
#         CA06: 3 x 10,555 = 31,665 -> 31,67 (com float daria 31,66). Número inválido = ErroRegra com `campo`.
#   _recalcular_total(sessao, id_nota)       nota.valor_total = soma dos totais dos itens (Decimal), depois do flush.
#   _resolver_participante(sessao, papel, id, dados)   id existente OU dados de um novo, nunca os dois, nunca nenhum.
#   _resolver_itens(sessao, itens)           lista não vazia; id_produto OU produto novo; produto repetido = recusado (RN03).
#   _gravar_itens(sessao, id_nota, resolvidos)  deixa os item_nota EXATAMENTE como `resolvidos` (apaga os que saíram: RN06).
# ARMADILHA 1: use SEMPRE a mesma sessão em todas essas etapas e só faça commit no fim (`_sessao()` já faz). Se criar
# participante ou produto numa sessão e a nota em outra, uma falha deixa lixo no banco (CA03).
# ARMADILHA 2: `sessao.flush()` antes de ler `id` gerado; o SQLite é quem gera os ids (RN10).
# ARMADILHA 3: cada `INSERT/UPDATE/DELETE` aqui dispara triggers do outbox; é normal gerar várias linhas por nota
# (`outbox.agrupar_por_nota` as junta num evento só).
_CAMPOS_ITEM = ("id_produto", "quantidade", "valor_unitario", "valor_total")


# [E2 T4.2 RN01 RN02 RN08 RN09 RN10 CA01 CA03 · ASSINATURA NOVA] Hoje: (data_emissao, valor_total, id_vendedor, id_comprador, itens).
# Na entrega 2, igual ao REF-A:
#     create_nota_fiscal(data_emissao, id_vendedor=None, id_comprador=None, itens=None, *, vendedor=None, comprador=None) -> int
#   * SEM `valor_total` (calculado). Item = {id_produto | produto: {nome_produto, gtin, unidade}, quantidade, valor_unitario}.
#   * Recusar (ErroRegra): data vazia; sem vendedor ou comprador; itens vazios; item com campo extra (inclusive `valor_total`: RN09).
#   * Vendedor e comprador podem ser o MESMO id (RN01): não valide "diferentes".
#   * Nunca aceita id de NOTA: o usuário não informa (RN10); o `id_nota` vem do SQLite.
#   * Tudo dentro de UM `with _sessao()`: participantes novos, produtos novos, nota, itens e total.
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


# [E2 T4.4 RN27 RN28 · SEM REF-A] Acrescentar `id_nota=None` (igualdade exata, combina por E com as datas) e `ordem`:
#     "padrao"        ORDER BY data_emissao, id_nota          (como hoje; é o que a aba abre mostrando: CA21)
#     "data_recente"  ORDER BY data_emissao DESC, id_nota DESC
#     "id_recente"    ORDER BY id_nota DESC
# O `order_by` fica antes de `.limit().offset()`. Use um dicionário {nome: tuple_de_colunas} em vez de `if/elif` solto, e
# levante ValueError para nome desconhecido. A coluna `data_emissao` é Date: a ordenação é correta como data, não como texto.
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


# [E2 T4.2 RN01 RN02 RN06 RN08 · ASSINATURA NOVA] Igual ao REF-A:
#     update_nota_fiscal(id_nota, data_emissao=None, id_vendedor=None, id_comprador=None, itens=None, *, vendedor=None, comprador=None)
#   * None = não alterar. `itens`, se informado, é a lista COMPLETA desejada (mínimo 1); o que ficar de fora tem o
#     `item_nota` apagado (RN06) e o total é recalculado. Participantes e produtos NUNCA são apagados aqui (RN05/RN06).
#   * Trocar vendedor/comprador = só trocar o id (por id existente ou por cadastro novo na mesma transação).
#   * Corrigir NOME, DOCUMENTO ou GTIN é outra operação (`update_participante`/`update_produto`, pelo desktop) e se
#     propaga sozinha a todas as notas: os triggers `trg_outbox_part_upd` e `trg_outbox_prod_upd` geram o evento de cada nota.
def update_nota_fiscal(id_nota: int, data_emissao: str | None = None, valor_total: float | None = None,
                       id_vendedor: int | None = None, id_comprador: int | None = None) -> bool:
    with _sessao() as sessao:
        return _atualizar(sessao, NotaFiscal, id_nota, {
            "data_emissao": _data(data_emissao), "valor_total": valor_total,
            "id_vendedor": id_vendedor, "id_comprador": id_comprador})


# [E2 T4.2 RN05] Apaga a nota e seus `item_nota` (cascata do relacionamento `NotaFiscal.itens`); participantes e produtos ficam.
# A regra "não excluir o último item" (RN03) vale para `delete_item_nota`, NÃO para esta função: a cascata usa
# `sessao.delete(nota)` e não passa por lá. Mantenha assim. Efeito no outbox: N linhas de item + 1 linha `nota.excluida`;
# `agrupar_por_nota` dá prioridade à exclusão quando ela é a última (CA08).
def delete_nota_fiscal(id_nota: int) -> bool:
    """Apaga os itens e depois a nota, na mesma transação."""
    with _sessao() as sessao:
        return _excluir(sessao, NotaFiscal, id_nota)


# [E2 T4.1 RN03 RN08 · ASSINATURA NOVA] Sem o parâmetro `valor_total` (REF-A: create_item_nota(id_nota, id_produto,
# quantidade, valor_unitario)). Calcule com `calcular_total_item` e chame `_recalcular_total` na mesma sessão.
# Isto também FECHA a lacuna conhecida do README ("None" virando o texto "None"): `calcular_total_item` recusa None/vazio com
# ErroRegra antes de gravar. Os 2 testes `xfail(strict=True)` de tests/test_persistencia.py passarão a FALHAR por
# "XPASS(strict)": é o sinal para REMOVER o `xfail` (ver o comentário lá).
def create_item_nota(id_nota: int, id_produto: int, quantidade: str, valor_unitario: str,
                     valor_total: float) -> None:
    with _sessao() as sessao:
        sessao.add(ItemNota(id_nota=id_nota, id_produto=id_produto, quantidade=str(quantidade),
                            valor_unitario=str(valor_unitario), valor_total=valor_total))


def read_item_nota(id_nota: int, id_produto: int) -> dict | None:
    with _sessao() as sessao:
        return _item(sessao.get(ItemNota, (id_nota, id_produto)))


# [E2 T4.4 RN28 · SEM REF-A] Acrescentar `id_produto=None` (igualdade exata, combina por E com `id_nota`). Itens de nota NÃO ganham
# ordenação (RN27: "Itens de nota não mudam"; confirmar se o botão de ordem entra, a proposta é não).
def read_itens_nota(id_nota: int | None = None, limit: int = 500, offset: int = 0) -> list[dict]:
    """id_nota=None devolve itens de todas as notas."""
    consulta = select(ItemNota).order_by(ItemNota.id_nota, ItemNota.id_produto).limit(limit).offset(offset)
    if id_nota is not None:
        consulta = consulta.where(ItemNota.id_nota == id_nota)
    with _sessao() as sessao:
        return [_item(i) for i in sessao.scalars(consulta)]


# [E2 T4.1 RN08] Sem `valor_total` no parâmetro. Quantidade/valor None = manter o atual; recalcule o total do item com os
# valores finais e depois o total da nota (REF-A: update_item_nota).
def update_item_nota(id_nota: int, id_produto: int, quantidade: str | None = None,
                     valor_unitario: str | None = None, valor_total: float | None = None) -> bool:
    with _sessao() as sessao:
        return _atualizar(sessao, ItemNota, (id_nota, id_produto), {
            "quantidade": _texto(quantidade), "valor_unitario": _texto(valor_unitario),
            "valor_total": valor_total})


# [E2 T4.2 RN03 RN06 CA04] Contar os itens da nota ANTES de apagar; se for o último, ErroRegra("Não é possível excluir o
# último item da nota. Exclua a nota inteira.", ("itens",)). Depois de apagar, recalcule o total da nota (REF-A).
def delete_item_nota(id_nota: int, id_produto: int) -> bool:
    with _sessao() as sessao:
        return _excluir(sessao, ItemNota, (id_nota, id_produto))
