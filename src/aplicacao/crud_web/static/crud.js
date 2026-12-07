// Página /crud (integrante 5): painel de notas fiscais no Elasticsearch via API REST /crud/api/notas.
// JavaScript puro, sem dependências. Toda gravação/leitura passa pela API (que usa o odm.py).
"use strict";

const API = "/crud/api/notas";
const LIMITE_ELASTIC = 10000;               // o Elasticsearch não pagina além de from + size = 10.000
const $ = (seletor, raiz = document) => raiz.querySelector(seletor);
const $$ = (seletor, raiz = document) => [...raiz.querySelectorAll(seletor)];

// [E2 T5.2 T5.3 · MAPA DESTE ARQUIVO] REF-A: crud_web/static/crud.js (853 linhas contra 789), crud.html e crud.css. As três peças mudam JUNTAS (cada id do HTML é usado aqui).
// Resumo do que sai, entra e muda (cada ponto tem um comentário no lugar certo):
//   SAI     origem (selo, coluna, filtro, indicadores), tipo de pessoa, valor total digitado, "Usar soma", resumo de soma do formulário.
//   ENTRA   modo "informar ids" x "tudo do zero" (botão `btn-nova-zero`), campos de id de vendedor/comprador/produto com o nome ao lado, aviso de "já existe",
//           bloqueio de escrita fora do estado `ativa`, aviso "sincronizando", vigia do estado da integração.
//   MUDA    formulário de alteração lido de `/api/notas/{id}/edicao` (SQLite), erros 422 levados ao campo pelo `loc`.
// Campos novos no `estado` (REF-A): `modoZero: false`, `escrita: false`. `idEmEdicao` passa a guardar o `id_nota` NUMÉRICO e `notaOriginal` deixa de existir.
const estado = {
  offset: 0,
  limite: 20,
  total: 0,
  notas: [],
  carregando: false,
  idEmEdicao: null,      // null = cadastro; string = _id da nota em edição
  notaOriginal: null,    // preserva id_participante / id_produto da nota editada
  idDetalhe: null,
  idParaExcluir: null,
};

// ================================================================ formatação
const moeda = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const inteiro = new Intl.NumberFormat("pt-BR");
const decimal = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 4 });
const decimalMoeda = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const formatarMoeda = (v) => (v === null || v === undefined || v === "" || isNaN(Number(v)) ? "—" : moeda.format(Number(v)));
const formatarData = (d) => (d ? String(d).slice(0, 10).split("-").reverse().join("/") : "—");
const arred2 = (n) => Math.round((Number(n) + Number.EPSILON) * 100) / 100;
// [E2 T5.2 RN20] REMOVER (`tipo_pessoa` não existe mais no documento nem no formulário).
const tiposPessoa = { PF: "Pessoa física", PJ: "Pessoa jurídica" };

function el(tag, props = {}, ...filhos) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  for (const f of filhos.flat()) if (f !== null && f !== undefined && f !== false) e.append(f);
  return e;
}

function icone(nome) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-" + nome);
  svg.append(use);
  return svg;
}

// [E2 T5.2 RN17 RN20] REMOVER a função e todos os usos (`linhaNota`, `renderizarDetalhe`, `abrirFormulario`). Sem origem, toda nota nasce no SQLite. As classes `.selo-relacional/-elastico/-neutro` do CSS ficam sem uso.
function seloOrigem(origem) {
  if (origem === "relacional") return el("span", { class: "selo selo-relacional", text: "Relacional" });
  if (origem === "elastico") return el("span", { class: "selo selo-elastico", text: "Elasticsearch" });
  return el("span", { class: "selo selo-neutro", text: origem || "—" });
}

// ================================================================ API
class ErroApi extends Error {
  constructor(mensagem, status, detalhe) { super(mensagem); this.status = status; this.detalhe = detalhe; }
}

// Lê o "detail" do FastAPI: texto (HTTPException) ou lista de erros (validação pydantic).
function textoDoErro(detail, status) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((e) => traduzirErro(e)).join(" ");
  return `Erro HTTP ${status}.`;
}

async function chamarApi(url, opcoes = {}) {
  let resposta;
  try {
    resposta = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opcoes });
  } catch (_) {
    atualizarStatusServico(false, "Servidor inacessível");
    throw new ErroApi("Não foi possível comunicar com o servidor. Verifique sua conexão.", 0);
  }
  let corpo = null;
  try { corpo = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
  if (resposta.status === 503) atualizarStatusServico(false);
  else atualizarStatusServico(true);
  if (!resposta.ok) {
    const detalhe = corpo && corpo.detail;
    throw new ErroApi(textoDoErro(detalhe, resposta.status), resposta.status, detalhe);
  }
  return corpo;
}

function atualizarStatusServico(ok, texto) {
  const caixa = $("#status-servico");
  caixa.dataset.estado = ok ? "ok" : "erro";
  $("#status-texto").textContent = texto || (ok ? "Elasticsearch conectado" : "Elasticsearch indisponível");
}

// ================================================================ toasts
function notificar(tipo, titulo, mensagem = "") {
  const icones = { sucesso: "ok", erro: "erro", info: "alerta" };
  const toast = el("div", { class: `toast ${tipo}`, role: tipo === "erro" ? "alert" : "status" },
    icone(icones[tipo] || "alerta"),
    el("div", { class: "toast-texto" }, el("strong", { text: titulo }), mensagem ? el("span", { text: mensagem }) : null),
    el("button", { type: "button", class: "btn-icone", "aria-label": "Fechar notificação", onclick: () => fechar() }, icone("fechar")),
  );
  let encerrado = false;
  function fechar() {
    if (encerrado) return;
    encerrado = true;
    toast.classList.add("saindo");
    toast.addEventListener("animationend", () => toast.remove(), { once: true });
    setTimeout(() => toast.remove(), 400);
  }
  $("#toasts").append(toast);
  const tempo = tipo === "erro" ? 8000 : 4500;
  let timer = setTimeout(fechar, tempo);
  toast.addEventListener("mouseenter", () => clearTimeout(timer));
  toast.addEventListener("mouseleave", () => { timer = setTimeout(fechar, 2500); });
}

// ================================================================ indicadores
// [E2 T5.2 RN14 RN16] Os indicadores "Origem relacional" e "Criadas no Elasticsearch" saem. Entram "Integração" (estado) e "Pendentes de sincronização", lidos de `GET /integracao/api/estado`
// (`{estado, componentes, pendencias, falhas}`), com `aplicarIntegracao(s)`: `estado.escrita = s.estado === "ativa"`, `document.body.dataset.escrita`, aviso `#aviso-integracao`.
// Acrescente `vigiarIntegracao()` (setTimeout de 4 s) e chame-a no fim do arquivo. Elementos com classe `escrita` ficam desabilitados por CSS quando `body[data-escrita="0"]`.
async function carregarIndicadores() {
  const ids = ["#ind-total", "#ind-relacional", "#ind-elastico"];
  ids.forEach((id) => $(id).classList.add("carregando-texto"));
  const contar = (origem) => chamarApi(`${API}?limit=1${origem ? "&origem=" + origem : ""}`).then((r) => r.total);
  try {
    const [total, relacional, elastico] = await Promise.all([contar(), contar("relacional"), contar("elastico")]);
    $("#ind-total").textContent = inteiro.format(total);
    $("#ind-relacional").textContent = inteiro.format(relacional);
    $("#ind-elastico").textContent = inteiro.format(elastico);
    $("#ind-relacional-pct").textContent = total
      ? `${decimal.format(arred2((relacional / total) * 100))}% do total, vindas do SQLite`
      : "carregadas do SQLite";
  } catch (_) {
    ids.forEach((id) => { $(id).textContent = "—"; });
  } finally {
    ids.forEach((id) => $(id).classList.remove("carregando-texto"));
  }
}

function atualizarIndicadorPagina() {
  if (!estado.notas.length) {
    $("#ind-valor-pagina").textContent = formatarMoeda(0);
    $("#ind-valor-nota").textContent = "nenhuma nota exibida";
    return;
  }
  const soma = estado.notas.reduce((s, n) => s + (Number(n.valor_total) || 0), 0);
  $("#ind-valor-pagina").textContent = formatarMoeda(soma);
  $("#ind-valor-nota").textContent = `soma das ${estado.notas.length} notas exibidas`;
}

// ================================================================ READ (lista)
// [E2 T5.2] Remover `origem: $("#f-origem").value`, o `change` do `#f-origem` (final do arquivo) e o texto "ou a origem selecionada" da mensagem de lista vazia.
// A listagem continua vindo do Elasticsearch (GET /crud/api/notas) e o filtro de texto passa a achar também o id da nota (T5.3, ver odm._query_filtros).
function lerFiltros() {
  return {
    texto: $("#f-texto").value.trim(),
    data_inicial: $("#f-data-ini").value,
    data_final: $("#f-data-fim").value,
    origem: $("#f-origem").value,
  };
}
const haFiltros = () => Object.values(lerFiltros()).some(Boolean);

function parametrosConsulta() {
  const p = new URLSearchParams({ limit: estado.limite, offset: estado.offset });
  for (const [chave, valor] of Object.entries(lerFiltros())) if (valor) p.set(chave, valor);
  return p;
}

function mostrarCarregando(ativo) {
  estado.carregando = ativo;
  $("#tabela-area").setAttribute("aria-busy", String(ativo));
  $("#carregando").hidden = !ativo || !estado.notas.length;
  if (ativo && !estado.notas.length) renderizarEsqueleto();
  $("#btn-recarregar").disabled = ativo;
}

function renderizarEsqueleto() {
  const larguras = ["50%", "70%", "85%", "85%", "40%", "70%", "60%", "60%"];
  const linhas = Array.from({ length: 6 }, () =>
    el("tr", { class: "linha-esqueleto" }, larguras.map((w) => el("td", {}, el("span", { class: "esqueleto", style: `width:${w}` })))));
  $("#tabela").replaceChildren(...linhas);
}

async function carregarLista() {
  if (!validarFiltros()) return;
  mostrarCarregando(true);
  try {
    const dados = await chamarApi(`${API}?${parametrosConsulta()}`);
    estado.total = dados.total;
    estado.notas = dados.notas;
    renderizarLista();
  } catch (erro) {
    estado.total = 0;
    estado.notas = [];
    renderizarErroLista(erro);
    notificar("erro", "Não foi possível carregar as notas", erro.message);
  } finally {
    mostrarCarregando(false);
    atualizarPaginacao();
    atualizarIndicadorPagina();
  }
}

function validarFiltros() {
  const { data_inicial: ini, data_final: fim } = lerFiltros();
  const erro = $("#erro-filtros");
  const invalido = ini && fim && ini > fim;
  $("#f-data-ini").setAttribute("aria-invalid", String(Boolean(invalido)));
  $("#f-data-fim").setAttribute("aria-invalid", String(Boolean(invalido)));
  erro.hidden = !invalido;
  erro.textContent = invalido ? "A data inicial não pode ser posterior à data final." : "";
  return !invalido;
}

function renderizarLista() {
  const corpo = $("#tabela");
  if (!estado.notas.length) {
    const comFiltro = haFiltros();
    corpo.replaceChildren(el("tr", {}, el("td", { class: "estado-vazio", colSpan: 8 },
      el("span", { class: "icone-grande" }, icone("vazio")),
      el("h3", { text: comFiltro ? "Nenhuma nota corresponde aos filtros" : "Nenhuma nota fiscal cadastrada" }),
      el("p", { text: comFiltro
        ? "Revise os termos de busca, o período ou a origem selecionada e tente novamente."
        : "Cadastre a primeira nota fiscal para começar a acompanhar as operações." }),
      el("div", { class: "botoes" },
        comFiltro ? el("button", { type: "button", class: "btn btn-secundario", text: "Limpar filtros", onclick: limparFiltros }) : null,
        el("button", { type: "button", class: "btn btn-primario", onclick: () => abrirFormulario() }, icone("mais"), "Nova nota fiscal")),
    )));
    return;
  }
  corpo.replaceChildren(...estado.notas.map(linhaNota));
}

// [E2 T5.2 RN14] Remova a célula de origem (a tabela passa de 8 para 7 colunas: ajuste `colSpan: 8` em 2 lugares e o array `larguras` do esqueleto). Os botões Editar/Excluir ganham a classe `escrita`
// e, no REF-A, um terceiro botão "Alterar tudo do zero" (`editarNota(id, true)`). `editarNota` e `pedirExclusao` começam com `if (!exigirEscrita()) return;`.
function linhaNota(n) {
  const v = n.vendedor || {};
  const c = n.comprador || {};
  const qtdItens = (n.itens || []).length;
  return el("tr", { class: "linha-nota" },
    el("td", { class: "td-id", "data-rotulo": "Nota" }, el("span", { class: "id-nota", title: n._id, text: n._id })),
    el("td", { class: "td-data", "data-rotulo": "Emissão" }, el("span", { class: "data", text: formatarData(n.data_emissao) })),
    el("td", { class: "td-vendedor", "data-rotulo": "Vendedor" }, pessoa(v)),
    el("td", { class: "td-comprador", "data-rotulo": "Comprador" }, pessoa(c)),
    el("td", { class: "num td-itens", "data-rotulo": "Itens", text: inteiro.format(qtdItens) }),
    el("td", { class: "num td-valor", "data-rotulo": "Valor total" }, el("span", { class: "valor", text: formatarMoeda(n.valor_total) })),
    el("td", { class: "td-origem", "data-rotulo": "Origem" }, seloOrigem(n.origem)),
    el("td", { class: "td-acoes" }, el("div", { class: "acoes" },
      botaoAcao("ver", `Visualizar nota ${n._id}`, () => verNota(n._id)),
      botaoAcao("editar", `Editar nota ${n._id}`, () => editarNota(n._id)),
      botaoAcao("excluir", `Excluir nota ${n._id}`, () => pedirExclusao(n), "perigo"),
    )),
  );
}

function pessoa(p) {
  return el("div", { class: "pessoa" },
    el("strong", { text: p.nome || "—", title: p.nome || "" }),
    el("small", { text: p.documento || "Documento não informado" }));
}

function botaoAcao(nomeIcone, rotulo, acao, classeExtra = "") {
  return el("button", { type: "button", class: `btn-icone ${classeExtra}`, title: rotulo, "aria-label": rotulo, onclick: acao }, icone(nomeIcone));
}

function renderizarErroLista(erro) {
  $("#tabela").replaceChildren(el("tr", {}, el("td", { class: "estado-vazio erro", colSpan: 8 },
    el("span", { class: "icone-grande" }, icone("erro")),
    el("h3", { text: erro.status === 503 ? "Elasticsearch indisponível" : "Não foi possível carregar as notas" }),
    el("p", { text: erro.message }),
    el("div", { class: "botoes" },
      el("button", { type: "button", class: "btn btn-primario", onclick: () => carregarLista() }, icone("recarregar"), "Tentar novamente")),
  )));
}

// ================================================================ paginação
function paginaMaxima() {
  const alcancavel = Math.min(estado.total, LIMITE_ELASTIC);
  return Math.max(1, Math.ceil(alcancavel / estado.limite));
}

function irParaPagina(pagina) {
  const alvo = Math.min(Math.max(1, pagina), paginaMaxima());
  estado.offset = (alvo - 1) * estado.limite;
  carregarLista();
  $("#titulo-tabela").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function atualizarPaginacao() {
  const { total, offset, limite } = estado;
  const inicio = total ? offset + 1 : 0;
  const fim = Math.min(offset + limite, total);
  const info = $("#info-pagina");
  info.replaceChildren();
  if (total) info.append("Mostrando ", el("strong", { text: `${inteiro.format(inicio)}–${inteiro.format(fim)}` }),
    " de ", el("strong", { text: inteiro.format(total) }), total === 1 ? " nota" : " notas");
  else info.textContent = "Nenhum resultado";
  $("#resumo-consulta").textContent = haFiltros()
    ? `${inteiro.format(total)} resultado(s) para os filtros aplicados`
    : `${inteiro.format(total)} nota(s) no índice, das mais recentes para as mais antigas`;

  const atual = Math.floor(offset / limite) + 1;
  const ultima = paginaMaxima();
  const botoes = [
    botaoPagina(icone("esq2"), 1, atual === 1, "Primeira página"),
    botaoPagina(icone("esq"), atual - 1, atual === 1, "Página anterior"),
  ];
  for (const p of janelaPaginas(atual, ultima)) {
    if (p === "…") botoes.push(el("span", { class: "reticencias", "aria-hidden": "true", text: "…" }));
    else {
      const b = botaoPagina(inteiro.format(p), p, false, `Página ${p}`);
      b.classList.add("numero");
      if (p === atual) { b.classList.add("atual"); b.setAttribute("aria-current", "page"); }
      botoes.push(b);
    }
  }
  botoes.push(botaoPagina(icone("dir"), atual + 1, atual >= ultima, "Próxima página"),
              botaoPagina(icone("dir2"), ultima, atual >= ultima, "Última página"));
  $("#paginacao-botoes").replaceChildren(...botoes);
  $("#aviso-limite").hidden = total <= LIMITE_ELASTIC;
}

function botaoPagina(conteudo, pagina, desabilitado, rotulo) {
  return el("button", { type: "button", class: "pagina", disabled: desabilitado || estado.carregando,
                        "aria-label": rotulo, title: rotulo, onclick: () => irParaPagina(pagina) }, conteudo);
}

function janelaPaginas(atual, ultima) {
  const paginas = new Set([1, ultima, atual, atual - 1, atual + 1]);
  const lista = [...paginas].filter((p) => p >= 1 && p <= ultima).sort((a, b) => a - b);
  const saida = [];
  lista.forEach((p, i) => { if (i && p - lista[i - 1] > 1) saida.push("…"); saida.push(p); });
  return saida;
}

function limparFiltros() {
  $("#form-filtros").reset();
  estado.offset = 0;
  validarFiltros();
  carregarLista();
}

// ================================================================ modais (utilitários)
function abrirModal(modal) {
  if (!modal.open) modal.showModal();
}
function fecharModal(modal) {
  if (modal.open) modal.close();
}
$$("dialog").forEach((modal) => {
  modal.addEventListener("click", (e) => {                  // clique no fundo fecha
    if (e.target === modal) fecharModal(modal);
  });
  $$("[data-fechar]", modal).forEach((b) => b.addEventListener("click", () => fecharModal(modal)));
});

function definirOcupado(botao, ocupado) {
  botao.disabled = ocupado;
  const spinner = $(".spinner", botao);
  if (spinner) spinner.hidden = !ocupado;
}

// ================================================================ READ (detalhe)
async function verNota(id) {
  try {
    const nota = await chamarApi(`${API}/${encodeURIComponent(id)}`);
    estado.idDetalhe = id;
    renderizarDetalhe(nota);
    abrirModal($("#modal-detalhe"));
  } catch (erro) {
    notificar("erro", "Não foi possível abrir a nota", erro.message);
    if (erro.status === 404) carregarLista();
  }
}

// [E2 T5.2 RN20] Remover o chip "Origem" e a linha "Tipo:" do participante; trocar "Código no relacional" por "Id do participante". O detalhe vem do Elasticsearch (pode estar alguns segundos atrasado).
// No rodapé do modal entra `btn-detalhe-editar-zero` (REF-A crud.html linha 319).
function renderizarDetalhe(n) {
  $("#titulo-detalhe").textContent = `Nota fiscal ${n._id}`;
  $("#subtitulo-detalhe").textContent = `Emitida em ${formatarData(n.data_emissao)}`;
  const itens = n.itens || [];
  const somaItens = itens.reduce((s, i) => s + (Number(i.valor_total) || 0), 0);

  const cartao = (titulo, nomeIcone, p = {}) => el("section", { class: "cartao-pessoa" },
    el("h3", {}, icone(nomeIcone), titulo),
    el("p", { text: p.nome || "—" }),
    el("small", { text: `Documento: ${p.documento || "não informado"}` }),
    el("small", { text: `Tipo: ${tiposPessoa[p.tipo_pessoa] || "não informado"}` }),
    p.id_participante !== undefined && p.id_participante !== null
      ? el("small", { text: `Código no relacional: ${p.id_participante}` }) : null);

  const tabelaItens = itens.length
    ? el("table", { class: "tabela" },
        el("thead", {}, el("tr", {},
          ["Produto", "GTIN", "Unidade"].map((t) => el("th", { scope: "col", text: t })),
          ["Quantidade", "Valor unitário", "Total"].map((t) => el("th", { scope: "col", class: "num", text: t })))),
        el("tbody", {}, itens.map((i) => el("tr", {},
          el("td", { text: i.nome_produto || "—" }),
          el("td", { text: i.gtin || "—" }),
          el("td", { text: i.unidade || "—" }),
          el("td", { class: "num", text: isNaN(Number(i.quantidade)) ? String(i.quantidade ?? "—") : decimal.format(Number(i.quantidade)) }),
          el("td", { class: "num", text: formatarMoeda(i.valor_unitario) }),
          el("td", { class: "num", text: formatarMoeda(i.valor_total) })))))
    : el("p", { class: "itens-vazio" }, icone("produto"), "Esta nota não possui itens.");

  $("#corpo-detalhe").replaceChildren(
    el("div", { class: "detalhe-cabecalho" },
      el("div", { class: "detalhe-chip destaque" }, el("span", { text: "Valor total" }), el("strong", { text: formatarMoeda(n.valor_total) })),
      el("div", { class: "detalhe-chip" }, el("span", { text: "Emissão" }), el("strong", { text: formatarData(n.data_emissao) })),
      el("div", { class: "detalhe-chip" }, el("span", { text: "Origem" }), seloOrigem(n.origem)),
      el("div", { class: "detalhe-chip" }, el("span", { text: "Soma dos itens" }), el("strong", { text: formatarMoeda(somaItens) })),
    ),
    el("div", { class: "grade grade-2" }, cartao("Vendedor", "vendedor", n.vendedor), cartao("Comprador", "comprador", n.comprador)),
    el("section", { class: "tabela-itens" }, el("h3", { text: `Produtos e itens (${itens.length})` }), tabelaItens),
  );
}

$("#btn-detalhe-editar").addEventListener("click", () => {
  fecharModal($("#modal-detalhe"));
  if (estado.idDetalhe) editarNota(estado.idDetalhe);
});

// ================================================================ formulário (CREATE / UPDATE)
let contadorItens = 0;

// [E2 T5.2 RN02 RN03 RN08 RN09 · REF-A crud.js linhas 422 a 580] Cada linha de item passa a ter: Id do produto (+ nome ao lado, via GET /crud/api/produtos/{id}), Quantidade, Valor unitário
// e, SÓ no modo "do zero", Nome/GTIN/Unidade (que ficam desabilitados e limpos enquanto houver id; aviso de GTIN parecido com botão "Usar este id").
// NENHUM campo de total aparece (nem por item nem da nota): some `totalDaLinha`, `atualizarResumo`, `atualizarItens` e o botão `#btn-somar` junto com `#n-valor`, `#aviso-total`, `#r-soma`.
// Quantidade e valor unitário em `<input type="number" step="any">` (não `0.01`: 10,555 é válido). A classe das linhas muda de `.item` para `.linha-item` em TODO o arquivo.
function campoItem(classe, rotulo, input, idErro) {
  return el("div", { class: `campo ${classe}` },
    el("label", { for: input.id, text: rotulo }), input, el("p", { class: "erro-campo", id: idErro }));
}

function adicionarItem(item = {}, focar = false) {
  const n = ++contadorItens;
  const criar = (nome, props) => el("input", { id: `item-${n}-${nome}`, name: nome, "aria-describedby": `erro-item-${n}-${nome}`, ...props });
  const entradas = {
    nome_produto: criar("nome_produto", { type: "text", maxLength: 100, autocomplete: "off", placeholder: "Descrição do produto" }),
    gtin: criar("gtin", { type: "text", maxLength: 20, autocomplete: "off", inputMode: "numeric", placeholder: "Opcional" }),
    unidade: criar("unidade", { type: "text", maxLength: 20, autocomplete: "off", placeholder: "UN, KG…" }),
    quantidade: criar("quantidade", { type: "number", min: "0", step: "any", inputMode: "decimal" }),
    valor_unitario: criar("valor_unitario", { type: "number", min: "0", step: "0.01", inputMode: "decimal" }),
    valor_total: criar("valor_total", { type: "number", min: "0", step: "0.01", inputMode: "decimal", placeholder: "Automático" }),
  };
  for (const [nome, input] of Object.entries(entradas)) {
    const valor = item[nome];
    input.value = valor === null || valor === undefined ? "" : valor;
  }
  const linha = el("div", { class: "item" },
    el("span", { class: "item-numero", "aria-hidden": "true" }),
    campoItem("campo-produto", "Produto", entradas.nome_produto, `erro-item-${n}-nome_produto`),
    campoItem("campo-gtin", "GTIN", entradas.gtin, `erro-item-${n}-gtin`),
    campoItem("campo-unidade", "Unidade *", entradas.unidade, `erro-item-${n}-unidade`),
    campoItem("campo-qtd", "Quantidade *", entradas.quantidade, `erro-item-${n}-quantidade`),
    campoItem("campo-unit", "Valor unitário *", entradas.valor_unitario, `erro-item-${n}-valor_unitario`),
    campoItem("campo-total", "Total do item", entradas.valor_total, `erro-item-${n}-valor_total`),
    el("button", { type: "button", class: "btn-icone perigo", title: "Remover produto", "aria-label": "Remover produto",
                   onclick: () => { linha.remove(); atualizarItens(); } }, icone("excluir")),
  );
  linha.idProduto = item.id_produto ?? null;   // guarda o valor original (inteiro no relacional)
  linha.addEventListener("input", (e) => { limparErro(e.target); atualizarResumo(); });
  $("#itens").append(linha);
  atualizarItens();
  if (focar) entradas.nome_produto.focus();
}

function atualizarItens() {
  const linhas = $$("#itens .item");
  linhas.forEach((linha, i) => {
    $(".item-numero", linha).textContent = i + 1;
    $(".btn-icone", linha).setAttribute("aria-label", `Remover produto ${i + 1}`);
  });
  $("#itens-vazio").hidden = linhas.length > 0;
  atualizarResumo();
}

function totalDaLinha(linha) {
  const v = (nome) => $(`[name="${nome}"]`, linha).value;
  if (v("valor_total") !== "") return Number(v("valor_total")) || 0;
  return arred2((Number(v("quantidade")) || 0) * (Number(v("valor_unitario")) || 0));
}

function atualizarResumo() {
  const linhas = $$("#itens .item");
  let soma = 0;
  for (const linha of linhas) {
    const total = totalDaLinha(linha);
    soma += total;
    const campoTotal = $('[name="valor_total"]', linha);
    campoTotal.placeholder = total ? decimalMoeda.format(total) : "Automático";   // valor calculado como dica
  }
  soma = arred2(soma);
  $("#r-qtd-itens").textContent = inteiro.format(linhas.length);
  $("#r-soma").textContent = formatarMoeda(soma);
  const aviso = $("#aviso-total");
  const informado = $("#n-valor").value;
  const diverge = linhas.length && informado !== "" && Math.abs(Number(informado) - soma) >= 0.005;
  aviso.hidden = !diverge;
  aviso.textContent = diverge
    ? `O valor informado difere da soma dos itens (${formatarMoeda(soma)}) em ${formatarMoeda(Math.abs(Number(informado) - soma))}.`
    : "";
  return soma;
}

// [E2 T5.2 RN02] Nova assinatura `abrirFormulario(nota = null, zero = false)`. `nota` vem do `/edicao` (SQLite) com `vendedor.id_participante`/`comprador.id_participante` e itens com `id_produto`.
// No modo padrão só ids (os campos de nome/documento ficam ocultos: `form.classList.toggle("modo-zero", zero)`); no modo zero, id OU dados. Ao abrir, chame `sincronizarPessoa` para mostrar o nome do id já preenchido.
function abrirFormulario(nota = null) {
  estado.idEmEdicao = nota ? nota._id : null;
  estado.notaOriginal = nota;
  const form = $("#form-nota");
  form.reset();
  limparErros();
  $("#itens").replaceChildren();
  contadorItens = 0;

  $("#titulo-form").textContent = nota ? `Editar nota fiscal ${nota._id}` : "Nova nota fiscal";
  $("#subtitulo-form").textContent = nota
    ? "Altere os dados necessários. Os itens informados substituem os atuais."
    : "Preencha os dados abaixo. Campos com * são obrigatórios.";
  $("#n-id").textContent = nota ? nota._id : "Gerado automaticamente";
  $("#n-origem").replaceChildren(seloOrigem(nota ? nota.origem : "elastico"));
  $("#btn-salvar .rotulo-btn").textContent = nota ? "Salvar alterações" : "Cadastrar nota fiscal";

  if (nota) {
    $("#n-data").value = nota.data_emissao ? String(nota.data_emissao).slice(0, 10) : "";
    $("#n-valor").value = nota.valor_total ?? "";
    for (const [prefixo, papel] of [["v", "vendedor"], ["c", "comprador"]]) {
      const p = nota[papel] || {};
      $(`#${prefixo}-nome`).value = p.nome || "";
      $(`#${prefixo}-documento`).value = p.documento || "";
      $(`#${prefixo}-tipo`).value = p.tipo_pessoa || "";
    }
    (nota.itens || []).forEach((item) => adicionarItem(item));
  } else {
    adicionarItem();
  }
  atualizarItens();
  abrirModal($("#modal-form"));
  $(".modal-corpo", $("#modal-form")).scrollTop = 0;
  $("#n-data").focus();
}

// [E2 T5.2 RN14] Trocar a URL para `${API}/${encodeURIComponent(id)}/edicao`. Ler do Elasticsearch aqui faria o usuário editar uma versão que pode estar atrasada em relação ao SQLite.
async function editarNota(id) {
  try {
    abrirFormulario(await chamarApi(`${API}/${encodeURIComponent(id)}`));
  } catch (erro) {
    notificar("erro", "Não foi possível carregar a nota para edição", erro.message);
    if (erro.status === 404) carregarLista();
  }
}

// ---------------------------------------------------------------- validação próxima aos campos
function erroDoCampo(input) {
  const id = (input.getAttribute("aria-describedby") || "").split(" ")[0];
  return id ? document.getElementById(id) : null;
}

function marcarErro(input, mensagem) {
  input.setAttribute("aria-invalid", "true");
  const alvo = erroDoCampo(input);
  if (alvo) { alvo.replaceChildren(icone("erro"), mensagem); }
}

function limparErro(input) {
  if (!input || !input.hasAttribute || !input.hasAttribute("aria-invalid")) return;
  input.removeAttribute("aria-invalid");
  const alvo = erroDoCampo(input);
  if (alvo) alvo.replaceChildren();
}

function limparErros() {
  $$("#form-nota [aria-invalid]").forEach(limparErro);
  $("#alerta-form").hidden = true;
}

// Mesmas regras do modelo pydantic da API, para o usuário ver o erro antes de enviar.
// [E2 T5.2 CA01 CA02 CA07] Regras do cliente (o servidor repete todas): data; vendedor e comprador (id válido > 0, OU, no modo zero, nome + documento); pelo menos 1 item; por item id_produto (ou, no modo zero,
// nome + unidade), quantidade > 0 e valor unitário >= 0. NÃO valide total. Se não houver item, `erros.push(null)` e a mensagem "A nota precisa de pelo menos um item." (não há campo para focar).
function validarFormulario() {
  limparErros();
  const erros = [];
  const exigir = (input, condicao, mensagem) => { if (!condicao) { marcarErro(input, mensagem); erros.push(input); } };
  const vazio = (input) => input.value.trim() === "";
  const numero = (input) => (input.value === "" ? NaN : Number(input.value));

  exigir($("#n-data"), !vazio($("#n-data")), "Informe a data de emissão.");
  const valor = numero($("#n-valor"));
  exigir($("#n-valor"), !isNaN(valor), "Informe o valor total da nota.");
  if (!isNaN(valor)) exigir($("#n-valor"), valor >= 0, "O valor total não pode ser negativo.");

  for (const [prefixo, papel] of [["v", "vendedor"], ["c", "comprador"]]) {
    exigir($(`#${prefixo}-nome`), !vazio($(`#${prefixo}-nome`)), `Informe o nome do ${papel}.`);
    exigir($(`#${prefixo}-documento`), !vazio($(`#${prefixo}-documento`)), `Informe o CPF ou CNPJ do ${papel}.`);
  }

  for (const linha of $$("#itens .item")) {
    const campo = (nome) => $(`[name="${nome}"]`, linha);
    exigir(campo("unidade"), !vazio(campo("unidade")), "Informe a unidade.");
    const qtd = numero(campo("quantidade"));
    exigir(campo("quantidade"), !isNaN(qtd) && qtd > 0, isNaN(qtd) ? "Informe a quantidade." : "Deve ser maior que zero.");
    const unit = numero(campo("valor_unitario"));
    exigir(campo("valor_unitario"), !isNaN(unit) && unit >= 0, isNaN(unit) ? "Informe o valor unitário." : "Não pode ser negativo.");
    const tot = numero(campo("valor_total"));
    if (campo("valor_total").value !== "") exigir(campo("valor_total"), tot >= 0, "Não pode ser negativo.");
  }
  if (erros.length) {
    mostrarAlertaForm(erros.length === 1 ? "Corrija o campo destacado." : `Corrija os ${erros.length} campos destacados.`);
    erros[0].focus();
  }
  return erros.length === 0;
}

function mostrarAlertaForm(texto) {
  const alerta = $("#alerta-form");
  alerta.replaceChildren(icone("erro"), el("span", { text: texto }));
  alerta.hidden = false;
}

// Erros 422 do pydantic trazem "loc" (ex.: ["body","itens",0,"quantidade"]): leva cada erro ao campo.
// [E2 T5.2 CA02] `camposNota` perde `valor_total`; `camposPessoa` perde `tipo_pessoa`. `campoDoErro(loc)` passa a tratar: `loc[0]` = "vendedor"/"comprador" (campo `id` se `loc[1]` não for nome/documento),
// `loc[0] === "itens"` com `loc[1]` = posição da linha e o último elemento do `loc` = nome do campo (`id_produto` quando for "produto"/"itens"). Mapa de mensagens: acrescente `too_short` (sem item),
// `int_parsing`, e `extra_forbidden` = "os totais são calculados pelo sistema"; apague `float_*` e `literal_error`.
const camposNota = { data_emissao: "#n-data", valor_total: "#n-valor" };
const camposPessoa = { nome: "nome", documento: "documento", tipo_pessoa: "tipo" };

function traduzirErro(e) {
  const mapa = {
    missing: "Campo obrigatório.",
    string_too_short: "Campo obrigatório.",
    string_too_long: "Texto maior que o permitido.",
    greater_than: "Deve ser maior que zero.",
    greater_than_equal: "Não pode ser negativo.",
    date_from_datetime_parsing: "Data inválida.",
    date_parsing: "Data inválida.",
    date_type: "Data inválida.",
    float_parsing: "Número inválido.",
    float_type: "Número inválido.",
    extra_forbidden: "Campo não permitido.",
    literal_error: "Valor não permitido.",
  };
  return mapa[e.type] || e.msg || "Valor inválido.";
}

function campoDoErro(loc) {
  const caminho = (loc || []).filter((p) => p !== "body");
  if (caminho.length === 1 && camposNota[caminho[0]]) return $(camposNota[caminho[0]]);
  if ((caminho[0] === "vendedor" || caminho[0] === "comprador") && camposPessoa[caminho[1]])
    return $(`#${caminho[0][0]}-${camposPessoa[caminho[1]]}`);
  if (caminho[0] === "itens" && Number.isInteger(caminho[1])) {
    const linha = $$("#itens .item")[caminho[1]];
    return linha ? $(`[name="${caminho[2]}"]`, linha) : null;
  }
  return null;
}

function mostrarErrosServidor(erro) {
  if (!Array.isArray(erro.detalhe)) { mostrarAlertaForm(erro.message); return; }
  const soltos = [];
  let primeiro = null;
  for (const e of erro.detalhe) {
    const input = campoDoErro(e.loc);
    if (input && input.tagName === "INPUT") { marcarErro(input, traduzirErro(e)); primeiro = primeiro || input; }
    else soltos.push(traduzirErro(e));
  }
  mostrarAlertaForm(soltos.length ? soltos.join(" ") : "O servidor recusou alguns campos. Verifique os itens destacados.");
  if (primeiro) primeiro.focus();
}

// ---------------------------------------------------------------- envio
const valorOuNulo = (v) => (v === "" ? null : v);
const numeroOuNulo = (v) => (v === "" ? null : Number(v));

// [E2 T5.2 RN02 RN09] Troque por `lerPessoa(prefixo)`: com id preenchido envia SÓ `{id_participante: Number(id)}`; senão `{nome, documento}`. O item envia `{id_produto: Number, quantidade, valor_unitario}` (texto)
// ou `{produto: {nome_produto, gtin|null, unidade}, quantidade, valor_unitario}`. O corpo NÃO leva `valor_total`, `tipo_pessoa` nem `origem`: a API recusa campos extras (422).
function lerParticipante(prefixo, papel) {
  const original = (estado.notaOriginal && estado.notaOriginal[papel]) || {};
  return {
    id_participante: original.id_participante ?? null,   // mantém o vínculo com o relacional
    nome: $(`#${prefixo}-nome`).value.trim(),
    documento: $(`#${prefixo}-documento`).value.trim(),
    tipo_pessoa: valorOuNulo($(`#${prefixo}-tipo`).value),
  };
}

function lerFormulario() {
  const itens = $$("#itens .item").map((linha) => {
    const v = (nome) => $(`[name="${nome}"]`, linha).value.trim();
    return {
      id_produto: linha.idProduto,
      nome_produto: valorOuNulo(v("nome_produto")),
      gtin: valorOuNulo(v("gtin")),
      unidade: v("unidade"),
      quantidade: numeroOuNulo(v("quantidade")),
      valor_unitario: numeroOuNulo(v("valor_unitario")),
      valor_total: numeroOuNulo(v("valor_total")),
    };
  });
  return {
    data_emissao: valorOuNulo($("#n-data").value),
    valor_total: numeroOuNulo($("#n-valor").value),
    vendedor: lerParticipante("v", "vendedor"),
    comprador: lerParticipante("c", "comprador"),
    itens,
  };
}

// [E2 T5.2 RN14 RN15] Depois do 201/200: `notificar` e `acompanharSincronizacao(resposta.id_nota)`, que faz polling de `GET /crud/api/notas/{id}/situacao` a cada ~1,5 s (máx. 40 vezes), mostra
// "Sincronizando…" em `#sync-status` e, ao ver `sincronizada`, recarrega lista e indicadores; em `falha` avisa para ver /integracao. A nota aparece na lista (que vem do Elasticsearch)
// só depois da sincronização: NÃO insira a linha na tabela por conta própria. `if (!exigirEscrita() || !validarFormulario()) return;`. O mesmo polling vale para a exclusão.
async function salvar(evento) {
  evento.preventDefault();
  if (!validarFormulario()) return;
  const botao = $("#btn-salvar");
  definirOcupado(botao, true);
  const editando = estado.idEmEdicao;
  try {
    const nota = lerFormulario();
    const resposta = editando
      ? await chamarApi(`${API}/${encodeURIComponent(editando)}`, { method: "PUT", body: JSON.stringify(nota) })
      : await chamarApi(API, { method: "POST", body: JSON.stringify(nota) });
    fecharModal($("#modal-form"));
    if (!editando) estado.offset = 0;
    notificar("sucesso", resposta.mensagem, `Nota ${resposta._id}`);
    await Promise.all([carregarLista(), carregarIndicadores()]);
  } catch (erro) {
    if (erro.status === 422) mostrarErrosServidor(erro);
    else if (erro.status === 404) {
      fecharModal($("#modal-form"));
      notificar("erro", "A nota não existe mais", erro.message);
      carregarLista();
    } else {
      mostrarAlertaForm(erro.message);
      notificar("erro", "Não foi possível salvar a nota", erro.message);
    }
  } finally {
    definirOcupado(botao, false);
  }
}

// ================================================================ DELETE
function pedirExclusao(nota) {
  estado.idParaExcluir = nota._id;
  const texto = $("#texto-excluir");
  texto.replaceChildren("A nota ", el("strong", { text: nota._id }),
    ` de ${formatarData(nota.data_emissao)}, emitida por `, el("strong", { text: (nota.vendedor || {}).nome || "—" }),
    ", no valor de ", el("strong", { text: formatarMoeda(nota.valor_total) }), ", será removida do Elasticsearch.");
  abrirModal($("#modal-excluir"));
}

async function confirmarExclusao() {
  const id = estado.idParaExcluir;
  if (!id) return;
  const botao = $("#btn-confirmar-exclusao");
  definirOcupado(botao, true);
  try {
    const resposta = await chamarApi(`${API}/${encodeURIComponent(id)}`, { method: "DELETE" });
    fecharModal($("#modal-excluir"));
    if (estado.notas.length === 1 && estado.offset > 0) estado.offset = Math.max(0, estado.offset - estado.limite);
    notificar("sucesso", resposta.mensagem, `Nota ${id}`);
    await Promise.all([carregarLista(), carregarIndicadores()]);
  } catch (erro) {
    fecharModal($("#modal-excluir"));
    notificar("erro", "Não foi possível excluir a nota", erro.message);
    if (erro.status === 404) carregarLista();
  } finally {
    definirOcupado(botao, false);
    estado.idParaExcluir = null;
  }
}

// ================================================================ menu lateral (telas pequenas)
function alternarMenu(abrir) {
  const lateral = $("#lateral");
  lateral.classList.toggle("aberta", abrir);
  $("#cortina").hidden = !abrir;
  $("#btn-menu").setAttribute("aria-expanded", String(abrir));
  $("#btn-menu").setAttribute("aria-label", abrir ? "Fechar menu" : "Abrir menu");
}

// ================================================================ eventos
$("#form-filtros").addEventListener("submit", (e) => { e.preventDefault(); estado.offset = 0; carregarLista(); });
$("#btn-limpar").addEventListener("click", limparFiltros);
$("#f-data-ini").addEventListener("change", validarFiltros);
$("#f-data-fim").addEventListener("change", validarFiltros);
$("#f-origem").addEventListener("change", () => { estado.offset = 0; carregarLista(); });
$("#por-pagina").addEventListener("change", (e) => { estado.limite = Number(e.target.value); estado.offset = 0; carregarLista(); });
$("#btn-recarregar").addEventListener("click", () => { carregarLista(); carregarIndicadores(); });
$("#btn-nova").addEventListener("click", () => abrirFormulario());
$("#btn-add-item").addEventListener("click", () => adicionarItem({}, true));
$("#btn-somar").addEventListener("click", () => {
  $("#n-valor").value = atualizarResumo().toFixed(2);
  limparErro($("#n-valor"));
  atualizarResumo();
});
$("#form-nota").addEventListener("input", (e) => {
  if (e.target.closest(".item")) return;           // itens tratam o próprio evento
  limparErro(e.target);
  if (e.target.id === "n-valor") atualizarResumo();
});
$("#form-nota").addEventListener("submit", salvar);
$("#btn-confirmar-exclusao").addEventListener("click", confirmarExclusao);
$("#btn-menu").addEventListener("click", () => alternarMenu(!$("#lateral").classList.contains("aberta")));
$("#cortina").addEventListener("click", () => alternarMenu(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#lateral").classList.contains("aberta")) alternarMenu(false); });
window.matchMedia("(min-width: 1201px)").addEventListener("change", (m) => { if (m.matches) alternarMenu(false); });

carregarLista();
carregarIndicadores();
