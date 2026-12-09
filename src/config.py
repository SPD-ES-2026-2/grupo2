"""
Configurações COMPARTILHADAS por todo o projeto (dono: Integrante 2).
Tudo pode ser sobrescrito por variável de ambiente. Os módulos leem `config.X`
no momento da chamada (não no import), então os testes podem usar
`monkeypatch.setattr(config, "ES_INDEX", "notas_teste")`.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

# Banco relacional SQLite (arquivo SEM extensão).
#   carga_inicial.sql.gz: base de demonstração versionada no Git (somente leitura, CA15).
#   db_relacional:        cópia de trabalho, criada na primeira execução (`garantir_banco`) e ignorada pelo Git.
DB_RELACIONAL_PADRAO = BASE_DIR / "database" / "db_relacional"
DB_RELACIONAL_PATH = Path(os.getenv("DB_RELACIONAL_PATH", DB_RELACIONAL_PADRAO))

# Espera por bloqueio do SQLite (segundos), usada em todas as conexões.
SQLITE_TIMEOUT_S = float(os.getenv("SQLITE_TIMEOUT_S", "30"))
if SQLITE_TIMEOUT_S == int(SQLITE_TIMEOUT_S):
    SQLITE_TIMEOUT_S = int(SQLITE_TIMEOUT_S)


def usa_banco_padrao(caminho=None) -> bool:
    """True se `caminho` (ou `DB_RELACIONAL_PATH`) é a cópia local padrão. Compara caminhos resolvidos."""
    alvo = DB_RELACIONAL_PATH if caminho is None else caminho
    return Path(alvo).resolve() == Path(DB_RELACIONAL_PADRAO).resolve()


def exigir_banco_relacional(caminho=None) -> Path:
    """Devolve o caminho do SQLite existente. Nunca cria arquivo: o SQLite criaria um vazio e sem tabelas."""
    alvo = Path(DB_RELACIONAL_PATH if caminho is None else caminho)
    if not alvo.is_file():
        raise FileNotFoundError(
            f"Banco relacional não encontrado em {alvo}. Crie-o com: python -m database.scripts.inicializar_banco"
        )
    return alvo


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