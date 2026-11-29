"""
Integrante 5: Backend API REST JSON (FastAPI) + página de CRUD no Elasticsearch.
Página: http://<ip-da-máquina>:8000/crud  (servidor.py já inclui este router).

Regras:
  * TODA leitura/gravação passa por src/persistencia/odm.py (create_nota_doc, read_nota_doc,
    read_notas_doc, count_notas_doc, update_nota_doc, delete_nota_doc). Não use o client direto.
  * Arquivos do integrante 5: este e a pasta src/aplicacao/crud_web/ (templates/crud.html, static/).
    A página /busca é do integrante 8: não mexa em busca_auditoria.py nem em busca/.
  * Valide a entrada (pydantic); ValueError do odm.validar_nota -> HTTP 422; inexistente -> 404;
    Elastic fora do ar (elasticsearch.ConnectionError) -> 503.
  * Notas criadas aqui ficam com origem="elastico" e id_nota=None (o integrante 7 as leva ao relacional).

Endpoints sugeridos (prefixo /crud):
  GET    /crud                  -> página HTML (crud_web/templates/crud.html)
  GET    /crud/api/notas        -> read_notas_doc + count_notas_doc (query: texto, data_inicial, data_final, limit, offset)
  GET    /crud/api/notas/{id}   -> read_nota_doc
  POST   /crud/api/notas        -> create_nota_doc (refresh=True)
  PUT    /crud/api/notas/{id}   -> update_nota_doc (refresh=True)
  DELETE /crud/api/notas/{id}   -> delete_nota_doc (refresh=True)
"""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(prefix="/crud", tags=["crud (integrante 5)"])
_TEMPLATE = Path(__file__).parent / "crud_web" / "templates" / "crud.html"


@router.get("", response_class=HTMLResponse)
def pagina_crud():
    return _TEMPLATE.read_text(encoding="utf-8")

# TODO (integrante 5): implemente os endpoints /crud/api/... descritos acima.
