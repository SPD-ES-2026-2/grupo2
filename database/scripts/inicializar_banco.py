"""Recria a base de demonstração a partir do SQL versionado."""

import gzip
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from src import config

ARQUIVO_CARGA = Path(__file__).resolve().parents[1] / "carga_inicial.sql.gz"


def inicializar_banco(destino: Path) -> None:
    """Publica a base completa em um caminho novo, sem sobrescrever outra base."""
    if destino.exists():
        raise FileExistsError(destino)

    destino.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destino.parent) as pasta:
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
