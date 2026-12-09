"""
CONFIGURAÇÃO DA BUSCA (Integrante 8) — lugar para adicionar/retirar colunas pesquisadas.

Cada item de COLUNAS_BUSCA descreve uma coluna de texto curto pesquisável:
  coluna     : nome da coluna no banco relacional (identificador que vai e volta do navegador)
  rotulo     : texto mostrado ao usuário
  tipo       : "id"     -> id numérico exato (resultado "<id> : <nome>")
               "texto"  -> nomes (busca fuzzy; ignora acento e caixa)
               "codigo" -> documento/GTIN (compara só os dígitos; só é buscada se o termo
                           digitado parece numérico)
  campos_es  : caminho(s) do campo no documento do Elastic
               (participante aparece como vendedor.* e comprador.*)

Para ADICIONAR uma coluna: o campo precisa existir no mapping (src/persistencia/odm.py) com os
mesmos subcampos de _campo_texto() (.keyword/.ngram) ou _campo_codigo() (.digitos/.ngram);
depois acrescente um item abaixo. Para RETIRAR: apague o item.
"""

COLUNAS_BUSCA = [
    {"coluna": "nome", "rotulo": "Nome (participante)", "tipo": "texto",
     "campos_es": ["vendedor.nome", "comprador.nome"]},
    {"coluna": "documento", "rotulo": "Documento (participante)", "tipo": "codigo",
     "campos_es": ["vendedor.documento", "comprador.documento"]},
    {"coluna": "nome_produto", "rotulo": "Nome do produto", "tipo": "texto",
     "campos_es": ["itens.nome_produto"]},
    {"coluna": "gtin", "rotulo": "GTIN (produto)", "tipo": "codigo",
     "campos_es": ["itens.gtin"]},
    # tipo "id": só são buscadas se o termo tiver APENAS dígitos; busca exata do id.
    {"coluna": "id_participante", "rotulo": "Id do participante", "tipo": "id",
     "campos_es": ["vendedor.id_participante", "comprador.id_participante"],
     "campos_nome": ["vendedor.nome", "comprador.nome"]},
    {"coluna": "id_produto", "rotulo": "Id do produto", "tipo": "id",
     "campos_es": ["itens.id_produto"], "campos_nome": ["itens.nome_produto"]},
]

# Prefixos de campos "nested" no mapping (exigem query/aggregation nested).
CAMINHOS_NESTED = ["itens"]

MIN_SCORE = 60            # score mínimo do rapidfuzz (0-100) para um valor virar candidato
LIMITE_POR_COLUNA = 30    # máximo de candidatos exibidos por coluna
TAMANHO_AGREGACAO = 1000  # valores distintos que o Elastic devolve por campo antes do rapidfuzz
