# Relatório de Mateus Silva

**Papel no projeto** — Integrante 5, responsável pela API REST JSON e pela página `/crud` de notas fiscais no Elasticsearch.

## Contribuições

**02/12/2026 · branch `feat/integrante-5-crud-web`**

- Implementou a API REST com FastAPI em `/crud/api/notas`: listagem com filtros (`texto`, `data_inicial`, `data_final`, `origem`) e paginação, consulta por `_id`, cadastro, atualização e exclusão. Toda leitura e gravação passa pelas funções de `odm.py` (`read_notas_doc`, `count_notas_doc`, `read_nota_doc`, `create_nota_doc`, `update_nota_doc`, `delete_nota_doc` e `validar_nota`), entregues por Mateus Almeida em `8e46051` e reutilizadas sem alteração. [API REST](../src/aplicacao/api_rest.py) · [Relatório de Mateus Almeida](mateus-almeida.md)
- Validou a entrada com Pydantic. Os modelos rejeitam campos fora do mapping (`extra="forbid"`, espelhando o `"dynamic": "strict"` do índice) e campos controlados pelo sistema (`id_nota`, `origem`). Também exigem nome e documento dos participantes e quantidade positiva nos itens, e calculam o total do item quando ele vem em branco. Os erros seguem o contrato do projeto: 422 para entrada inválida, 404 para nota inexistente e 503 para Elasticsearch indisponível.
- Entregou a página `/crud` em HTML, CSS e JavaScript, sem frameworks, com a paleta visual da página `/busca`: filtros, tabela paginada, detalhe da nota, formulário de cadastro e edição com itens dinâmicos, soma dos itens, confirmação antes de excluir e mensagens de sucesso e erro. [Página](../src/aplicacao/crud_web/)
- A edição preserva os vínculos com o relacional (`id_participante`, `id_produto`, `id_nota` e `origem`) no tipo original da carga inicial.
- Adicionou testes da API com o `TestClient` do FastAPI em índices temporários do Elasticsearch, apagados ao final de cada teste. [Testes da API](../tests/test_api_rest.py)

## Validação

A entrega está **pronta**. `python -m pytest` passou com 30 testes: 14 em `tests/test_api_rest.py` e 16 do desktop. Os testes da API cobrem o ciclo completo do CRUD, filtros, paginação, edição de nota vinda do relacional, 404, 422 e 503. O índice principal não foi usado nos testes.

A validação usou o Elasticsearch oficial 8.13.4, a mesma versão do Docker Compose, executado sem Docker e acessível só em `127.0.0.1:9200`. A carga inicial (`python -m src.integracao.integrador`) indexou 33.699 notas nesse nó temporário. O hash SHA-256 de `database/db_relacional` ficou igual antes e depois da carga. Uma verificação somente de leitura confirmou que as 33.699 notas passam na validação de edição da API. A página `/crud` carregou e listou as notas no Chrome.

**Pendências.**

- Repetir a validação com o Elasticsearch do Docker Compose. Na máquina de teste, o Docker Desktop 29.10.1 não iniciou nenhum container: eles ficam em "Starting". O registro mostra `vsock: dead network`, e o Windows informa a virtualização do firmware como desativada. Para corrigir, ative a virtualização na BIOS e configure o WSL2.
- Conferir manualmente no navegador o formulário de cadastro, edição e exclusão. A API dessas operações já está coberta pelos testes automatizados.

### Elasticsearch temporário sem Docker

Use este caminho apenas enquanto o Docker não funcionar. A pasta de extração é livre, fora do repositório.

```powershell
# Baixe e confira elasticsearch-8.13.4-windows-x86_64.zip e o .sha512 em artifacts.elastic.co; extraia o zip.
$env:ES_JAVA_OPTS = "-Xms512m -Xmx512m"
.\elasticsearch-8.13.4\bin\elasticsearch.bat -Ediscovery.type=single-node -Expack.security.enabled=false `
  -Enetwork.host=127.0.0.1 -Ehttp.port=9200 -Eingest.geoip.downloader.enabled=false `
  -Ecluster.routing.allocation.disk.threshold_enabled=false
```

- **Encerrar** — use `Ctrl+C` na janela do Elasticsearch ou finalize o processo `java.exe` dessa pasta. Apagar a pasta remove os dados do nó temporário.
- **Disco** — `cluster.routing.allocation.disk.threshold_enabled=false` foi necessário porque o disco estava com 94% de uso. Acima de 85%, o Elasticsearch não aloca índices novos e as requisições expiram.

[README](../README.md#divisão-por-integrante) · [Guia de responsabilidades](../guia_de_responsabilidades_da_equipe.md#integrante-5--backend-api-rest-json-e-camada-crud-documental)
