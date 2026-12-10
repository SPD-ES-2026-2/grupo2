# Relatório de Deivison Oliveira da Silva

**Papel no projeto** — Integrante 1, responsável pelo banco de dados relacional.

## Contribuições

- **25/11/2026 · `ab88024`** — Criou a estrutura inicial do projeto de auditoria e entregou o SQLite `db_relacional` populado, o script de geração dos dados e o guia de responsabilidades. O commit foi registrado no Git como `sicdavyd`. [Banco SQLite inicial](https://github.com/SPD-ES-2026-2/grupo2/blob/ab88024/database/db_relacional) · [Script de população](../database/scripts/popular_banco.py) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md)
- **25/11/2026 · `c4f1a4c`** — Registrou o próprio nome como responsável pela criação e carga inicial do banco. [README](../README.md#divisão-por-integrante-e-contribuições)
- **07/12/2026 · `d02d992`** — Entrega 2 do integrante 1 (T1.1 a T1.3), com ajustes de configuração e testes em `8607518`, de 09/12/2026. O Git registra Deivison como `sicdavyd`.
  - **T1.1 · cópia local automática.** `garantir_banco()` em [`inicializar_banco.py`](../database/scripts/inicializar_banco.py) cria `database/db_relacional` na primeira execução, de forma atômica, sem sobrescrever a cópia existente e segura para dois processos subindo juntos. É chamada pelo servidor, pelo desktop e por `controle.preparar_banco`. `config.py` ganhou `DB_RELACIONAL_PADRAO` e `usa_banco_padrao()`; `DB_RELACIONAL_PATH` apontando para arquivo inexistente continua falhando com `FileNotFoundError`. O `.gitignore` cobre o banco, os arquivos WAL e a pasta temporária.
  - **T1.2 · controle, WAL e espera por bloqueio.** [`src/integracao/controle.py`](../src/integracao/controle.py) cria `integracao_estado` e `processo_sinal`, semeia o estado inicial sem sobrescrever o que existe e liga o WAL. As falhas de envio ficam no outbox (colunas `aplicado_em`, `falhou_em`, `erro`, com migração de bancos antigos). Todas as conexões esperam 30 s por bloqueio (`SQLITE_TIMEOUT_S`).
  - **T1.3 · conferência da base.** [`conferir_base.py`](../database/scripts/conferir_base.py) e [resultado](conferencia-da-base.md): base conforme com RN01, RN03 e RN08.

## Validação

A entrega do integrante 1 está **pronta**. O SQLite passou nas verificações de integridade e chaves estrangeiras. Foram confirmadas 15.000 notas fiscais, 32.199 participantes, 235 produtos e 52.285 itens.

Em `dedefb8`, Deivison ampliou a base para 33.699 notas, 33.699 participantes, 235 produtos e 101.308 itens. Essa versão é a fonte da carga inicial usada para restaurar o SQLite local. [Ampliação da base](https://github.com/SPD-ES-2026-2/grupo2/commit/dedefb8) · [Carga de demonstração](../database/carga_inicial.sql.gz)

Em 07/12/2026, a suíte à época teve 295 testes aprovados e 51 pulados. O servidor e o desktop (Xvfb) criaram a cópia local em clones limpos e preservaram o hash de `carga_inicial.sql.gz`.

Em 10/12/2026, a conferência de CA15 em uma cópia limpa de `483e18c` confirmou a criação das 33.699 notas locais com o hash da carga versionada preservado e `git status` limpo. T1.1 a T1.3 estão concluídas.
