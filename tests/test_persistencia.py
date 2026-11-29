"""
Integrante 6: Testes unitários com pytest validando conformidade das camadas orm.py e odm.py.
Execute com:  pytest      (na raiz do projeto; a parte do Elastic exige o container de pé)

NÃO há casos de teste prontos; escreva-os seguindo este roteiro. Os testes devem passar ANTES e
DEPOIS de o integrante 4 trocar SQL/queries por SQLAlchemy/elasticsearch-dsl: teste o CONTRATO
descrito no topo de orm.py e odm.py, não detalhes de implementação.

======================================================== PARTE 1 — orm.py (relacional)
PREPARAÇÃO
* NUNCA teste contra database/db_relacional (banco real com 15.000 notas).
* Fixture por teste: (1) `tmp_path` para um SQLite temporário; (2) executar tests/schema_teste.sql
  (sqlite3.executescript); (3) `monkeypatch.setattr(orm, "DB_PATH", caminho_temporario)`.
  (Para o Integrante 4: se o orm.py passar a usar o engine do models.py, o fixture deve apontar
  o engine para o temporário; combinem isso na hora.)
* Fixtures auxiliares: dois participantes, um produto, uma nota com 1-2 itens.

O QUE TESTAR (para participante, produto, nota_fiscal, item_nota)
  create_*   : devolve id (int) e o registro passa a existir; opcionais (produto.nome_produto/gtin) aceitam None;
               create_nota_fiscal grava nota + itens na mesma transação (falha num item -> nada é gravado).
  read_*     : dict com as colunas do modelo; id inexistente -> None.
  read_<plural>: vazio em banco vazio; limit/offset; ordenação; filtros (busca; data_inicial/data_final,
               incluindo data_inicial == data_final = um único dia).
  update_*   : altera só os campos informados; True se existe, False se não.
  delete_*   : True se apagou, False se não existia; depois read_* -> None.
  Conformidade com a modelagem:
    NOT NULL (participante sem nome/documento; produto sem unidade; nota sem data/valor; item sem
    quantidade/valor_unitario/valor_total) -> ErroIntegridade;
    FK (id_vendedor/id_comprador inexistentes; item com id_nota/id_produto inexistentes) -> ErroIntegridade;
    PK composta de item_nota duplicada -> ErroIntegridade;
    delete_participante de quem é vendedor/comprador, e delete_produto usado em item -> ErroIntegridade;
    delete_nota_fiscal apaga também os itens (1:N), atomicamente;
    N:N: produto em várias notas e nota com vários produtos;
    quantidade e valor_unitario voltam como str; valor_total como float;
    read_nota_fiscal_completa traz vendedor, comprador e itens com dados do produto.

======================================================== PARTE 2 — odm.py (Elasticsearch)
PREPARAÇÃO
* NUNCA teste no índice real (config.ES_INDEX): o integrador o apaga. Fixture:
    monkeypatch.setattr(config, "ES_INDEX", "notas_fiscais_teste");
    odm.recriar_indice() antes; es.indices.delete(index=..., ignore_unavailable=True) depois;
    limpe odm._indices_verificados.
* Pule se o Elastic estiver fora do ar:
    pytestmark = pytest.mark.skipif(not odm.get_client().ping(), reason="Elastic fora do ar")
* Use refresh=True nas escritas para a leitura seguinte enxergar o dado.
* Helper nota_exemplo(**sobrescritas): dict válido (data_emissao 'AAAA-MM-DD', valor_total,
  vendedor/comprador com nome e documento, itens com nome_produto, gtin, unidade, quantidade,
  valor_unitario, valor_total).

O QUE TESTAR
  validar_nota : ValueError se faltar data_emissao/valor_total/vendedor/comprador; vendedor sem
                 nome ou documento (estrito=True); itens que não é lista.
  create_nota_doc : id_nota=10 -> _id "10"; recriar com o mesmo id_nota SOBRESCREVE (count continua 1);
                 sem id_nota -> _id gerado, id_nota None, origem "elastico".
  create_notas_doc_em_lote : grava N documentos; rodar duas vezes não duplica.
  Mapping strict : campo desconhecido é rejeitado (elasticsearch.BadRequestError); data fora de
                 yyyy-MM-dd rejeitada; itens é nested (nome_produto A e gtin B só casam no MESMO item).
  read_nota_doc: dict com "_id"; inexistente -> None.
  read_notas_doc / count_notas_doc : limit/offset; ordem por data_emissao desc; filtros texto
                 (nome, documento com/sem máscara, nome de produto), data_inicial/data_final, origem.
  update_nota_doc : atualização parcial sem perder o resto; 'itens' substitui a lista; inexistente -> False.
  delete_nota_doc : True e depois read_nota_doc -> None; segundo delete -> False.
  Sem acento   : "jose" encontra "José" (valida o analyzer).
  Integrador   : com um SQLite de teste, sincronizar_relacional_para_elastic -> count == notas do
                 relacional; duas execuções não duplicam; dados antigos do Elastic somem;
                 normalizar_nota(doc, desativar_normalizacao=True) devolve o doc inalterado.
"""
