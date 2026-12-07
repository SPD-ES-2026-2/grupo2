"""
Configurações COMPARTILHADAS por todo o projeto (dono: Integrante 2).
Tudo pode ser sobrescrito por variável de ambiente. Os módulos leem `config.X`
no momento da chamada (não no import), então os testes podem usar
`monkeypatch.setattr(config, "ES_INDEX", "notas_teste")`.
"""
# LEGENDA DOS COMENTÁRIOS DA ENTREGA 2 (procure por "[E2" em todo o projeto)
#   [E2 Tn.m RNxx CAyy]  tarefa (T), regra de negócio (RN) e critério de aceite (CA) da especificação.
#   REF-A                zip `grupo2-main.zip` (código quase pronto da entrega anterior). Abra o arquivo
#                        indicado lado a lado: onde houver REF-A, a implementação já existe lá.
#   SEM REF-A            nada parecido existe em nenhum dos dois zips: implemente a partir da especificação.
#   ARMADILHA            erro que já apareceria na prática se for ignorado.
# Estes comentários não mudam o comportamento: o código abaixo deles é o original do zip 4.
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]

# Banco relacional SQLite.
# A base VERSIONADA é `database/carga_inicial.sql.gz` (somente leitura: nada a altera). A cópia de trabalho é
# `database/db_relacional`, ignorada pelo Git, e é nela que o desktop, a API e a integração leem e gravam.
# A cópia é criada AUTOMATICAMENTE na primeira execução por `database.scripts.inicializar_banco.garantir_banco`,
# chamada nos pontos de entrada (servidor, desktop e `controle.preparar_banco`). Ela não é chamada daqui porque
# `inicializar_banco.py` importa este módulo (import circular).
DB_RELACIONAL_PADRAO = BASE_DIR / "database" / "db_relacional"
DB_RELACIONAL_PATH = Path(os.getenv("DB_RELACIONAL_PATH", DB_RELACIONAL_PADRAO))

# Espera, em segundos, por um bloqueio do SQLite antes de falhar com "database is locked". Vale para todas as
# conexões do projeto (SQLAlchemy, sqlite3 puro e outbox): o desktop, o servidor, o publicador e a carga em massa
# gravam e leem o mesmo arquivo ao mesmo tempo.
SQLITE_TIMEOUT_S = float(os.getenv("SQLITE_TIMEOUT_S", "30"))


def usa_banco_padrao(caminho: str | Path | None = None) -> bool:
    """True quando `caminho` (por padrão, `DB_RELACIONAL_PATH`) é a cópia local padrão do projeto.

    Só nesse caso a cópia é criada automaticamente. Se `DB_RELACIONAL_PATH` aponta para outro arquivo que não
    existe, nada é criado e quem o usar recebe `FileNotFoundError` (ver `exigir_banco_relacional`).
    """
    alvo = DB_RELACIONAL_PATH if caminho is None else Path(caminho)
    return alvo.resolve() == Path(DB_RELACIONAL_PADRAO).resolve()


# Esta função é ESTRITA: nunca cria arquivo. `tests/test_inicializacao_banco.py ::
# test_processos_informam_base_ausente_sem_criar_arquivo_vazio` exige FileNotFoundError mencionando
# "inicializar_banco" e que nenhum arquivo vazio apareça. A criação automática fica nos pontos de entrada.
def exigir_banco_relacional(caminho: str | Path | None = None) -> Path:
    banco = Path(caminho) if caminho is not None else DB_RELACIONAL_PATH
    if not banco.is_file():
        raise FileNotFoundError(
            f"Banco SQLite ausente em {banco}. Execute python -m database.scripts.inicializar_banco."
        )
    return banco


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
