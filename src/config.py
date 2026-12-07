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

# Banco relacional SQLite (gerado localmente pela carga inicial).
# [E2 T1.1 CA15] DECISÃO: como entregar a "cópia local do banco".
#   Neste repositório a base VERSIONADA é `database/carga_inicial.sql.gz` (ninguém a altera) e a cópia de
#   trabalho é `database/db_relacional`, que o `.gitignore` já ignora e `inicializar_banco.py` já gera.
#   Isso já cumpre o CA15; falta só criá-la AUTOMATICAMENTE na primeira execução (hoje é um comando manual).
#   ARMADILHA: não copie o desenho do REF-A (config.py de lá tem DB_BASE_PATH = db_relacional versionado +
#   DB_LOCAL_PATH = db_local). Ele inverte o papel do nome `db_relacional`, exige desfazer o `.gitignore`
#   e quebra `tests/test_inicializacao_banco.py`. Aproveite do REF-A só a LÓGICA de
#   `controle.preparar_banco` (criar a cópia de forma atômica quando ela não existe).
#   Como fazer: crie `garantir_banco(destino=None)` em `database/scripts/inicializar_banco.py` (que já
#   tem `inicializar_banco(destino)` atômico) e chame-a SÓ nos pontos de entrada: `servidor`, `desktop_mvc.main`,
#   `controle.preparar_banco`. Não ponha a chamada aqui: `inicializar_banco.py` importa `config` (import circular).
#   Vale só para o caminho padrão; se DB_RELACIONAL_PATH apontar para um arquivo que não existe, continue
#   falhando com FileNotFoundError (é o que o REF-A faz).
DB_RELACIONAL_PATH = Path(os.getenv("DB_RELACIONAL_PATH", BASE_DIR / "database" / "db_relacional"))


# [E2 T1.1] Esta função deve continuar ESTRITA: não cria arquivo. `tests/test_inicializacao_banco.py ::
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
