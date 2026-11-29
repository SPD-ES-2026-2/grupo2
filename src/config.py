"""
Configurações COMPARTILHADAS por todo o projeto (dono: Integrante 2).
Tudo pode ser sobrescrito por variável de ambiente. Os módulos leem `config.X`
no momento da chamada (não no import), então os testes podem usar
`monkeypatch.setattr(config, "ES_INDEX", "notas_teste")`.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

# Banco relacional SQLite (arquivo SEM extensão, entregue pelo integrante 1).
DB_RELACIONAL_PATH = Path(os.getenv("DB_RELACIONAL_PATH", BASE_DIR / "database" / "db_relacional"))

# Elasticsearch (container de infra/docker-compose.yml, sem segurança).
ES_URL = os.getenv("ES_URL", "http://localhost:9200")
ES_INDEX = os.getenv("ES_INDEX", "notas_fiscais_auditoria")

# Servidor HTTP (REST do integrante 5 em /crud + busca do integrante 8 em /busca).
SERVIDOR_HOST = os.getenv("SERVIDOR_HOST", "0.0.0.0")  # 0.0.0.0 = acessível na rede local
SERVIDOR_PORTA = int(os.getenv("SERVIDOR_PORTA", "8000"))
