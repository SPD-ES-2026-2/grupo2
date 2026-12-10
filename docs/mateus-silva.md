# Relatório de Mateus Silva

**Papel no projeto** — Integrante 5, responsável pela API REST JSON e pela página `/crud` de notas fiscais. Na primeira etapa, a API gravava no Elasticsearch. Na segunda, passou a gravar no SQLite e a consultar o Elasticsearch ([Parte 2](#parte-2)).

## Parte 1 — Contribuições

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

## Parte 1 — Validação

**Antes da integração com o ODM atual.** Os resultados abaixo foram obtidos na branch `feat/integrante-5-crud-web`, com o `odm.py` de `8e46051`.

- `python -m pytest` aprovou 30 de 30 testes: 14 da API REST em `tests/test_api_rest.py` e 16 do desktop. Eles cobrem o ciclo completo do CRUD, filtros, paginação, edição de nota vinda do relacional e os erros 404, 422 e 503.
- Os testes usaram o Elasticsearch oficial 8.13.4, a mesma versão do Docker Compose, executado sem Docker e acessível só em `127.0.0.1:9200`. Cada teste usou um índice temporário isolado, e o índice principal não foi tocado.
- A carga inicial (`python -m src.integracao.integrador`) indexou 33.699 notas nesse nó temporário. O hash SHA-256 de `database/db_relacional` ficou igual antes e depois da carga. Uma verificação somente de leitura confirmou que as 33.699 notas passam na validação de edição da API.
- A interface modernizada passou em 61 de 61 verificações funcionais no Chrome, automatizadas com Playwright. Elas cobriram cadastro, consulta, edição, exclusão, filtros, paginação e os erros 422 e 503, em índices temporários. O layout foi conferido nas larguras de 1440, 1280, 1100, 1024, 820 e 390 pixels. Os scripts dessas verificações não estão versionados no repositório.

**Depois da integração.** A auditoria de `7b731a5` foi somente estática. Nenhum teste foi executado sobre o código integrado.

## Parte 1 — Pendências

As pendências abaixo não são funcionalidades faltantes do CRUD Web. São validações e ajustes de integração entre componentes.

**Validação da implementação de Mateus Silva (Integrante 5)**

- Reexecutar `tests/test_api_rest.py` com o `odm.py` migrado por Amanda Soares (Integrante 4) em `e91ea25`, que passou a usar `NotaFiscalDoc`, `Search` e `Q` do `elasticsearch-dsl`.
- Revalidar a atualização e a serialização dos dados. Agora `update_nota_doc` usa `Document.update`, e falta conferir como ele trata campos nulos dentro de `vendedor` e `comprador` e o formato de `data_emissao`.
- Confirmar no GitHub que o merge `7b731a5` chegou à `main` remota, ou abrir o pull request de `fix/integrante-5-merge-main` para a `main`.

**Integração com os demais componentes**

- Alinhar com Moisés Ferreira (Integrante 7) a edição e a exclusão de notas com `origem="relacional"` pelo `/crud`. A sincronização trata o SQLite como fonte da verdade dessas notas, então essas alterações podem ser revertidas pelos eventos do outbox ou pela reconciliação.
- Revalidar o ambiente completo pelo Docker Compose quando a infraestrutura estiver disponível. Na máquina de teste, o Docker Desktop 29.10.1 não iniciou containers por falta de virtualização ativada no firmware.

## Parte 1 — Situação da entrega

A implementação individual de Mateus Silva (Integrante 5) está **concluída**. Todas as funcionalidades previstas para a API REST e o CRUD Web estão implementadas, e a interface modernizada foi preservada no merge. Os testes anteriores à integração passaram, e a auditoria estática não encontrou perda de código nem conflito de merge pendente. A validação funcional após a integração ainda está pendente.

## Parte 2

**10/12/2026 · `c7055eb` — implementar etapa 2 do integrante 5 · branch `main`**

Nesta segunda etapa, continuei responsável pela API REST e pela página web de notas fiscais. A grande mudança foi no papel de cada banco: agora o SQLite é onde as notas são gravadas, e o Elasticsearch é atualizado depois, pela integração entre os bancos. Adaptei a API, a tela e os testes a esse novo funcionamento.

Principais arquivos desenvolvidos e modificados:

- [`src/aplicacao/api_rest.py`](../src/aplicacao/api_rest.py)
- [`src/aplicacao/crud_web/templates/crud.html`](../src/aplicacao/crud_web/templates/crud.html)
- [`src/aplicacao/crud_web/static/crud.js`](../src/aplicacao/crud_web/static/crud.js)
- [`src/aplicacao/crud_web/static/crud.css`](../src/aplicacao/crud_web/static/crud.css)
- [`tests/test_api_rest.py`](../tests/test_api_rest.py)

### T5.1 — API REST

Adaptei a API para que o cadastro, a alteração e a exclusão de notas sejam feitos no SQLite, usando o `orm.py`. É o SQLite que gera o número da nota e calcula os totais. As consultas da listagem e do detalhe continuam vindo do Elasticsearch.

Depois que uma nota é gravada, a integração leva a alteração até o Elasticsearch. Por isso criei uma rota que informa se a nota já foi sincronizada, ainda está pendente ou falhou. O formulário de alteração lê os dados direto do SQLite, para ninguém editar uma versão desatualizada.

A API só aceita gravações quando a integração está ativa. Se ela estiver desativada, em falha ou sincronizando, a API recusa a gravação com uma mensagem explicando o motivo. As consultas continuam funcionando.

Também revisei as validações. A API recusa campos que o sistema deve calcular, como os valores totais, e exige que vendedor, comprador e produto sejam um cadastro existente ou um cadastro novo, nunca os dois. Os erros voltam com o código adequado (422, 404, 409 ou 503) e indicam o campo com problema, para a tela poder marcá-lo.

Por fim, criei rotas de consulta de participantes e produtos, por id e por documento ou GTIN parecido. A tela usa essas rotas para mostrar o nome de quem foi escolhido e avisar sobre cadastros semelhantes.

### T5.2 — Formulários

Reorganizei os formulários de cadastro e alteração em dois modos. No modo padrão, o usuário informa o id de participantes e produtos já cadastrados. No modo "tudo do zero", também pode cadastrar participantes e produtos novos junto com a nota.

Quando um id é preenchido, os campos de nome e documento são bloqueados e mostram os dados do cadastro, para conferência. Ao digitar um documento ou GTIN no modo "tudo do zero", a tela avisa se já existe um cadastro parecido e permite usá-lo.

Retirei a digitação manual dos valores totais, que agora são sempre calculados pelo sistema. As mensagens de erro aparecem junto ao campo certo, inclusive as que vêm das regras do banco. Também ajustei o layout dos itens para funcionar bem no computador e no celular.

### T5.3 — Listagem de notas fiscais

Na busca da listagem, agora é possível procurar uma nota pelo número dela. Removi o filtro, a coluna e os indicadores de "origem", que deixaram de existir no projeto. No lugar dos indicadores, a página mostra o estado da integração e quantas notas aguardam sincronização.

Depois de cada gravação, a página acompanha a nota até ela chegar ao Elasticsearch e avisa quando terminou ou se algo falhou.

Também implementei o modo somente leitura. A página consulta o estado da integração a cada poucos segundos. Quando ela não está ativa, os botões de cadastrar, alterar e excluir ficam bloqueados e um aviso explica o motivo. A consulta das notas continua disponível.

Essa mudança também resolve duas pendências da primeira etapa: a edição de notas vindas do relacional e a validação do `update_nota_doc`. Agora toda gravação passa pelo SQLite, e a API não escreve mais no Elasticsearch.

### T5.4 — Testes

Reescrevi os testes da API para a nova arquitetura. Cada teste usa um banco SQLite temporário, criado do zero, e nunca o banco real. O Elasticsearch é simulado, e o estado da integração é o real, lido do banco temporário.

Os testes verificam:

- o cadastro, a alteração e a exclusão de notas;
- as validações dos dados;
- as situações de erro;
- o comportamento com a integração desativada, em falha ou sincronizando;
- falhas do próprio SQLite;
- que listagem, filtros, paginação e detalhe continuam funcionando como antes.

### Resultados dos testes

**Antes da integração** (no commit `c7055eb`, em ambiente isolado):

- `tests/test_api_rest.py` tinha 137 casos de teste: 136 aprovados e 1 ignorado. Esse teste dependia da página de integração (T2.2), que ainda não existia.
- Rodei também 111 testes de regressão, e todos passaram.
- Fiz 11 alterações intencionais no código para conferir se os testes percebiam o erro. Os testes detectaram as 11.

**Depois da integração** (na resolução do merge com a `main`, em ambiente isolado, com SQLite temporário e Elasticsearch simulado):

- `tests/test_api_rest.py`: 135 de 137 aprovados. As 2 falhas são do GTIN em branco, descrito nas pendências.
- Suíte completa do projeto: 452 aprovados, 2 falhas (as mesmas do GTIN) e 1 ignorado. O ignorado é um teste de outra parte do projeto que precisa do banco real em `database/`.

**Validação com os serviços reais.** Ainda não foi feita. Os testes acima não usaram o Elasticsearch, o RabbitMQ nem o Docker de verdade.

### Integração com o trabalho da equipe

Ao atualizar a `main` com as alterações do GitHub (commits `2847db0`, `993f6b2`, `a9c2bdb` e `5b8ead1`), houve 54 conflitos em quatro arquivos: `api_rest.py`, `crud.js`, `crud.html` e `test_api_rest.py`. Revisei cada conflito, mantive as funcionalidades das tarefas T5.1 a T5.4 e incorporei o link para a nova página de integração no menu do `/crud`.

Algumas regras de estilo que chegaram no `crud.css` tinham sido feitas para outra versão da tela e desalinhavam o formulário de itens. Por isso, foram retiradas.

Com a nova versão do ORM, ajustei alguns testes:

- **Erros de participante.** O campo com erro passou a vir no mesmo formato do corpo da requisição.
- **Eventos do outbox.** O cadastro gera um evento a mais. Em vez de conferir a sequência exata, o teste agora verifica o que importa: só a nota gera eventos, ela é criada uma única vez e chega completa ao Elasticsearch.
- **Rotas do servidor.** O teste agora usa o OpenAPI, porque a versão atual do FastAPI não lista as rotas da forma antiga.

O commit do merge ainda será feito.

### Pendências da Parte 2

- **GTIN em branco.** Pelo `orm.py` atual, um GTIN vazio ou só com espaços é gravado como texto, e não como "não informado" (`NULL`). O roadmap trata o GTIN como opcional (RN07), e os dois testes desse caso foram mantidos. Isso precisa ser alinhado com o responsável pelo ORM (Integrante 4).
- **Caminho do erro de produto novo.** Para um produto novo, o ORM indica o campo com erro sem a parte `produto` do caminho. Por isso, o caminho fica diferente do formato do resto da API. A tela marca o campo certo mesmo assim, mas vale padronizar.
- **Serviços reais.** Falta a validação com todos os serviços reais: SQLite, RabbitMQ, Elasticsearch e as páginas no navegador.
- **README e guia.** A tabela do README e o guia de responsabilidades ainda não foram atualizados com o estado da Parte 2.

### Situação da Parte 2

As tarefas T5.1, T5.2, T5.3 e T5.4 estão implementadas e foram preservadas na integração com a `main`. Falta a validação com os serviços reais, e os dois testes de GTIN dependem de um ajuste no ORM.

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

**10/12/2026 · T5.4 sem falhas**

- As 2 falhas de GTIN em branco em `tests/test_api_rest.py` foram resolvidas em `orm.py` (T4.2); a suíte da API passa por completo.
