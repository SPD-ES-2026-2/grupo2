"""
Testes da integração contínua (integrante 7): outbox, estados, publicador/coordenador, consumidor,
DLQ/falhas, reconciliação e `--forcar`. NÃO precisam de Docker: usam um Elasticsearch simulado
(FakeES, com versionamento externo e indisponibilidade) e o TestRabbitBroker do FastStream.
Rodar:  pytest tests/test_integracao.py -v

Contrato: o SQLite é a única origem de escrita; o Elastic só recebe documentos pelo canal
assíncrono, sem normalização; com a integração fora do ar ele é somente leitura.
"""
import asyncio
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from pathlib import Path

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig, ObjectApiResponse
from elasticsearch import ApiError, BadRequestError, ConflictError, NotFoundError
from elasticsearch import ConnectionError as ESConnectionError
from faststream.rabbit import TestRabbitBroker

from src import config
from src.integracao import config_mensageria as cm
from src.integracao import carga_massa, consumidor, controle, integrador, outbox, publicador
from src.integracao.eventos import EventoNota, TipoEvento
from src.persistencia import odm

SCHEMA = Path(__file__).with_name("schema_teste.sql")


# ---------------------------------------------------------------------------
# Dublês
# ---------------------------------------------------------------------------
def _erro(cls, status):
    meta = ApiResponseMeta(status=status, http_version="1.1", headers=HttpHeaders(),
                           duration=0.0, node=NodeConfig("http", "localhost", 9200))
    return cls("erro simulado", meta, {})


class _Indices:
    def __init__(self, es):
        self.es = es

    def exists(self, index):
        return self.es.indice_existe

    def create(self, index, **_):
        self.es.indice_existe = True

    def delete(self, index, **_):
        self.es.indice_existe = False
        self.es.meta = {}
        self.es.docs.clear()

    def refresh(self, index):
        pass

    def get_settings(self, index):
        return {index: {"settings": {"index": dict(self.es.settings)}}}

    def put_settings(self, index, settings=None, **_):
        self.es.historico_settings.append(dict(settings["index"]))
        for chave, valor in settings["index"].items():
            if valor is None:
                self.es.settings.pop(chave, None)
            else:
                self.es.settings[chave] = valor

    def get_mapping(self, index):
        return {index: {"mappings": {"_meta": dict(self.es.meta)}}}

    def put_mapping(self, index, meta=None, **_):
        self.es.meta = dict(meta or {})


class FakeES:
    """Mínimo do cliente Elasticsearch, com versionamento externo e 'fora do ar'."""

    def __init__(self):
        self.docs: dict[str, tuple[int, dict]] = {}
        self.tumulos: dict[str, int] = {}
        self.fora_do_ar = 0           # quantas chamadas seguintes falham com ConnectionError
        self.indice_existe = True
        self.meta: dict = {}
        self.settings: dict = {}              # settings do índice (refresh_interval, réplicas)
        self.historico_settings: list[dict] = []
        self.rejeitar: set[str] = set()       # ids que o bulk recusa (ex.: mapping), como status 400
        self.lotes_bulk: list[int] = []       # tamanho de cada bulk recebido
        self.indices = _Indices(self)

    def options(self, **_):
        return self

    def ping(self):
        return self.fora_do_ar == 0

    def _checar(self):
        if self.fora_do_ar > 0:
            self.fora_do_ar -= 1
            raise ESConnectionError("Elastic indisponível")

    def index(self, index, document, id=None, version=None, version_type=None):
        self._checar()
        id = str(id) if id is not None else uuid.uuid4().hex
        if version_type == "external":
            atual = self.docs[id][0] if id in self.docs else self.tumulos.get(id, 0)
            if version <= atual:
                raise _erro(ConflictError, 409)
        else:
            version = (self.docs[id][0] + 1) if id in self.docs else 1
        self.docs[id] = (version, dict(document))
        return {"result": "created"}

    def delete(self, index, id, version=None, version_type=None):
        self._checar()
        id = str(id)
        atual = self.docs[id][0] if id in self.docs else self.tumulos.get(id, 0)
        if version_type == "external" and version <= atual:
            raise _erro(ConflictError, 409)
        if id not in self.docs:
            raise _erro(NotFoundError, 404)
        del self.docs[id]
        self.tumulos[id] = version or atual + 1

    def count(self, index):
        return {"count": len(self.docs)}

    def scan(self, es=None):
        return [{"_id": i, "_source": dict(d)} for i, (_, d) in list(self.docs.items())]


def _bulk_falso(fake, acoes):
    """Aplica as ações de um bulk no FakeES (versão externa; 409 = conflito; ids em `rejeitar` = erro)."""
    fake._checar()
    fake.lotes_bulk.append(len(acoes))
    gravados, conflitos, rejeitados = 0, 0, []
    for a in acoes:
        assert a["version_type"] == "external" and a["_op_type"] == "index"
        if a["_id"] in fake.rejeitar:
            rejeitados.append(int(a["_id"]))
            continue
        try:
            fake.index(a["_index"], a["_source"], id=a["_id"], version=a["version"], version_type="external")
            gravados += 1
        except ConflictError:
            conflitos += 1
    return gravados, conflitos, rejeitados


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def db(tmp_path, monkeypatch):
    caminho = tmp_path / "teste.db"
    with closing(sqlite3.connect(caminho)) as conn:
        conn.executescript(SCHEMA.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO participante (nome, documento) VALUES ('ACME LTDA', '12.345.678/0001-90')")
        conn.execute("INSERT INTO participante (nome, documento) VALUES ('MARIA', '123.456.789-09')")
        conn.execute("INSERT INTO produto (nome_produto, gtin, unidade) VALUES ('Dipirona Sódica', '5026492438935', 'CX')")
        conn.commit()
    monkeypatch.setattr(config, "DB_RELACIONAL_PATH", caminho)    # o consumidor grava o resultado aqui
    controle.preparar_banco(caminho)     # outbox + tabelas de controle (sem os triggers nada vai ao outbox)
    return caminho


@pytest.fixture
def es(monkeypatch):
    fake = FakeES()
    monkeypatch.setattr(config, "ES_INDEX", "notas_teste")
    monkeypatch.setattr(odm, "get_client", lambda: fake)
    monkeypatch.setattr(integrador, "_ler_documentos_elastic", lambda _es: fake.scan())
    monkeypatch.setattr(consumidor, "_vistos", consumidor.EventosVistos())
    monkeypatch.setattr(consumidor, "_indice_ok", set())
    monkeypatch.setattr(cm, "ESPERA_INICIAL_S", 0)
    monkeypatch.setattr(carga_massa, "enviar_lote", lambda _es, acoes: _bulk_falso(fake, acoes))

    async def sem_purge(_broker):
        pass

    monkeypatch.setattr(publicador, "_limpar_filas", sem_purge)
    return fake


def sql(db, comando, params=()):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            cur = conn.execute(comando, params)
        return cur.lastrowid


def criar_nota(db, valor=500.0):
    id_nota = sql(db, "INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador) "
                      "VALUES ('2026-12-03', ?, 1, 2)", (valor,))
    sql(db, "INSERT INTO item_nota VALUES (?, 1, '2', '250.00', ?)", (id_nota, valor))
    return id_nota


def contar(db, tabela):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def situacao_nota(db, id_nota):
    with closing(outbox.conectar(db)) as conn:
        return outbox.situacao_da_nota(conn, id_nota)


def sinais(db, rabbit=True, publicador_vivo=True, consumidor_vivo=True):
    if publicador_vivo:
        controle.registrar_sinal("publicador", rabbit, db_path=db)
    if consumidor_vivo:
        controle.registrar_sinal("consumidor", rabbit, db_path=db)


def publicar_e_consumir(db):
    """Publicador -> (TestRabbitBroker) -> consumidor. Devolve quantos eventos foram publicados."""
    async def rodar():
        async with TestRabbitBroker(consumidor.broker):
            return await publicador.publicar_pendentes(consumidor.broker, db)
    return asyncio.run(rodar())


def passo(db, es_falso):
    """Um ciclo do coordenador com o broker de teste."""
    async def rodar():
        async with TestRabbitBroker(consumidor.broker):
            return await publicador.Coordenador(db, es_falso).passo(consumidor.broker)
    return asyncio.run(rodar())


def evento(tipo=TipoEvento.CRIADA, id_nota=1, versao=1, **payload):
    doc = {"id_nota": id_nota, "data_emissao": "2026-12-03", "valor_total": 10.0,
           "vendedor": {"id_participante": 1, "nome": "ACME", "documento": "12.345.678/0001-90"},
           "comprador": {"id_participante": 2, "nome": "MARIA", "documento": "123.456.789-09"},
           "itens": []}
    doc.update(payload)
    return EventoNota(event_type=tipo, aggregate_id=id_nota, version=versao,
                      payload=None if tipo is TipoEvento.EXCLUIDA else doc)


# ---------------------------------------------------------------------------
# Outbox
# ---------------------------------------------------------------------------
def test_triggers_registram_a_escrita_e_o_evento_agrupa_por_nota(db):
    id_nota = criar_nota(db)
    with closing(outbox.conectar(db)) as conn:
        linhas = outbox.buscar_pendentes(conn)
        assert len(linhas) >= 2                                   # nota + item
        grupos = outbox.agrupar_por_nota(linhas)
    assert len(grupos) == 1 and grupos[0]["aggregate_id"] == id_nota
    assert grupos[0]["event_type"] == "nota.criada"
    assert grupos[0]["versao"] == max(grupos[0]["ids"])           # versão externa = id da última linha


def test_exclusao_prevalece_no_grupo(db):
    id_nota = criar_nota(db)
    sql(db, "DELETE FROM item_nota WHERE id_nota = ?", (id_nota,))
    sql(db, "DELETE FROM nota_fiscal WHERE id_nota = ?", (id_nota,))
    with closing(outbox.conectar(db)) as conn:
        grupos = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))
    assert [g["event_type"] for g in grupos] == ["nota.excluida"]


def test_alterar_participante_atualiza_todas_as_notas_dele(db):
    a, b = criar_nota(db), criar_nota(db)
    with closing(outbox.conectar(db)) as conn, conn:
        conn.execute("UPDATE outbox_evento SET aplicado_em = datetime('now')")
    sql(db, "UPDATE participante SET nome = 'ACME S.A.' WHERE id_participante = 1")
    with closing(outbox.conectar(db)) as conn:
        grupos = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))
    assert sorted(g["aggregate_id"] for g in grupos) == [a, b]


# ---------------------------------------------------------------------------
# Canal assíncrono: SQLite -> RabbitMQ -> Elasticsearch, sem normalização
# ---------------------------------------------------------------------------
def test_nota_criada_chega_ao_elastic_como_esta_no_sqlite(db, es):
    id_nota = criar_nota(db)
    assert publicar_e_consumir(db) == 1
    versao, doc = es.docs[str(id_nota)]
    assert doc == integrador.montar_documentos(db)[0]
    assert doc["vendedor"]["documento"] == "12.345.678/0001-90"          # sem normalização
    assert "origem" not in doc and "tipo_pessoa" not in doc["vendedor"]
    assert situacao_nota(db, id_nota) == "sincronizada"


def test_atualizacao_e_exclusao_seguem_o_mesmo_canal(db, es):
    id_nota = criar_nota(db)
    publicar_e_consumir(db)
    sql(db, "UPDATE item_nota SET quantidade = '4', valor_total = 1000.0 WHERE id_nota = ?", (id_nota,))
    sql(db, "UPDATE nota_fiscal SET valor_total = 1000.0 WHERE id_nota = ?", (id_nota,))
    assert situacao_nota(db, id_nota) == "pendente"
    publicar_e_consumir(db)
    assert es.docs[str(id_nota)][1]["valor_total"] == 1000.0
    sql(db, "DELETE FROM item_nota WHERE id_nota = ?", (id_nota,))
    sql(db, "DELETE FROM nota_fiscal WHERE id_nota = ?", (id_nota,))
    publicar_e_consumir(db)
    assert str(id_nota) not in es.docs and situacao_nota(db, id_nota) == "sincronizada"


def test_varias_escritas_da_mesma_nota_viram_um_evento(db, es):
    criar_nota(db)
    assert publicar_e_consumir(db) == 1
    assert publicar_e_consumir(db) == 0                                    # nada pendente


def test_evento_duplicado_e_ignorado(es):
    ev = evento()
    assert consumidor.aplicar_evento(ev, es) == "indexado"
    assert consumidor.aplicar_evento(ev, es) == "duplicado"
    assert len(es.docs) == 1


def test_evento_antigo_nao_sobrescreve_versao_mais_nova(es):
    consumidor.aplicar_evento(evento(versao=5, valor_total=50.0), es)
    assert consumidor.aplicar_evento(evento(versao=3, valor_total=30.0), es) == "ignorado_versao_antiga"
    assert es.docs["1"][1]["valor_total"] == 50.0


def test_exclusao_antiga_nao_apaga_nota_recriada_e_exclusao_repetida_e_inofensiva(es):
    consumidor.aplicar_evento(evento(versao=5), es)
    assert consumidor.aplicar_evento(evento(TipoEvento.EXCLUIDA, versao=2), es) == "ignorado_versao_antiga"
    assert "1" in es.docs
    assert consumidor.aplicar_evento(evento(TipoEvento.EXCLUIDA, versao=6), es) == "removido"
    assert consumidor.aplicar_evento(evento(TipoEvento.EXCLUIDA, versao=7), es) == "ja_removido"


def test_documento_sem_campos_obrigatorios_e_rejeitado_pelo_modelo():
    with pytest.raises(ValueError):
        EventoNota(event_type=TipoEvento.CRIADA, aggregate_id=1, version=1, payload={"id_nota": 1})
    with pytest.raises(ValueError):
        EventoNota(event_type=TipoEvento.ATUALIZADA, aggregate_id=1, version=1, payload=None)


# ---------------------------------------------------------------------------
# Falhas, retentativas e DLQ
# ---------------------------------------------------------------------------
def test_erro_transitorio_e_tentado_de_novo_ate_funcionar(es):
    es.fora_do_ar = 2
    dormidas = []

    async def dormir(s):
        dormidas.append(s)

    assert asyncio.run(consumidor.processar_com_retentativas(evento(), es, dormir)) == "indexado"
    assert len(dormidas) == 2 and "1" in es.docs


def test_erro_transitorio_persistente_esgota_as_tentativas(es):
    es.fora_do_ar = 99

    async def dormir(_):
        pass

    with pytest.raises(ESConnectionError):
        asyncio.run(consumidor.processar_com_retentativas(evento(), es, dormir))


def test_erro_permanente_nao_e_tentado_de_novo(monkeypatch):
    chamadas = []

    def aplicar(ev, es=None):
        chamadas.append(1)
        raise _erro(BadRequestError, 400)

    monkeypatch.setattr(consumidor, "aplicar_evento", aplicar)
    with pytest.raises(BadRequestError):
        asyncio.run(consumidor.processar_com_retentativas(evento(), None))
    assert len(chamadas) == 1
    assert consumidor.erro_transitorio(_erro(ApiError, 503)) and not consumidor.erro_transitorio(_erro(BadRequestError, 400))


def test_falha_definitiva_marca_a_nota_com_falha_e_aparece_na_listagem(db, es, monkeypatch):
    id_nota = criar_nota(db)

    def aplicar(ev, es=None):
        raise _erro(BadRequestError, 400)

    monkeypatch.setattr(consumidor, "aplicar_evento", aplicar)
    with pytest.raises(BadRequestError):
        asyncio.run(consumidor.tratar_evento(
            publicador.montar_evento(outbox.conectar(db), outbox.agrupar_por_nota(
                outbox.buscar_pendentes(outbox.conectar(db)))[0])))
    assert situacao_nota(db, id_nota) == "falha"
    with closing(outbox.conectar(db)) as conn:
        falhas = outbox.listar_falhas(conn)
    assert [f["id_nota"] for f in falhas] == [id_nota] and "BadRequestError" in falhas[0]["erro"]


def test_reenviar_falhas_republica_do_sqlite(db, es, monkeypatch):
    id_nota = criar_nota(db)
    with closing(outbox.conectar(db)) as conn:
        outbox.marcar_falha(conn, id_nota, 10**6, "boom")
    assert situacao_nota(db, id_nota) == "falha"
    controle.reenviar_falhas(db)
    sinais(db)
    passo(db, es)
    assert str(id_nota) in es.docs and situacao_nota(db, id_nota) == "sincronizada"


def test_mensagem_da_versao_anterior_nao_sobrescreve_o_indice(db, es):
    id_nota = criar_nota(db)
    with closing(outbox.conectar(db)) as conn:
        grupo = outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))[0]
        atual = publicador.montar_evento(conn, grupo)
    legado = atual.model_copy(update={"version": grupo["criado_em_ms"]})

    asyncio.run(consumidor.tratar_evento(legado))
    assert es.docs == {}
    assert situacao_nota(db, id_nota) == "pendente"
    assert publicar_e_consumir(db) == 1
    assert es.docs[str(id_nota)][0] == atual.version


# ---------------------------------------------------------------------------
# Estados da integração
# ---------------------------------------------------------------------------
def test_estado_falha_sem_sinais_dos_processos(db, es):
    s = controle.situacao(db, es)
    assert s["estado"] == "falha" and not s["pode_escrever"]
    assert s["componentes"]["sqlite"] and s["componentes"]["elasticsearch"]
    assert not s["componentes"]["publicador"] and not s["componentes"]["consumidor"]


def test_estado_falha_quando_o_rabbitmq_cai_ou_o_elastic_cai(db, es):
    sinais(db, rabbit=False)
    assert controle.situacao(db, es)["estado"] == "falha"
    sinais(db)
    es.fora_do_ar = 1
    assert controle.situacao(db, es)["estado"] == "falha"


def test_estado_sincronizando_e_ativa(db, es):
    sinais(db)
    assert controle.situacao(db, es)["estado"] == "sincronizando"
    controle.gravar("consistente", 1, db)
    s = controle.situacao(db, es)
    assert s["estado"] == "ativa" and s["pode_escrever"]


def test_estado_desativada_mesmo_com_tudo_no_ar(db, es):
    sinais(db)
    controle.gravar("consistente", 1, db)
    controle.desativar(db)
    s = controle.situacao(db, es)
    assert s["estado"] == "desativada" and not s["pode_escrever"]
    assert not controle.consistente(db)


def test_sinal_vencido_conta_como_processo_fora_do_ar(db, es, monkeypatch):
    sinais(db)
    monkeypatch.setattr(controle, "VALIDADE_SINAL_S", -1)
    assert not controle.componentes(db, es)["consumidor"]


def test_ativar_exige_nova_sincronizacao(db):
    controle.desativar(db)
    controle.ativar(db)
    assert controle.ativada(db) and not controle.consistente(db)
    assert controle.ler("resincronizar", db_path=db) == "1"


def test_estado_fica_gravado_no_banco(db):
    controle.desativar(db)
    assert controle.ler("ativada", db_path=db) == "0"
    assert not controle.ativada(db)


def test_preparar_banco_e_idempotente_e_recusa_caminho_inexistente(db):
    banco_id = controle.ler("banco_id", db_path=db)
    controle.preparar_banco(db)
    assert controle.ler("banco_id", db_path=db) == banco_id
    with pytest.raises(FileNotFoundError):
        controle.preparar_banco(db.with_name("inexistente.db"))


# ---------------------------------------------------------------------------
# Coordenador
# ---------------------------------------------------------------------------
def test_integracao_desativada_nao_publica_e_acumula_no_outbox(db, es):
    criar_nota(db)
    sinais(db)
    controle.desativar(db)
    assert passo(db, es) == 0
    assert es.docs == {}
    with closing(outbox.conectar(db)) as conn:
        assert outbox.contar_pendentes(conn) == 1


def test_componente_fora_do_ar_nao_publica_e_derruba_a_consistencia(db, es):
    criar_nota(db)
    sinais(db, consumidor_vivo=False)
    controle.gravar("consistente", 1, db)
    assert passo(db, es) == 0 and not controle.consistente(db) and es.docs == {}


def test_passo_sincroniza_publica_e_marca_consistente(db, es):
    id_nota = criar_nota(db)
    sinais(db)
    assert not controle.consistente(db)
    passo(db, es)
    assert str(id_nota) in es.docs and controle.consistente(db)
    assert controle.situacao(db, es)["estado"] == "ativa"


def test_reativar_depois_de_desativar_envia_o_que_ficou_acumulado(db, es):
    sinais(db)
    passo(db, es)
    controle.desativar(db)
    id_nota = criar_nota(db)                           # o desktop continua gravando no SQLite
    passo(db, es)
    assert es.docs == {}
    controle.ativar(db)
    passo(db, es)
    assert str(id_nota) in es.docs and controle.consistente(db)


def test_indice_de_outro_banco_e_recriado(db, es):
    es.docs["99"] = (1, {"id_nota": 99})
    es.meta = {"banco_id": "outro"}
    assert integrador.preparar_indice(db, es) is True
    assert es.docs == {} and es.meta["banco_id"] == controle.ler("banco_id", db_path=db)
    assert integrador.preparar_indice(db, es) is False


# ---------------------------------------------------------------------------
# Reconciliação: o SQLite sempre prevalece
# ---------------------------------------------------------------------------
def test_reconciliar_enfileira_faltando_sobrando_e_divergentes(db, es):
    a, b, c = criar_nota(db), criar_nota(db), criar_nota(db)
    docs = {d["id_nota"]: d for d in integrador.montar_documentos(db)}
    es.docs[str(b)] = (1, {**docs[b], "valor_total": 1.0})              # divergente
    es.docs[str(c)] = (1, docs[c])                                       # igual
    es.docs["777"] = (1, {"id_nota": 777})                               # sobrando
    with closing(outbox.conectar(db)) as conn, conn:
        conn.execute("UPDATE outbox_evento SET aplicado_em = datetime('now')")
    r = integrador.reconciliar(db, es)
    assert r == {"faltando_no_elastic": [a], "sobrando_no_elastic": [777], "divergentes": [b]}
    with closing(outbox.conectar(db)) as conn:
        tipos = {(g["aggregate_id"], g["event_type"]) for g in outbox.agrupar_por_nota(outbox.buscar_pendentes(conn))}
    assert tipos == {(a, "nota.criada"), (777, "nota.excluida"), (b, "nota.atualizada")}


def test_reconciliar_sem_corrigir_nao_enfileira(db, es):
    criar_nota(db)
    with closing(outbox.conectar(db)) as conn, conn:
        conn.execute("UPDATE outbox_evento SET aplicado_em = datetime('now')")
    integrador.reconciliar(db, es, corrigir=False)
    with closing(outbox.conectar(db)) as conn:
        assert outbox.contar_pendentes(conn) == 0


def test_o_elastic_nunca_prevalece_sobre_o_sqlite(db, es):
    id_nota = criar_nota(db)
    sinais(db)
    passo(db, es)
    es.docs[str(id_nota)] = (10**6, {**es.docs[str(id_nota)][1], "valor_total": 1.0})   # alteração "por fora"
    controle.reenviar_falhas(db)                                                         # pede nova conferência
    es.docs[str(id_nota)] = (0, es.docs[str(id_nota)][1])                                # versão baixa p/ o fake aceitar
    passo(db, es)
    assert es.docs[str(id_nota)][1]["valor_total"] == 500.0


# ---------------------------------------------------------------------------
# --forcar: apaga tudo no Elastic e sincroniza do zero com o SQLite
# ---------------------------------------------------------------------------
def test_forcar_apaga_o_elastic_e_recarrega_do_sqlite(db, es):
    a, b = criar_nota(db), criar_nota(db)
    sinais(db)
    passo(db, es)
    es.docs["999"] = (5, {"id_nota": 999, "lixo": True})
    es.docs[str(a)] = (5, {**es.docs[str(a)][1], "valor_total": 1.0})
    controle.gravar("forcar_carga", 1, db)
    passo(db, es)
    assert sorted(es.docs) == sorted([str(a), str(b)])
    assert es.docs[str(a)][1] == integrador.montar_documentos(db)[0]
    assert controle.ler("forcar_carga", db_path=db) == "0" and controle.consistente(db)
    assert integrador.reconciliar(db, es, corrigir=False) == {
        "faltando_no_elastic": [], "sobrando_no_elastic": [], "divergentes": []}


def test_forcar_preserva_o_sqlite(db, es):
    criar_nota(db)
    sinais(db)
    antes = [contar(db, t) for t in ("participante", "produto", "nota_fiscal", "item_nota")]
    controle.gravar("forcar_carga", 1, db)
    passo(db, es)
    assert antes == [contar(db, t) for t in ("participante", "produto", "nota_fiscal", "item_nota")]


def test_forcar_so_age_com_a_integracao_ligada(db, es):
    id_nota = criar_nota(db)
    sinais(db)
    passo(db, es)
    controle.desativar(db)
    es.docs["999"] = (1, {"id_nota": 999})
    controle.gravar("forcar_carga", 1, db)
    passo(db, es)
    assert "999" in es.docs and controle.ler("forcar_carga", db_path=db) == "1"      # nada foi apagado
    assert str(id_nota) in es.docs


# ---------------------------------------------------------------------------
# Carga em massa (SQLite -> Elasticsearch, só na carga inicial e no --forcar)
# ---------------------------------------------------------------------------
def notas_variadas(db, quantas=5):
    """Notas com 1 a 2 itens (produtos 1 e 2) para comparar o formato dos documentos."""
    sql(db, "INSERT INTO produto (nome_produto, gtin, unidade) VALUES (' Café  500g ', NULL, 'UN')")
    ids = []
    for i in range(quantas):
        id_nota = sql(db, "INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, id_comprador) "
                          "VALUES (?, ?, ?, ?)", (f"2026-12-0{i + 1}", 100.0 + i, 1 + i % 2, 2 - i % 2))
        sql(db, "INSERT INTO item_nota VALUES (?, 1, '2', '50.00', 100.0)", (id_nota,))
        if i % 2:
            sql(db, "INSERT INTO item_nota VALUES (?, 2, '1', '3.50', 3.5)", (id_nota,))
        ids.append(id_nota)
    return ids


def test_documentos_da_carga_sao_iguais_aos_da_fila(db):
    ids = notas_variadas(db)
    conn, _ = carga_massa.abrir_snapshot(db)
    try:
        da_carga = [d for lote in carga_massa.lotes_de_documentos(conn, 2) for d in lote]
    finally:
        conn.close()
    with closing(outbox.conectar(db)) as c:
        da_fila = [outbox.montar_documento_nota(c, i) for i in ids]
    assert da_carga == da_fila
    assert da_carga == integrador.montar_documentos(db)       # o mesmo que a conferência espera


def test_lotes_respeitam_o_tamanho_e_cobrem_todas_as_notas(db):
    ids = notas_variadas(db, 5)
    conn, _ = carga_massa.abrir_snapshot(db)
    try:
        lotes = [[d["id_nota"] for d in lote] for lote in carga_massa.lotes_de_documentos(conn, 2)]
    finally:
        conn.close()
    assert lotes == [ids[0:2], ids[2:4], ids[4:5]]


def test_versao_v0_minima_e_o_maior_id_do_outbox(db):
    conn, v0 = carga_massa.abrir_snapshot(db)
    conn.close()
    assert v0 == 1                                           # outbox vazio: o Elastic recusa versão 0
    criar_nota(db)
    criar_nota(db)
    conn, v0 = carga_massa.abrir_snapshot(db)
    conn.close()
    with closing(outbox.conectar(db)) as c:
        assert v0 == c.execute("SELECT MAX(id) FROM outbox_evento").fetchone()[0] >= 2


def test_carga_inicial_grava_direto_sem_passar_pela_fila(db, es):
    ids = notas_variadas(db)
    sinais(db)
    with closing(outbox.conectar(db)) as c:
        v0 = c.execute("SELECT MAX(id) FROM outbox_evento").fetchone()[0]
    assert passo(db, es) == 0                                # nenhum evento publicado: tudo foi em massa
    assert sorted(es.docs) == sorted(str(i) for i in ids)
    assert {versao for versao, _ in es.docs.values()} == {v0}
    assert [d for _, d in es.docs.values()] and es.lotes_bulk                    # veio por bulk
    with closing(outbox.conectar(db)) as c:
        assert outbox.contar_pendentes(c) == 0
    assert controle.ler("carga_em_andamento", db_path=db) == "0" and controle.consistente(db)
    assert controle.situacao(db, es)["estado"] == "ativa"
    assert integrador.reconciliar(db, es, corrigir=False) == {
        "faltando_no_elastic": [], "sobrando_no_elastic": [], "divergentes": []}


def test_carga_usa_o_tamanho_de_lote_configurado(db, es, monkeypatch):
    notas_variadas(db, 5)
    sinais(db)
    monkeypatch.setattr(carga_massa, "LOTE", 2)
    passo(db, es)
    assert sorted(es.lotes_bulk) == [1, 2, 2]


def test_carga_com_contagem_incompleta_preserva_pendencias_e_retoma(db, es, monkeypatch):
    ids = notas_variadas(db)
    sinais(db)

    def contar_com_nota_faltando(index):
        es.docs.pop(str(ids[-1]))
        return {"count": len(es.docs)}

    with monkeypatch.context() as durante_carga:
        durante_carga.setattr(es, "count", contar_com_nota_faltando)
        with pytest.raises(RuntimeError, match="Contagem incompleta"):
            passo(db, es)

    assert controle.ler("carga_em_andamento", db_path=db) == "1"
    assert controle.situacao(db, es)["estado"] == "sincronizando"
    with closing(outbox.conectar(db)) as conn:
        assert outbox.contar_pendentes(conn) == len(ids)

    assert passo(db, es) == 0
    assert set(es.docs) == {str(id_nota) for id_nota in ids}
    assert controle.ler("carga_em_andamento", db_path=db) == "0"
    assert controle.consistente(db)
    with closing(outbox.conectar(db)) as conn:
        assert outbox.contar_pendentes(conn) == 0


def test_primeiro_evento_tem_versao_maior_que_a_carga_com_outbox_vazio(db, es):
    id_nota = criar_nota(db)
    with closing(outbox.conectar(db)) as conn, conn:
        conn.execute("DELETE FROM outbox_evento")
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'outbox_evento'")
    controle.preparar_banco(db)
    sinais(db)
    passo(db, es)
    assert es.docs[str(id_nota)][0] == 1

    sql(db, "UPDATE nota_fiscal SET data_emissao = '2026-12-09' WHERE id_nota = ?", (id_nota,))
    assert publicar_e_consumir(db) == 1
    versao, documento = es.docs[str(id_nota)]
    assert versao > 1
    assert documento["data_emissao"] == "2026-12-09"


def test_depois_da_carga_a_fila_segue_normal_e_ganha_da_versao_v0(db, es):
    ids = notas_variadas(db)
    sinais(db)
    passo(db, es)
    sql(db, "UPDATE nota_fiscal SET valor_total = 1.0 WHERE id_nota = ?", (ids[0],))
    novo = criar_nota(db)
    assert passo(db, es) == 2                                 # agora sim, pela fila
    assert es.docs[str(ids[0])][1]["valor_total"] == 1.0
    assert str(novo) in es.docs
    assert es.docs[str(ids[0])][0] > es.docs[str(ids[1])][0]  # versão do evento > V0 da carga


def test_escrita_durante_a_carga_nao_se_perde_nem_e_sobrescrita(db, es, monkeypatch):
    ids = notas_variadas(db, 3)
    sinais(db)
    monkeypatch.setattr(carga_massa, "LOTE", 1)
    estado, trava = {"nova": None}, threading.Lock()

    def enviar_e_escrever(_es, acoes):
        with trava:                                           # lotes em threads paralelas: só o 1º escreve
            if estado["nova"] is None:                        # o desktop grava no meio da carga
                estado["nova"] = sql(db, "INSERT INTO nota_fiscal (data_emissao, valor_total, id_vendedor, "
                                         "id_comprador) VALUES ('2026-12-09', 7.0, 1, 2)")
                sql(db, "INSERT INTO item_nota VALUES (?, 1, '1', '7.00', 7.0)", (estado["nova"],))
                sql(db, "UPDATE nota_fiscal SET valor_total = 1.0 WHERE id_nota = ?", (ids[-1],))
        return _bulk_falso(es, acoes)

    monkeypatch.setattr(carga_massa, "enviar_lote", enviar_e_escrever)
    passo(db, es)
    assert str(estado["nova"]) in es.docs                           # a nota nova chegou pela fila
    assert es.docs[str(ids[-1])][1]["valor_total"] == 1.0     # a alteração também (versão maior)
    assert es.docs[str(ids[0])][0] < es.docs[str(ids[-1])][0]
    with closing(outbox.conectar(db)) as c:
        assert outbox.contar_pendentes(c) == 0
    assert integrador.reconciliar(db, es, corrigir=False) == {
        "faltando_no_elastic": [], "sobrando_no_elastic": [], "divergentes": []}


def test_notas_rejeitadas_no_bulk_voltam_pela_fila(db, es):
    ids = notas_variadas(db, 3)
    sinais(db)
    es.rejeitar = {str(ids[1])}
    passo(db, es)                                             # a carga não grava a rejeitada, o ciclo a reenvia
    assert sorted(es.docs) == sorted(str(i) for i in ids)
    assert es.docs[str(ids[1])][0] > es.docs[str(ids[0])][0]  # chegou como evento (versão > V0)
    with closing(outbox.conectar(db)) as c:
        assert outbox.contar_pendentes(c) == 0


def test_indice_volta_ao_normal_depois_da_carga_mesmo_com_erro(db, es, monkeypatch):
    notas_variadas(db)
    sinais(db)
    es.settings = {"number_of_replicas": "1"}

    def quebra(_es, acoes):
        raise ESConnectionError("Elastic caiu no meio da carga")

    monkeypatch.setattr(carga_massa, "enviar_lote", quebra)
    with pytest.raises(ESConnectionError):
        passo(db, es)
    assert es.historico_settings[0] == {"refresh_interval": "-1", "number_of_replicas": 0}
    assert es.settings == {"number_of_replicas": "1"}          # restaurado
    assert controle.ler("carga_em_andamento", db_path=db) == "1"       # fica marcada: a próxima subida refaz
    with closing(outbox.conectar(db)) as c:
        assert outbox.contar_pendentes(c) > 0                   # nada foi dado como aplicado


def test_carga_interrompida_e_refeita_na_proxima_subida(db, es, monkeypatch):
    ids = notas_variadas(db)
    sinais(db)
    original = carga_massa.enviar_lote
    monkeypatch.setattr(carga_massa, "enviar_lote", lambda _es, a: (_ for _ in ()).throw(ESConnectionError("x")))
    with pytest.raises(ESConnectionError):
        passo(db, es)
    # Simula o estado de uma parada brusca, antes do bloco que restaura o índice.
    configuracao = {"refresh_interval": None, "number_of_replicas": "1"}
    controle.gravar("carga_config_original", json.dumps(configuracao), db)
    es.settings = {"refresh_interval": "-1", "number_of_replicas": "0"}
    monkeypatch.setattr(carga_massa, "enviar_lote", original)
    passo(db, es)
    assert sorted(es.docs) == sorted(str(i) for i in ids) and controle.ler("carga_em_andamento", db_path=db) == "0"
    assert es.settings == {"number_of_replicas": "1"}


def test_carga_refeita_sobre_documentos_ja_gravados_conta_conflito_e_nao_falha(db, es):
    ids = notas_variadas(db)
    resumo1 = carga_massa.executar(db, es)
    resumo2 = carga_massa.executar(db, es)
    assert resumo1["gravados"] == len(ids) and resumo1["conflitos"] == 0
    assert resumo2["gravados"] == 0 and resumo2["conflitos"] == len(ids) and resumo2["rejeitados"] == []
    assert sorted(es.docs) == sorted(str(i) for i in ids)


def test_so_a_carga_inicial_usa_bulk_indice_populado_segue_pela_conferencia(db, es):
    notas_variadas(db)
    sinais(db)
    passo(db, es)
    bulks = len(es.lotes_bulk)
    controle.reenviar_falhas(db)                              # nova sincronização (reativação/DLQ)
    nova = criar_nota(db)
    passo(db, es)
    assert len(es.lotes_bulk) == bulks                        # nenhum bulk novo
    assert str(nova) in es.docs


def test_forcar_tambem_recarrega_em_massa(db, es):
    ids = notas_variadas(db)
    sinais(db)
    passo(db, es)
    es.docs["999"] = (5, {"id_nota": 999})
    bulks = len(es.lotes_bulk)
    controle.gravar("forcar_carga", 1, db)
    passo(db, es)
    assert len(es.lotes_bulk) > bulks and "999" not in es.docs
    assert sorted(es.docs) == sorted(str(i) for i in ids)
    assert controle.ler("forcar_carga", db_path=db) == "0" and controle.ler("carga_em_andamento", db_path=db) == "0"


def test_recriar_indice_marca_que_a_carga_precisa_rodar(db, es):
    assert controle.ler("carga_em_andamento", db_path=db) == "0"
    integrador.recriar_indice(db, es)
    assert controle.ler("carga_em_andamento", db_path=db) == "1"


def test_enviar_lote_monta_o_bulk_com_versao_externa_e_separa_conflito_de_rejeicao(monkeypatch):
    """O `enviar_lote` real, sobre o helper de bulk do cliente, com a resposta do servidor simulada."""
    from elasticsearch import Elasticsearch

    monkeypatch.setattr(config, "ES_INDEX", "notas_teste")
    recebido = {}

    def bulk_falso(self, *, operations=None, **kwargs):
        recebido["operacoes"] = operations
        meta = ApiResponseMeta(status=200, http_version="1.1", headers=HttpHeaders(), duration=0.0,
                               node=NodeConfig("http", "localhost", 9200))
        return ObjectApiResponse(meta=meta, body={"errors": True, "items": [
            {"index": {"_id": "1", "status": 201}},
            {"index": {"_id": "2", "status": 409, "error": {"type": "version_conflict_engine_exception"}}},
            {"index": {"_id": "3", "status": 400, "error": {"type": "strict_dynamic_mapping_exception"}}}]})

    monkeypatch.setattr(Elasticsearch, "bulk", bulk_falso)
    docs = [{"id_nota": i, "itens": []} for i in (1, 2, 3)]
    gravados, conflitos, rejeitados = carga_massa.enviar_lote(
        Elasticsearch("http://localhost:9200"), carga_massa.montar_acoes(docs, 42))
    assert (gravados, conflitos, rejeitados) == (1, 1, [3])
    import json
    linhas = [json.loads(o) if isinstance(o, (bytes, str)) else o for o in recebido["operacoes"]]
    assert linhas[0]["index"] == {"_index": "notas_teste", "_id": "1", "version": 42, "version_type": "external"}
    assert linhas[1] == docs[0]
