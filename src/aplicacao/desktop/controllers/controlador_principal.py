"""Validação e operações dos cadastros do desktop."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from src.aplicacao.desktop.models.modelo_base import ErroDesktop, REPOSITORIOS, executar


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


# [E2 T3.1 T3.2 T3.3 T4.4 RN27 RN28 · MAPA DESTE ARQUIVO] REF-A tem: `leitura` (colunas só exibidas: totais calculados), `CAMPOS_ITEM_DA_NOTA`, `ler_itens`, `salvar_nota`, `itens_da_nota`.
# SEM REF-A (RN27/RN28): campo `ordens` em Cadastro, filtro de ID em quatro abas e o parâmetro `ordem` de `listar`.
# Campos novos de `Cadastro` (todos com padrão, para não quebrar os que já existem):
#     leitura: tuple[Campo, ...] = ()
#     ordens: tuple[tuple[str, str], ...] = ()      # (valor_para_o_ORM, rótulo_na_tela); a 1ª é a padrão. Vazio = aba sem ordenação (Itens de nota).
@dataclass(frozen=True)
class Cadastro:
    titulo: str
    campos: tuple[Campo, ...]
    filtros: tuple[Campo, ...]
    erro_integridade: str = "Os dados violam uma restrição do cadastro."


CADASTROS = {
    # [E2 T4.4 RN27 RN28 CA20 CA21 CA22 · SEM REF-A] Para CADA aba, acrescente:
    #   * um filtro "ID" (`Campo("id_participante", "ID", _id, opcional=True)` ao lado do filtro `busca`; em produto `id_produto`; em nota `id_nota` ao lado das duas datas;
    #     em itens de nota `id_produto` ao lado de `id_nota`). O `nome` do Campo é o NOME DO PARÂMETRO do ORM: `listar` repassa `**parametros`.
    #   * `ordens`: participante e produto = (("padrao","ID crescente"),("recentes","Mais recentes primeiro")); nota = (("padrao","Data crescente"),("data_recente","Data mais recente"),("id_recente","ID mais recente"));
    #     item_nota = () (sem ordenação).
    #   `_id` já recusa "abc", "0", "-3" e acima de 2**63-1 com a mensagem "informe um ID inteiro positivo válido": o `listar` devolve `ErroDesktop` e a janela o mostra
    #   sem trocar a lista (CA22). Não reimplemente essa validação na janela.
    "participante": Cadastro(
        "Participantes",
        (Campo("nome", "Nome"), Campo("documento", "Documento")),
        (Campo("busca", "Nome ou documento", opcional=True),),
    ),
    "produto": Cadastro(
        "Produtos",
        # [E2 T3.1 RN07] Tirar `opcional=True`: nome e unidade do produto passam a ser obrigatórios, só o GTIN é opcional. Mantenha a regra igual no ORM (`create_produto`).
        (Campo("nome_produto", "Nome do produto", opcional=True),
         Campo("gtin", "GTIN", opcional=True), Campo("unidade", "Unidade")),
        (Campo("busca", "Nome ou GTIN", opcional=True),),
    ),
    "nota_fiscal": Cadastro(
        "Notas fiscais",
        # [E2 T3.1 RN08 RN09] A nota NÃO tem mais "Valor total" para digitar: REF-A deixa só data, vendedor e comprador em `campos` e põe o total em `leitura=(Campo("valor_total",
        # "Valor total (calculado)", _numero),)`. O mesmo para o `valor_total` do item (`CADASTROS["item_nota"]`). A janela mostra as colunas de `leitura` na tabela, mas o editor não.
        # ARMADILHA: a coluna `valor_total` precisa continuar na tabela: `janela_principal.AbaCadastro` monta as colunas com `(*campos, *leitura)`.
        (Campo("data_emissao", "Emissão (AAAA-MM-DD)", _data), Campo("valor_total", "Valor total", _numero),
         Campo("id_vendedor", "ID do vendedor", _id), Campo("id_comprador", "ID do comprador", _id)),
        (Campo("data_inicial", "Data inicial (AAAA-MM-DD)", _data, opcional=True),
         Campo("data_final", "Data final (AAAA-MM-DD)", _data, opcional=True)),
        "Confira se os IDs do vendedor e do comprador correspondem a participantes cadastrados.",
    ),
    "item_nota": Cadastro(
        "Itens de nota",
        (Campo("id_nota", "ID da nota", _id), Campo("id_produto", "ID do produto", _id),
         Campo("quantidade", "Quantidade", _numero_em_texto),
         Campo("valor_unitario", "Valor unitário", _numero_em_texto), Campo("valor_total", "Valor total", _numero)),
        (Campo("id_nota", "ID da nota", _id, opcional=True),),
        "Confira os IDs da nota e do produto. Cada produto pode aparecer uma vez por nota.",
    ),
}


@dataclass(frozen=True)
class Pagina:
    registros: list[dict]
    tem_proxima: bool


class ControladorPrincipal:
    def __init__(self, tamanho_pagina: int = 100):
        self.tamanho_pagina = tamanho_pagina

    def campos_chave(self, entidade: str) -> tuple[str, ...]:
        return REPOSITORIOS[entidade].chave

    # [E2 T4.4 RN27] Nova assinatura: `listar(self, entidade, pagina=0, filtros=None, ordem=None)`. `ordem=None` = a 1ª de `cadastro.ordens` (a padrão; CA21: a aba abre como hoje).
    # Valide: se `ordem` não está entre os valores de `cadastro.ordens`, ErroDesktop. Repasse `ordem=<valor>` ao ORM SOMENTE se a aba tem `ordens` (item_nota não tem; o ORM
    # de itens não recebe `ordem`). A ordem vale ANTES da paginação: não ordene `registros` em Python, é o ORM que ordena e só depois aplica limit/offset.
    # A janela guarda a ordem escolhida e a repassa a cada troca de página e a cada filtro: página 2 deve continuar na ordem escolhida (RN27).
    def listar(self, entidade: str, pagina: int = 0, filtros: dict | None = None) -> Pagina:
        cadastro = CADASTROS[entidade]
        filtros = filtros or {}
        parametros = {campo.nome: campo.ler(filtros.get(campo.nome, "")) for campo in cadastro.filtros}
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

    def excluir(self, entidade: str, chave: tuple[int, ...]) -> None:
        excluiu = executar(
            REPOSITORIOS[entidade].excluir, *chave,
            erro_integridade="O registro está vinculado a outro cadastro. Remova o vínculo antes de excluí-lo.",
        )
        if not excluiu:
            raise ErroDesktop("O registro não está mais disponível. Atualize a lista e tente novamente.")
