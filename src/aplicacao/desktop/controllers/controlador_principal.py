"""Validação e operações dos cadastros do desktop."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from src.aplicacao.desktop.models.modelo_base import ErroDesktop, REPOSITORIOS, executar
from src.persistencia import orm


def _id(texto: str) -> int:
    if texto.isdecimal():
        valor = int(texto)
        if 0 < valor <= 2**63 - 1:
            return valor
    raise ValueError("informe um ID inteiro positivo válido")


def _data(texto: str) -> str:
    try:
        if date.fromisoformat(texto).isoformat() == texto:
            return texto
    except ValueError:
        pass
    raise ValueError("informe uma data válida no formato AAAA-MM-DD")


def _numero(texto: str) -> float:
    if re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", texto):
        valor = float(texto.replace(",", "."))
        if math.isfinite(valor):
            return valor
    raise ValueError("informe um número com ponto ou vírgula decimal, sem separador de milhar")


def _numero_em_texto(texto: str) -> str:
    _numero(texto)
    return texto.replace(",", ".")


@dataclass(frozen=True)
class Campo:
    nome: str
    rotulo: str
    converter: Callable[[str], object] = str
    opcional: bool = False

    def ler(self, texto: str):
        texto = texto.strip()
        if not texto:
            if self.opcional:
                return None
            raise ErroDesktop(f"Preencha o campo {self.rotulo}.")
        try:
            return self.converter(texto)
        except ValueError as erro:
            raise ErroDesktop(f"{self.rotulo} — {erro}.") from erro


@dataclass(frozen=True)
class Cadastro:
    titulo: str
    campos: tuple[Campo, ...]
    filtros: tuple[Campo, ...]
    erro_integridade: str = "Os dados violam uma restrição do cadastro."
    leitura: tuple[Campo, ...] = ()      # colunas só exibidas (ex.: totais calculados)
    ordens: tuple[tuple[str, str], ...] = ()   # (chave, rótulo); a primeira é a padrão. Vazio = sem botão


ORDENS_CADASTRO = (("padrao", "mais antigos primeiro (ID crescente)"),
                   ("recentes", "mais recentes primeiro (ID decrescente)"))
ORDENS_NOTA = (("padrao", "padrão (data e ID crescentes)"),
               ("data_recente", "data mais recente"),
               ("id_recente", "ID mais recente"))


CADASTROS = {
    "participante": Cadastro(
        "Participantes",
        (Campo("nome", "Nome"), Campo("documento", "Documento")),
        (Campo("busca", "Nome ou documento", opcional=True),
         Campo("id_participante", "ID", _id, opcional=True)),
        ordens=ORDENS_CADASTRO,
    ),
    "produto": Cadastro(
        "Produtos",
        (Campo("nome_produto", "Nome do produto"),
         Campo("gtin", "GTIN", opcional=True), Campo("unidade", "Unidade")),
        (Campo("busca", "Nome ou GTIN", opcional=True),
         Campo("id_produto", "ID", _id, opcional=True)),
        ordens=ORDENS_CADASTRO,
    ),
    "nota_fiscal": Cadastro(
        "Notas fiscais",
        (Campo("data_emissao", "Emissão (AAAA-MM-DD)", _data),
         Campo("id_vendedor", "ID do vendedor", _id), Campo("id_comprador", "ID do comprador", _id)),
        (Campo("data_inicial", "Data inicial (AAAA-MM-DD)", _data, opcional=True),
         Campo("data_final", "Data final (AAAA-MM-DD)", _data, opcional=True),
         Campo("id_nota", "ID", _id, opcional=True)),
        "Confira se os IDs do vendedor e do comprador correspondem a participantes cadastrados.",
        (Campo("valor_total", "Valor total (calculado)", _numero),),
        ordens=ORDENS_NOTA,
    ),
    "item_nota": Cadastro(
        "Itens de nota",
        (Campo("id_nota", "ID da nota", _id), Campo("id_produto", "ID do produto", _id),
         Campo("quantidade", "Quantidade", _numero_em_texto),
         Campo("valor_unitario", "Valor unitário", _numero_em_texto)),
        (Campo("id_nota", "ID da nota", _id, opcional=True),
         Campo("id_produto", "ID do produto", _id, opcional=True)),
        "Confira os IDs da nota e do produto. Cada produto pode aparecer uma vez por nota.",
        (Campo("valor_total", "Valor total (calculado)", _numero),),
    ),
}


CAMPOS_ITEM_DA_NOTA = (Campo("id_produto", "ID do produto", _id),
                       Campo("quantidade", "Quantidade", _numero_em_texto),
                       Campo("valor_unitario", "Valor unitário", _numero_em_texto))


@dataclass(frozen=True)
class Pagina:
    registros: list[dict]
    tem_proxima: bool


class ControladorPrincipal:
    def __init__(self, tamanho_pagina: int = 100):
        self.tamanho_pagina = tamanho_pagina

    def campos_chave(self, entidade: str) -> tuple[str, ...]:
        return REPOSITORIOS[entidade].chave

    def ordem_padrao(self, entidade: str) -> str | None:
        ordens = CADASTROS[entidade].ordens
        return ordens[0][0] if ordens else None

    def listar(self, entidade: str, pagina: int = 0, filtros: dict | None = None,
               ordem: str | None = None) -> Pagina:
        cadastro = CADASTROS[entidade]
        filtros = filtros or {}
        parametros = {campo.nome: campo.ler(filtros.get(campo.nome, "")) for campo in cadastro.filtros}
        if cadastro.ordens:
            ordem = ordem or cadastro.ordens[0][0]
            if ordem not in {chave for chave, _ in cadastro.ordens}:
                raise ErroDesktop("Ordem de exibição inválida.")
            parametros["ordem"] = ordem
        inicio = parametros.get("data_inicial")
        fim = parametros.get("data_final")
        if inicio and fim and inicio > fim:
            raise ErroDesktop("A data final deve ser igual ou posterior à data inicial.")
        registros = executar(
            REPOSITORIOS[entidade].listar,
            limit=self.tamanho_pagina + 1,
            offset=pagina * self.tamanho_pagina,
            **parametros,
        )
        return Pagina(registros[:self.tamanho_pagina], len(registros) > self.tamanho_pagina)

    def obter(self, entidade: str, chave: tuple[int, ...]) -> dict | None:
        return executar(REPOSITORIOS[entidade].obter, *chave)

    def salvar(self, entidade: str, dados: dict[str, str], chave: tuple[int, ...] | None = None) -> tuple[int, ...]:
        cadastro = CADASTROS[entidade]
        repositorio = REPOSITORIOS[entidade]
        if chave is None:
            valores = {campo.nome: campo.ler(dados.get(campo.nome, "")) for campo in cadastro.campos}
            novo_id = executar(repositorio.criar, erro_integridade=cadastro.erro_integridade, **valores)
            if novo_id is not None:
                return (novo_id,)
            return tuple(valores[campo] for campo in repositorio.chave)

        alteracoes = {}
        for campo in cadastro.campos:
            if campo.nome in dados and campo.nome not in repositorio.chave:
                valor = campo.ler(dados[campo.nome])
                # O contrato do ORM usa None para manter o valor atual.
                alteracoes[campo.nome] = "" if valor is None else valor
        if not executar(repositorio.atualizar, *chave, erro_integridade=cadastro.erro_integridade, **alteracoes):
            raise ErroDesktop("O registro não está mais disponível. Atualize a lista e tente novamente.")
        return chave

    def ler_itens(self, linhas: list[dict[str, str]]) -> list[dict]:
        """Valida as linhas de item digitadas (texto) e devolve os itens para o ORM."""
        itens = []
        for posicao, linha in enumerate(linhas, start=1):
            try:
                itens.append({campo.nome: campo.ler(linha.get(campo.nome, "")) for campo in CAMPOS_ITEM_DA_NOTA})
            except ErroDesktop as erro:
                raise ErroDesktop(f"Item {posicao}: {erro}") from erro
        if not itens:
            raise ErroDesktop("A nota precisa de pelo menos um item.")
        return itens

    def salvar_nota(self, dados: dict[str, str], linhas_itens: list[dict[str, str]],
                    chave: tuple[int, ...] | None = None) -> tuple[int, ...]:
        """Cria ou altera a nota COM os itens, em uma transação."""
        cadastro = CADASTROS["nota_fiscal"]
        valores = {campo.nome: campo.ler(dados.get(campo.nome, "")) for campo in cadastro.campos}
        itens = self.ler_itens(linhas_itens)
        argumentos = dict(data_emissao=valores["data_emissao"], id_vendedor=valores["id_vendedor"],
                          id_comprador=valores["id_comprador"], itens=itens)
        if chave is None:
            return (executar(orm.create_nota_fiscal, erro_integridade=cadastro.erro_integridade, **argumentos),)
        if not executar(orm.update_nota_fiscal, *chave, erro_integridade=cadastro.erro_integridade, **argumentos):
            raise ErroDesktop("O registro não está mais disponível. Atualize a lista e tente novamente.")
        return chave

    def itens_da_nota(self, id_nota: int) -> list[dict]:
        return executar(orm.read_itens_nota, id_nota, limit=10_000)

    def excluir(self, entidade: str, chave: tuple[int, ...]) -> None:
        excluiu = executar(
            REPOSITORIOS[entidade].excluir, *chave,
            erro_integridade="O registro está vinculado a outro cadastro. Remova o vínculo antes de excluí-lo.",
        )
        if not excluiu:
            raise ErroDesktop("O registro não está mais disponível. Atualize a lista e tente novamente.")
