"""Restaura a base de demonstração a partir do SQL versionado.

Uso manual:  python -m database.scripts.inicializar_banco
Automático:  `garantir_banco()` cria a cópia local na primeira execução (servidor e desktop).
"""

import gzip
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from src import config

ARQUIVO_CARGA = Path(__file__).resolve().parents[1] / "carga_inicial.sql.gz"
PREFIXO_TEMPORARIO = ".restaurando_"


# Publicação ATÔMICA (banco temporário + link/rename): nunca fica um arquivo pela metade, senão o próximo start
# acharia que a cópia existe. Recusa quando `destino` existe: a cópia de trabalho nunca é sobrescrita (é onde
# ficam as alterações do desktop). O WAL não é ligado aqui: quem o liga, em todo start e de forma idempotente, é
# `src.integracao.controle.preparar_banco`.
# A pasta temporária fica ao lado do destino (mesmo volume, necessário para o link/rename) e tem o prefixo
# `.restaurando_`, ignorado pelo `.gitignore`: se o processo for morto no meio, nada aparece no `git status`.
def inicializar_banco(destino: Path) -> None:
    """Publica a base completa em um caminho novo, sem sobrescrever outra base."""
    if destino.exists():
        raise FileExistsError(destino)

    destino.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destino.parent, prefix=PREFIXO_TEMPORARIO) as pasta:
        banco_temporario = Path(pasta) / destino.name
        with gzip.open(ARQUIVO_CARGA, "rt", encoding="utf-8") as carga:
            with closing(sqlite3.connect(banco_temporario)) as banco:
                # A exportação pode inserir itens antes das respectivas notas e produtos.
                banco.execute("PRAGMA foreign_keys = OFF")
                banco.executescript(carga.read())
                if banco.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("A base restaurada falhou na verificação de integridade.")
                if banco.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise sqlite3.DatabaseError("A base restaurada tem vínculos inválidos.")

        # No Windows, rename falha quando o destino existe. No POSIX, link oferece essa garantia.
        if os.name == "nt":
            banco_temporario.rename(destino)
        else:
            os.link(banco_temporario, destino)


def garantir_banco(destino: str | Path | None = None) -> bool:
    """Cria a cópia local do banco se ela ainda não existe. Devolve True só quando criou.

    Roda a cada subida do servidor e do desktop, então, ao contrário de `main()`, não falha quando o banco
    já existe: nesse caso não faz nada (a cópia de trabalho nunca é tocada).

    * Sem `destino`, usa `config.DB_RELACIONAL_PATH`, e só cria se esse for o caminho padrão do projeto. Se
      `DB_RELACIONAL_PATH` aponta para outro arquivo que não existe, não cria nada: quem for usá-lo recebe
      `FileNotFoundError` de `config.exigir_banco_relacional`.
    * Com `destino` explícito, cria nesse caminho se ele não existe.
    * Dois processos subindo juntos (servidor e desktop) são seguros: a publicação é atômica e quem perde a
      corrida só encontra o arquivo já pronto.
    * A base versionada (`carga_inicial.sql.gz`) é apenas lida.
    """
    if destino is None:
        if not config.usa_banco_padrao():
            return False
        destino = config.DB_RELACIONAL_PATH
    destino = Path(destino)
    if destino.exists():
        return False

    # A restauração leva alguns segundos (33.699 notas, ~101 mil itens): avisa para ninguém achar que travou.
    print(f"[banco] criando a cópia local do banco em {destino} ...", flush=True)
    try:
        inicializar_banco(destino)
    except FileExistsError:
        return False  # outro processo publicou a cópia entre a verificação e a publicação
    print("[banco] cópia local criada.", flush=True)
    return True


def main() -> None:
    destino = config.DB_RELACIONAL_PATH
    try:
        inicializar_banco(destino)
    except FileExistsError:
        raise SystemExit(
            f"O banco já existe em {destino}. Para criar outra base, configure DB_RELACIONAL_PATH."
        ) from None
    print(f"Banco SQLite criado e populado em {destino}")


if __name__ == "__main__":
    main()
