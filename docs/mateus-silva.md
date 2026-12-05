# Relatório de Mateus Silva

**Papel no projeto** — Integrante 5, responsável pela API REST JSON e pela página `/crud` de notas fiscais no Elasticsearch.

## Contribuições

### API REST e página `/crud`

**03/12/2026 · `b3ec654` · branch `feat/integrante-5-crud-web`**

- Implementou a API REST com FastAPI em `/crud/api/notas`: listagem com filtros (`texto`, `data_inicial`, `data_final`, `origem`) e paginação, consulta por `_id`, cadastro, atualização e exclusão. Toda leitura e gravação passa pelas funções de `odm.py` (`read_notas_doc`, `count_notas_doc`, `read_nota_doc`, `create_nota_doc`, `update_nota_doc`, `delete_nota_doc` e `validar_nota`). Nesse commit, essas funções eram as entregues por Mateus Almeida (Integrante 2) em `8e46051` e foram reutilizadas sem alteração. [API REST](../src/aplicacao/api_rest.py) · [Relatório de Mateus Almeida](mateus-almeida.md)
- Validou a entrada com Pydantic. Os modelos rejeitam campos fora do mapping (`extra="forbid"`, espelhando o `"dynamic": "strict"` do índice) e campos controlados pelo sistema (`id_nota`, `origem`). Também exigem nome e documento dos participantes e quantidade positiva nos itens, e calculam o total do item quando ele vem em branco. Os erros seguem o contrato do projeto: 422 para entrada inválida, 404 para nota inexistente e 503 para Elasticsearch indisponível.
- Entregou a primeira versão da página `/crud` em HTML, CSS e JavaScript, com filtros, tabela paginada, detalhe, formulário de cadastro e edição e confirmação de exclusão. [Página](../src/aplicacao/crud_web/)
- A edição preserva os vínculos com o relacional (`id_participante`, `id_produto`, `id_nota` e `origem`) no tipo original da carga inicial.
- Adicionou testes da API com o `TestClient` do FastAPI. Cada teste usa um índice temporário exclusivo do Elasticsearch, apagado ao final. [Testes da API](../tests/test_api_rest.py)

### Modernização da interface `/crud`

**03/12/2026 · `dcc6b36` · branch `feat/integrante-5-crud-web`**

A página passou a ter o formato de um painel administrativo no estilo de um ERP. O commit altera apenas os três arquivos da interface: [`crud.html`](../src/aplicacao/crud_web/templates/crud.html), [`crud.css`](../src/aplicacao/crud_web/static/crud.css) e [`crud.js`](../src/aplicacao/crud_web/static/crud.js). A modernização usa somente HTML, CSS e JavaScript, sem novas dependências e sem mudanças no backend, na API ou nos testes.

- **Estrutura e identidade visual** — menu lateral com navegação para `/crud`, `/busca`, a documentação da API e a página inicial, e identidade visual própria com ícones SVG embutidos.
- **Indicadores** — total de notas e totais por origem (relacional e Elasticsearch), calculados a partir da própria API.
- **Listagem** — tabela de notas fiscais redesenhada, com filtros por texto, período e origem, paginação e aviso quando a consulta passa do limite de 10.000 resultados do Elasticsearch.
- **Cadastro e edição** — formulários em janelas modais, com gerenciamento dinâmico dos itens da nota e um resumo financeiro recalculado em tempo real.
- **Retorno ao usuário** — notificações de sucesso e erro, confirmação antes da exclusão, indicadores de carregamento e erros mostrados junto ao campo, inclusive os erros 422 devolvidos pelo Pydantic.
- **Responsividade** — layout adaptado a computadores, tablets e celulares por media queries.
- **Acessibilidade** — link para pular ao conteúdo, atributos ARIA, região `aria-live` para as notificações, foco no campo com erro, navegação por teclado e respeito a `prefers-reduced-motion`.

### Integração com a `main`

**04/12/2026 · `7b731a5` · branch `fix/integrante-5-merge-main`**

Mateus Silva (Integrante 5) integrou a branch `feat/integrante-5-crud-web` à `main` (`df0a212`) em uma branch própria, `fix/integrante-5-merge-main`, no merge `7b731a5`. Até então, a `main` tinha recebido a migração do ORM e do ODM de Amanda Soares (Integrante 4), em `e91ea25`, e a mensageria, a normalização e a sincronização de Moisés Ferreira (Integrante 7).

- O único conflito foi na tabela do `README.md`. A resolução manteve a linha de Amanda Soares (Integrante 4) e a de Mateus Silva (Integrante 5).
- Uma auditoria estática após o merge não encontrou marcadores de conflito. O merge acrescenta à `main` exatamente as alterações da branch de Mateus Silva (Integrante 5) e não descarta nada que veio da `main`. A API REST, a interface Web, os testes e este relatório estão idênticos aos de `dcc6b36`.
- As funções do novo `odm.py` usadas pela API mantêm os mesmos nomes e parâmetros. As rotas `/crud` e `/busca` e os diretórios estáticos `/crud/static` e `/busca/static` não colidem no servidor. Os dados enviados pelo `crud.js` correspondem aos modelos Pydantic da API.
- **Estado dos ramos** — na cópia local, o merge está em `fix/integrante-5-merge-main` e em `origin/fix/integrante-5-merge-main`. A `main` local e a última `origin/main` obtida (`df0a212`) ainda não o contêm. A auditoria não consultou o GitHub, então não confirmou se um pull request levou o merge à `main` remota.

## Validação

**Antes da integração com o ODM atual.** Os resultados abaixo foram obtidos na branch `feat/integrante-5-crud-web`, com o `odm.py` de `8e46051`.

- `python -m pytest` aprovou 30 de 30 testes: 14 da API REST em `tests/test_api_rest.py` e 16 do desktop. Eles cobrem o ciclo completo do CRUD, filtros, paginação, edição de nota vinda do relacional e os erros 404, 422 e 503.
- Os testes usaram o Elasticsearch oficial 8.13.4, a mesma versão do Docker Compose, executado sem Docker e acessível só em `127.0.0.1:9200`. Cada teste usou um índice temporário isolado, e o índice principal não foi tocado.
- A carga inicial (`python -m src.integracao.integrador`) indexou 33.699 notas nesse nó temporário. O hash SHA-256 de `database/db_relacional` ficou igual antes e depois da carga. Uma verificação somente de leitura confirmou que as 33.699 notas passam na validação de edição da API.
- A interface modernizada passou em 61 de 61 verificações funcionais no Chrome, automatizadas com Playwright. Elas cobriram cadastro, consulta, edição, exclusão, filtros, paginação e os erros 422 e 503, em índices temporários. O layout foi conferido nas larguras de 1440, 1280, 1100, 1024, 820 e 390 pixels. Os scripts dessas verificações não estão versionados no repositório.

**Depois da integração.** A auditoria de `7b731a5` foi somente estática. Nenhum teste foi executado sobre o código integrado.

## Pendências

As pendências abaixo não são funcionalidades faltantes do CRUD Web. São validações e ajustes de integração entre componentes.

**Validação da implementação de Mateus Silva (Integrante 5)**

- Reexecutar `tests/test_api_rest.py` com o `odm.py` migrado por Amanda Soares (Integrante 4) em `e91ea25`, que passou a usar `NotaFiscalDoc`, `Search` e `Q` do `elasticsearch-dsl`.
- Revalidar a atualização e a serialização dos dados. Agora `update_nota_doc` usa `Document.update`, e falta conferir como ele trata campos nulos dentro de `vendedor` e `comprador` e o formato de `data_emissao`.
- Confirmar no GitHub que o merge `7b731a5` chegou à `main` remota, ou abrir o pull request de `fix/integrante-5-merge-main` para a `main`.

**Integração com os demais componentes**

- Alinhar com Moisés Ferreira (Integrante 7) a edição e a exclusão de notas com `origem="relacional"` pelo `/crud`. A sincronização trata o SQLite como fonte da verdade dessas notas, então essas alterações podem ser revertidas pelos eventos do outbox ou pela reconciliação.
- Revalidar o ambiente completo pelo Docker Compose quando a infraestrutura estiver disponível. Na máquina de teste, o Docker Desktop 29.10.1 não iniciou containers por falta de virtualização ativada no firmware.

## Situação da entrega

A implementação individual de Mateus Silva (Integrante 5) está **concluída**. Todas as funcionalidades previstas para a API REST e o CRUD Web estão implementadas, e a interface modernizada foi preservada no merge. Os testes anteriores à integração passaram, e a auditoria estática não encontrou perda de código nem conflito de merge pendente. A validação funcional após a integração ainda está pendente.

## Elasticsearch temporário sem Docker

Use este caminho apenas enquanto o Docker não funcionar. A pasta de extração é livre, fora do repositório.

1. Baixe `elasticsearch-8.13.4-windows-x86_64.zip` e o `.sha512` correspondente em `artifacts.elastic.co`, confira o hash e extraia o zip.
2. No PowerShell, a partir da pasta de extração, inicie o nó:

```powershell
$env:ES_JAVA_OPTS = "-Xms512m -Xmx512m"
.\elasticsearch-8.13.4\bin\elasticsearch.bat `
  "-Ediscovery.type=single-node" `
  "-Expack.security.enabled=false" `
  "-Enetwork.host=127.0.0.1" `
  "-Ehttp.port=9200" `
  "-Eingest.geoip.downloader.enabled=false" `
  "-Ecluster.routing.allocation.disk.threshold_enabled=false"
```

- **Encerrar** — use `Ctrl+C` na janela do Elasticsearch ou finalize o processo `java.exe` dessa pasta. Apagar a pasta remove os dados do nó temporário.
- **Disco** — `cluster.routing.allocation.disk.threshold_enabled=false` foi necessário porque o disco estava com 94% de uso. Acima de 85%, o Elasticsearch não aloca índices novos e as requisições expiram.

[README](../README.md#divisão-por-integrante) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#integrante-5--backend-api-rest-json-e-camada-crud-documental)
