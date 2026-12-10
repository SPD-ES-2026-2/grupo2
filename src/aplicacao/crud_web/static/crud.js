// Página /crud (integrante 5): painel de notas fiscais no Elasticsearch via API REST /crud/api/notas.
// JavaScript puro, sem dependências. Toda gravação/leitura passa pela API (que usa o odm.py).
"use strict";

const API = "/crud/api/notas";
const LIMITE_ELASTIC = 10000;               // o Elasticsearch não pagina além de from + size = 10.000
const $ = (seletor, raiz = document) => raiz.querySelector(seletor);
const $$ = (seletor, raiz = document) => [...raiz.querySelectorAll(seletor)];

const estado = {
  offset: 0,
  limite: 20,
  total: 0,
  notas: [],
  carregando: false,
  idEmEdicao: null,      // null = cadastro; número = id_nota em alteração
  modoZero: false,       // "tudo do zero": permite cadastrar participantes/produtos junto com a nota
  escrita: false,        // integração ativa? (senão, somente leitura)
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

// ================================================================ indicadores e integração
const TEXTO_INTEGRACAO = { ativa: "Ativa", desativada: "Desativada", falha: "Em falha", sincronizando: "Sincronizando" };
const AVISO_INTEGRACAO = {
  desativada: "A integração está desativada: o CRUD está somente leitura. Ative-a em /integracao.",
  falha: "A integração está em falha (algum componente fora do ar): o CRUD está somente leitura.",
  sincronizando: "Sincronizando os bancos: a escrita será liberada ao terminar.",
};

async function carregarIndicadores() {
  const ids = ["#ind-total", "#ind-integracao", "#ind-pendencias"];
  try {
    const [lista, integracao] = await Promise.all([
      chamarApi(`${API}?limit=1`),
      fetch("/integracao/api/estado").then((r) => r.json()),
    ]);
    $("#ind-total").textContent = inteiro.format(lista.total);
    aplicarIntegracao(integracao);
  } catch (_) {
    ids.forEach((id) => { $(id).textContent = "—"; });
  }
}

function aplicarIntegracao(s) {
  estado.escrita = s.estado === "ativa";
  document.body.dataset.escrita = estado.escrita ? "1" : "0";
  $("#ind-integracao").textContent = TEXTO_INTEGRACAO[s.estado] || s.estado;
  $("#ind-pendencias").textContent = inteiro.format(s.pendencias);
  const aviso = $("#aviso-integracao");
  aviso.hidden = estado.escrita;
  aviso.textContent = AVISO_INTEGRACAO[s.estado] || "";
}

async function vigiarIntegracao() {
  try { aplicarIntegracao(await (await fetch("/integracao/api/estado")).json()); } catch (_) { /* tenta de novo */ }
  setTimeout(vigiarIntegracao, 4000);
}

function exigirEscrita() {
  if (estado.escrita) return true;
  notificar("erro", "Somente leitura", "A integração não está ativa. Veja a página /integracao.");
  return false;
}

// Mostra "sincronizando" até a nota chegar ao Elasticsearch (ou falhar).
async function acompanharSincronizacao(id) {
  const aviso = $("#sync-status");
  aviso.hidden = false;
  aviso.textContent = `Sincronizando a nota ${id} com o Elasticsearch…`;
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    try {
      const { situacao } = await (await fetch(`${API}/${id}/situacao`)).json();
      if (situacao === "sincronizada") {
        aviso.hidden = true;
        await Promise.all([carregarLista(), carregarIndicadores()]);
        return;
      }
      if (situacao === "falha") {
        aviso.textContent = `A nota ${id} foi salva, mas a sincronização falhou. Veja /integracao.`;
        return;
      }
    } catch (_) { /* servidor ocupado: tenta de novo */ }
  }
  aviso.textContent = `A nota ${id} foi salva e ainda aguarda sincronização.`;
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
function lerFiltros() {
  return {
    texto: $("#f-texto").value.trim(),
    data_inicial: $("#f-data-ini").value,
    data_final: $("#f-data-fim").value,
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
  const larguras = ["50%", "70%", "85%", "85%", "40%", "70%", "60%"];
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
    corpo.replaceChildren(el("tr", {}, el("td", { class: "estado-vazio", colSpan: 7 },
      el("span", { class: "icone-grande" }, icone("vazio")),
      el("h3", { text: comFiltro ? "Nenhuma nota corresponde aos filtros" : "Nenhuma nota fiscal cadastrada" }),
      el("p", { text: comFiltro
        ? "Revise os termos de busca, o período e tente novamente."
        : "Cadastre a primeira nota fiscal para começar a acompanhar as operações." }),
      el("div", { class: "botoes" },
        comFiltro ? el("button", { type: "button", class: "btn btn-secundario", text: "Limpar filtros", onclick: limparFiltros }) : null,
        el("button", { type: "button", class: "btn btn-primario", onclick: () => abrirFormulario() }, icone("mais"), "Nova nota fiscal")),
    )));
    return;
  }
  corpo.replaceChildren(...estado.notas.map(linhaNota));
}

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
    el("td", { class: "td-acoes" }, el("div", { class: "acoes" },
      botaoAcao("ver", `Visualizar nota ${n._id}`, () => verNota(n._id)),
      botaoAcao("editar", `Alterar nota ${n._id}`, () => editarNota(n._id), "escrita"),
      botaoAcao("mais", `Alterar nota ${n._id} (tudo do zero)`, () => editarNota(n._id, true), "escrita"),
      botaoAcao("excluir", `Excluir nota ${n._id}`, () => pedirExclusao(n), "perigo escrita"),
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
  $("#tabela").replaceChildren(el("tr", {}, el("td", { class: "estado-vazio erro", colSpan: 7 },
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

function renderizarDetalhe(n) {
  $("#titulo-detalhe").textContent = `Nota fiscal ${n._id}`;
  $("#subtitulo-detalhe").textContent = `Emitida em ${formatarData(n.data_emissao)}`;
  const itens = n.itens || [];
  const somaItens = itens.reduce((s, i) => s + (Number(i.valor_total) || 0), 0);

  const cartao = (titulo, nomeIcone, p = {}) => el("section", { class: "cartao-pessoa" },
    el("h3", {}, icone(nomeIcone), titulo),
    el("p", { text: p.nome || "—" }),
    el("small", { text: `Documento: ${p.documento || "não informado"}` }),
    p.id_participante !== undefined && p.id_participante !== null
      ? el("small", { text: `Id do participante: ${p.id_participante}` }) : null);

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
$("#btn-detalhe-editar-zero").addEventListener("click", () => {
  fecharModal($("#modal-detalhe"));
  if (estado.idDetalhe) editarNota(estado.idDetalhe, true);
});

// ================================================================ formulário (CREATE / UPDATE)
// Modo padrão: o usuário informa ids existentes. Modo "tudo do zero": pode, em vez do id,
// preencher os dados de um novo participante/produto. Com o id preenchido, os demais campos
// ficam bloqueados. Os totais nunca aparecem aqui: são calculados pelo servidor.
const PESSOAS = [["v", "vendedor"], ["c", "comprador"]];

async function buscarJson(url) {
  const r = await fetch(url);
  const corpo = await r.json().catch(() => null);
  return { ok: r.ok, corpo };
}

async function mostrarReferencia(alvo, url, formatar) {
  alvo.className = "ref-nome";
  alvo.textContent = "";
  if (!url) return;
  const { ok, corpo } = await buscarJson(url);
  alvo.className = ok ? "ref-nome" : "ref-nome erro";
  alvo.textContent = ok ? formatar(corpo) : ((corpo && corpo.detail) || "Não encontrado.");
}

function sincronizarPessoa(prefixo) {
  const id = $(`#${prefixo}-id`).value.trim();
  for (const campo of ["nome", "documento"]) {
    const input = $(`#${prefixo}-${campo}`);
    input.disabled = id !== "";
    if (id !== "") input.value = "";
  }
  $(`#${prefixo}-parecidos`).hidden = true;
  mostrarReferencia($(`#${prefixo}-ref`), id ? `/crud/api/participantes/${encodeURIComponent(id)}` : null,
    (p) => `${p.nome} (${p.documento})`);
}

async function avisarParecidosPessoa(prefixo) {
  const documento = $(`#${prefixo}-documento`).value.trim();
  const caixa = $(`#${prefixo}-parecidos`);
  caixa.hidden = true;
  if (!documento) return;
  const { ok, corpo } = await buscarJson(`/crud/api/participantes/parecidos?documento=${encodeURIComponent(documento)}`);
  if (!ok || !corpo.parecidos.length) return;
  caixa.replaceChildren(...corpo.parecidos.flatMap((p) => [
    el("span", { text: `Já existe: ${p.id_participante} · ${p.nome}` }),
    el("button", { type: "button", class: "btn btn-secundario btn-pequeno", text: "Usar este id",
                   onclick: () => { $(`#${prefixo}-id`).value = p.id_participante; sincronizarPessoa(prefixo); } }),
  ]));
  caixa.hidden = false;
}

let contadorItens = 0;

function campoItem(rotulo, input, idErro) {
  return el("div", { class: "campo" }, el("label", { for: input.id, text: rotulo }), input,
    el("p", { class: "erro-campo", id: idErro }));
}

function adicionarItem(item = {}, focar = false) {
  const n = ++contadorItens;
  const criar = (nome, props) => el("input", { id: `item-${n}-${nome}`, name: nome, "aria-describedby": `erro-item-${n}-${nome}`, ...props });
  const e = {
    id_produto: criar("id_produto", { type: "number", min: "1", step: "1", inputMode: "numeric" }),
    quantidade: criar("quantidade", { type: "number", min: "0", step: "any", inputMode: "decimal" }),
    valor_unitario: criar("valor_unitario", { type: "number", min: "0", step: "any", inputMode: "decimal" }),
    nome_produto: criar("nome_produto", { type: "text", maxLength: 100, autocomplete: "off" }),
    gtin: criar("gtin", { type: "text", maxLength: 20, autocomplete: "off", inputMode: "numeric" }),
    unidade: criar("unidade", { type: "text", maxLength: 20, autocomplete: "off", placeholder: "UN, KG…" }),
  };
  for (const nome of ["id_produto", "quantidade", "valor_unitario"]) {
    const v = item[nome]; e[nome].value = v === null || v === undefined ? "" : v;
  }
  const ref = el("p", { class: "ref-nome" });
  const parecidos = el("div", { class: "parecidos", hidden: true });
  const linha = el("div", { class: "linha-item" },
    el("div", { class: "campo" }, el("label", { for: e.id_produto.id, text: "Id do produto" }), e.id_produto,
      el("p", { class: "erro-campo", id: `erro-item-${n}-id_produto` }), ref),
    campoItem("Quantidade *", e.quantidade, `erro-item-${n}-quantidade`),
    campoItem("Valor unitário *", e.valor_unitario, `erro-item-${n}-valor_unitario`),
    el("button", { type: "button", class: "btn-icone perigo", title: "Remover item", "aria-label": "Remover item",
                   onclick: () => linha.remove() }, icone("excluir")),
    el("div", { class: "so-zero" },
      campoItem("Nome do produto", e.nome_produto, `erro-item-${n}-nome_produto`),
      campoItem("GTIN (opcional)", e.gtin, `erro-item-${n}-gtin`),
      campoItem("Unidade", e.unidade, `erro-item-${n}-unidade`),
      parecidos),
  );
  const sincronizar = () => {
    const id = e.id_produto.value.trim();
    for (const nome of ["nome_produto", "gtin", "unidade"]) {
      e[nome].disabled = id !== "";
      if (id !== "") e[nome].value = "";
    }
    parecidos.hidden = true;
    mostrarReferencia(ref, id ? `/crud/api/produtos/${encodeURIComponent(id)}` : null,
      (p) => `${p.nome_produto} (${p.unidade})`);
  };
  e.id_produto.addEventListener("input", sincronizar);
  e.gtin.addEventListener("change", async () => {
    parecidos.hidden = true;
    const gtin = e.gtin.value.trim();
    if (!gtin) return;
    const { ok, corpo } = await buscarJson(`/crud/api/produtos/parecidos?gtin=${encodeURIComponent(gtin)}`);
    if (!ok || !corpo.parecidos.length) return;
    parecidos.replaceChildren(...corpo.parecidos.flatMap((p) => [
      el("span", { text: `Já existe: ${p.id_produto} · ${p.nome_produto}` }),
      el("button", { type: "button", class: "btn btn-secundario btn-pequeno", text: "Usar este id",
                     onclick: () => { e.id_produto.value = p.id_produto; sincronizar(); } }),
    ]));
    parecidos.hidden = false;
  });
  linha.addEventListener("input", (ev) => limparErro(ev.target));
  $("#itens").append(linha);
  if (item.id_produto) sincronizar();
  if (focar) e.id_produto.focus();
}

function abrirFormulario(nota = null, zero = false) {
  estado.idEmEdicao = nota ? nota.id_nota : null;
  estado.modoZero = zero;
  const form = $("#form-nota");
  form.reset();
  form.classList.toggle("modo-zero", zero);
  limparErros();
  $("#itens").replaceChildren();
  contadorItens = 0;

  const rotuloModo = zero ? " (tudo do zero)" : "";
  $("#titulo-form").textContent = nota ? `Alterar nota fiscal ${nota.id_nota}${rotuloModo}` : `Nova nota fiscal${rotuloModo}`;
  $("#subtitulo-form").textContent = zero
    ? "Informe o id de um cadastro existente OU preencha os dados de um novo. Com o id preenchido, os demais campos ficam bloqueados."
    : "Informe os ids de participantes e produtos já cadastrados.";
  $("#n-id").textContent = nota ? nota.id_nota : "Gerado automaticamente";
  $("#btn-salvar .rotulo-btn").textContent = nota ? "Salvar alterações" : "Cadastrar nota fiscal";

  if (nota) {
    $("#n-data").value = nota.data_emissao ? String(nota.data_emissao).slice(0, 10) : "";
    for (const [prefixo, papel] of PESSOAS) $(`#${prefixo}-id`).value = (nota[papel] || {}).id_participante ?? "";
    (nota.itens || []).forEach((item) => adicionarItem(item));
  } else {
    adicionarItem();
  }
  for (const [prefixo] of PESSOAS) sincronizarPessoa(prefixo);
  abrirModal($("#modal-form"));
  $(".modal-corpo", $("#modal-form")).scrollTop = 0;
  $("#n-data").focus();
}

async function editarNota(id, zero = false) {
  if (!exigirEscrita()) return;
  try {
    abrirFormulario(await chamarApi(`${API}/${encodeURIComponent(id)}/edicao`), zero);
  } catch (erro) {
    notificar("erro", "Não foi possível carregar a nota para alteração", erro.message);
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

function validarFormulario() {
  limparErros();
  const erros = [];
  const exigir = (input, condicao, mensagem) => { if (!condicao) { marcarErro(input, mensagem); erros.push(input); } };
  const vazio = (input) => input.value.trim() === "";
  const numero = (input) => (input.value === "" ? NaN : Number(input.value));
  const zero = estado.modoZero;

  exigir($("#n-data"), !vazio($("#n-data")), "Informe a data de emissão.");
  for (const [prefixo, papel] of PESSOAS) {
    const id = $(`#${prefixo}-id`);
    if (!vazio(id)) { exigir(id, Number(id.value) > 0 && Number.isInteger(Number(id.value)), "Id inválido."); continue; }
    if (!zero) { exigir(id, false, `Informe o id do ${papel}.`); continue; }
    exigir($(`#${prefixo}-nome`), !vazio($(`#${prefixo}-nome`)), `Informe o id ou o nome do ${papel}.`);
    exigir($(`#${prefixo}-documento`), !vazio($(`#${prefixo}-documento`)), `Informe o id ou o documento do ${papel}.`);
  }
  const linhas = $$("#itens .linha-item");
  if (!linhas.length) erros.push(null);
  for (const linha of linhas) {
    const campo = (nome) => $(`[name="${nome}"]`, linha);
    if (vazio(campo("id_produto"))) {
      if (!zero) exigir(campo("id_produto"), false, "Informe o id do produto.");
      else {
        exigir(campo("nome_produto"), !vazio(campo("nome_produto")), "Informe o id ou o nome do produto.");
        exigir(campo("unidade"), !vazio(campo("unidade")), "Informe a unidade.");
      }
    }
    const qtd = numero(campo("quantidade"));
    exigir(campo("quantidade"), !isNaN(qtd) && qtd > 0, isNaN(qtd) ? "Informe a quantidade." : "Deve ser maior que zero.");
    const unit = numero(campo("valor_unitario"));
    exigir(campo("valor_unitario"), !isNaN(unit) && unit >= 0, isNaN(unit) ? "Informe o valor unitário." : "Não pode ser negativo.");
  }
  if (erros.length) {
    const alvo = erros.filter(Boolean);
    mostrarAlertaForm(!linhas.length ? "A nota precisa de pelo menos um item."
      : alvo.length === 1 ? "Corrija o campo destacado." : `Corrija os ${alvo.length} campos destacados.`);
    if (alvo[0]) alvo[0].focus();
  }
  return erros.length === 0;
}

function mostrarAlertaForm(texto) {
  const alerta = $("#alerta-form");
  alerta.replaceChildren(icone("erro"), el("span", { text: texto }));
  alerta.hidden = false;
}

function traduzirErro(e) {
  const mapa = {
    missing: "Campo obrigatório.",
    string_too_short: "Campo obrigatório.",
    string_too_long: "Texto maior que o permitido.",
    too_short: "A nota precisa de pelo menos um item.",
    greater_than: "Deve ser maior que zero.",
    greater_than_equal: "Não pode ser negativo.",
    date_from_datetime_parsing: "Data inválida.",
    date_parsing: "Data inválida.",
    date_type: "Data inválida.",
    int_parsing: "Número inteiro inválido.",
    extra_forbidden: "Campo não permitido (os totais são calculados pelo sistema).",
  };
  return mapa[e.type] || (e.msg || "Valor inválido.").replace(/^Value error, /, "");
}

function campoDoErro(loc) {
  const caminho = (loc || []).filter((p) => p !== "body");
  if (caminho[0] === "data_emissao") return $("#n-data");
  const pessoa = PESSOAS.find(([, papel]) => papel === caminho[0]);
  if (pessoa) {
    const alvo = { nome: "nome", documento: "documento" }[caminho[1]] || "id";
    return $(`#${pessoa[0]}-${alvo}`);
  }
  if (caminho[0] === "itens" && Number.isInteger(caminho[1])) {
    const linha = $$("#itens .linha-item")[caminho[1]];
    const ultimo = caminho[caminho.length - 1];
    const nome = typeof ultimo === "string" && ultimo !== "produto" && ultimo !== "itens" ? ultimo : "id_produto";
    return linha ? $(`[name="${nome}"]`, linha) : null;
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
function lerPessoa(prefixo) {
  const id = $(`#${prefixo}-id`).value.trim();
  if (id) return { id_participante: Number(id) };
  return { nome: $(`#${prefixo}-nome`).value.trim(), documento: $(`#${prefixo}-documento`).value.trim() };
}

function lerFormulario() {
  const itens = $$("#itens .linha-item").map((linha) => {
    const v = (nome) => $(`[name="${nome}"]`, linha).value.trim();
    const base = { quantidade: v("quantidade"), valor_unitario: v("valor_unitario") };
    if (v("id_produto")) return { id_produto: Number(v("id_produto")), ...base };
    return { produto: { nome_produto: v("nome_produto"), gtin: v("gtin") || null, unidade: v("unidade") }, ...base };
  });
  return {
    data_emissao: $("#n-data").value,
    vendedor: lerPessoa("v"),
    comprador: lerPessoa("c"),
    itens,
  };
}

async function salvar(evento) {
  evento.preventDefault();
  if (!exigirEscrita() || !validarFormulario()) return;
  const botao = $("#btn-salvar");
  definirOcupado(botao, true);
  const editando = estado.idEmEdicao;
  try {
    const nota = lerFormulario();
    const resposta = editando
      ? await chamarApi(`${API}/${editando}`, { method: "PUT", body: JSON.stringify(nota) })
      : await chamarApi(API, { method: "POST", body: JSON.stringify(nota) });
    fecharModal($("#modal-form"));
    if (!editando) estado.offset = 0;
    notificar("sucesso", resposta.mensagem, `Nota ${resposta.id_nota}. Sincronizando com o Elasticsearch…`);
    acompanharSincronizacao(resposta.id_nota);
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
  if (!exigirEscrita()) return;
  estado.idParaExcluir = nota._id;
  const texto = $("#texto-excluir");
  texto.replaceChildren("A nota ", el("strong", { text: nota._id }),
    ` de ${formatarData(nota.data_emissao)}, emitida por `, el("strong", { text: (nota.vendedor || {}).nome || "—" }),
    ", no valor de ", el("strong", { text: formatarMoeda(nota.valor_total) }), ", será excluída do banco relacional, com seus itens, e depois do Elasticsearch.");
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
    notificar("sucesso", resposta.mensagem, `Nota ${id}. Sincronizando com o Elasticsearch…`);
    acompanharSincronizacao(id);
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
$("#por-pagina").addEventListener("change", (e) => { estado.limite = Number(e.target.value); estado.offset = 0; carregarLista(); });
$("#btn-recarregar").addEventListener("click", () => { carregarLista(); carregarIndicadores(); });
$("#btn-nova").addEventListener("click", () => { if (exigirEscrita()) abrirFormulario(null, false); });
$("#btn-nova-zero").addEventListener("click", () => { if (exigirEscrita()) abrirFormulario(null, true); });
$("#btn-add-item").addEventListener("click", () => adicionarItem({}, true));
$("#form-nota").addEventListener("input", (e) => {
  if (e.target.closest(".linha-item")) return;     // itens tratam o próprio evento
  limparErro(e.target);
});
for (const [prefixo] of PESSOAS) {
  $(`#${prefixo}-id`).addEventListener("input", () => sincronizarPessoa(prefixo));
  $(`#${prefixo}-documento`).addEventListener("change", () => avisarParecidosPessoa(prefixo));
}
$("#form-nota").addEventListener("submit", salvar);
$("#btn-confirmar-exclusao").addEventListener("click", confirmarExclusao);
$("#btn-menu").addEventListener("click", () => alternarMenu(!$("#lateral").classList.contains("aberta")));
$("#cortina").addEventListener("click", () => alternarMenu(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#lateral").classList.contains("aberta")) alternarMenu(false); });
window.matchMedia("(min-width: 1201px)").addEventListener("change", (m) => { if (m.matches) alternarMenu(false); });

carregarLista();
carregarIndicadores();
vigiarIntegracao();
