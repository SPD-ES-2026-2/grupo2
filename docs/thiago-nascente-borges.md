# Relatório de Thiago Nascente Borges

**Papel no projeto** — Integrante 3, responsável pelo CRUD relacional em SQL puro e pela interface desktop MVC.

## Contribuições

**29/11/2026 · branch `codex/integrante-3-desktop`**

- Concluiu o aplicativo desktop Tkinter com quatro cadastros. O modelo chama as funções de `orm.py`, o controlador valida entradas e a janela apresenta os dados e encaminha os comandos. A entrega reutiliza as operações em SQL puro implementadas por Mateus Almeida no commit `8e46051`. [Ponto de entrada](../src/aplicacao/desktop_mvc.py) · [Modelo, controlador e janela](../src/aplicacao/desktop/) · [Relatório de Mateus Almeida](mateus-almeida.md)
- Implementou filtros, paginação, formulários de criação e edição, confirmação antes de excluir e navegação da nota fiscal para seus itens. O desktop usa a chave composta para identificar cada item e apresenta mensagens de validação de campos e vínculos. [Controlador](../src/aplicacao/desktop/controllers/controlador_principal.py) · [Janela](../src/aplicacao/desktop/views/janela_principal.py)
- Adicionou testes de integração do desktop com banco SQLite temporário conforme o esquema do projeto, além de testes pelos controles Tkinter. [Testes do desktop](../tests/test_desktop_mvc.py)

**05/12/2026 · `3ee9367`**

- Preparou a inicialização local do SQLite a partir da base de demonstração de Deivison, com preservação dos registros e identificadores de `dedefb8`. O comando restaura a carga SQL e preserva bases locais existentes. Os testes verificam a restauração, a recusa de uma carga inválida e a orientação de preparo do ambiente quando o banco ainda está ausente. [Inicialização do banco](../database/scripts/inicializar_banco.py) · [Testes de inicialização](../tests/test_inicializacao_banco.py)

**08/12/2026 · Entrega 2 · `6c4d987`**

- Implementou o editor de notas fiscais com os itens na mesma tela (T3.1), usando a transação do ORM já disponível na base. O formulário omite os totais e a interface explica por que um item, participante ou produto não pode ser excluído (T3.2). [Controlador](../src/aplicacao/desktop/controllers/controlador_principal.py) · [Janela](../src/aplicacao/desktop/views/janela_principal.py)
- Adicionou ordenação nas abas de participantes, produtos e notas fiscais e filtros exatos por ID nas quatro abas (T3.4). Atualizou a suíte do desktop com testes dos cadastros, dos controles Tkinter e das combinações entre filtros e ordenação (T3.3 e T3.5). [Testes do desktop](../tests/test_desktop_mvc.py)

## Validação

### Entrega 1

A entrega está **pronta**. `python -m pytest` passou com 16 testes no Windows com Tkinter. A validação cobriu o CRUD de participantes, produtos, notas e itens, filtros, paginação, datas, valores, chaves estrangeiras, chave composta e os fluxos de cadastro e exclusão na janela.

O ponto de entrada carregou as quatro abas usando o banco SQLite do projeto. O hash do arquivo confirmou que a verificação de abertura e consulta preservou o banco. [README](../README.md#5-opcional-desktop-mvc) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#2-detalhamento-por-integrante)

### Entrega 2

`python -m pytest tests/test_desktop_mvc.py` passou com 30 testes no Windows. A validação usou Tkinter e um SQLite temporário para cadastrar e editar notas com itens, verificar totais e recusas de exclusão e percorrer páginas com ordenação e filtros.

Em 10/12/2026, a Entrega 2 foi encerrada com T3.1 a T3.5 concluídas. A aba Itens mantém a ordenação padrão e o filtro exato por ID do produto e da nota. O commit `21d88c7`, de Mateus de Almeida Souza, atualizou o teste de limpeza do GTIN para verificar que o SQLite grava `NULL`. [Fechamento da entrega](../guia_de_responsabilidades_da_equipe.md#encerramento-da-entrega-2)
