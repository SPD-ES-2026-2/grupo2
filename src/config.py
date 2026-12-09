"""
Configurações COMPARTILHADAS por todo o projeto (dono: Integrante 2).
Tudo pode ser sobrescrito por variável de ambiente. Os módulos leem `config.X`
no momento da chamada (não no import), então os testes podem usar
`monkeypatch.setattr(config, "ES_INDEX", "notas_teste")`.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

# Banco relacional SQLite (arquivos SEM extensão).
#   db_relacional: base inicial versionada no Git; o sistema nunca escreve nela.
#   db_local:      cópia de trabalho, criada na primeira execução e ignorada pelo Git.
DB_BASE_PATH = BASE_DIR / "database" / "db_relacional"
DB_LOCAL_PATH = BASE_DIR / "database" / "db_local"
DB_RELACIONAL_PATH = Path(os.getenv("DB_RELACIONAL_PATH", DB_LOCAL_PATH))

# Elasticsearch (container de infra/docker-compose.yml, sem segurança).
ES_URL = os.getenv("ES_URL", "http://localhost:9200")
ES_INDEX = os.getenv("ES_INDEX", "notas_fiscais_auditoria")

# RabbitMQ / mensageria assíncrona (FastStream).
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "localhost")
RABBITMQ_PORT = int(os.getenv("RABBITMQ_PORT", "5672"))
RABBITMQ_USER = os.getenv("RABBITMQ_USER", "admin")
RABBITMQ_PASS = os.getenv("RABBITMQ_PASS", "admin123")
RABBITMQ_VHOST = os.getenv("RABBITMQ_VHOST", "/")
RABBITMQ_URL = os.getenv(
    "RABBITMQ_URL",
    f"amqp://{RABBITMQ_USER}:{RABBITMQ_PASS}@{RABBITMQ_HOST}:{RABBITMQ_PORT}/{RABBITMQ_VHOST.lstrip('/')}",
)

# Servidor HTTP (REST do integrante 5 em /crud + busca do integrante 8 em /busca).
SERVIDOR_HOST = os.getenv("SERVIDOR_HOST", "0.0.0.0")  # 0.0.0.0 = acessível na rede local
SERVIDOR_PORTA = int(os.getenv("SERVIDOR_PORTA", "8000"))
