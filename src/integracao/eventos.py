"""
Contrato dos eventos de integração (usado pelo produtor E pelo consumidor).

    nota.criada | nota.atualizada  -> payload = documento COMPLETO da nota (formato do mapping)
    nota.excluida                  -> payload = None (basta o aggregate_id)

`version` (inteiro crescente por nota) é o que impede um evento antigo de sobrescrever um novo:
é o instante da alteração em milissegundos (ver outbox.py).
"""
# [E2 T7.2 RN23] `version` deixa de ser o horário em milissegundos (podia EMPATAR para duas alterações no mesmo ms e o Elasticsearch
# descartaria a segunda) e passa a ser o `id` da linha do outbox: inteiro crescente, nunca repete (AUTOINCREMENT). Atualize o
# docstring acima. O restante do contrato (payload completo, sem `origem`/`tipo_pessoa`) não muda.
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class TipoEvento(str, Enum):
    CRIADA = "nota.criada"
    ATUALIZADA = "nota.atualizada"
    EXCLUIDA = "nota.excluida"


def _agora() -> datetime:
    return datetime.now(timezone.utc)


class EventoNota(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    event_type: TipoEvento
    occurred_at: datetime = Field(default_factory=_agora)
    source: str = "sqlite"
    aggregate_id: int | str
    # [E2 T7.2] `ge=0` pode ficar. Mas o Elasticsearch com version_type="external" só aceita versão ESTRITAMENTE MAIOR que a gravada;
    # a carga em massa grava com versão V0 (mínimo 1). Se o primeiro evento real também tivesse id 1, seria descartado como "versão antiga".
    # Veja o comentário de `outbox.instalar` (semente do AUTOINCREMENT) e a seção "Versões e V0" da especificação.
    version: int = Field(ge=0)
    payload: dict | None = None

    @model_validator(mode="after")
    def _payload_conforme_o_tipo(self):
        if self.event_type is TipoEvento.EXCLUIDA:
            return self
        if not isinstance(self.payload, dict):
            raise ValueError(f"{self.event_type.value} exige 'payload' com o documento da nota")
        for campo in ("data_emissao", "valor_total", "vendedor", "comprador"):
            if self.payload.get(campo) in (None, ""):
                raise ValueError(f"payload sem o campo obrigatório: {campo}")
        return self

    @property
    def routing_key(self) -> str:
        return self.event_type.value
