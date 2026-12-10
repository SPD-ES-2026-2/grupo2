// Página /crud (integrante 5): painel de notas fiscais via API REST /crud/api/notas. JavaScript puro, sem dependências.
//   LEITURA   a lista, a busca (também pelo nº da nota) e o detalhe vêm do Elasticsearch (odm.py); o formulário de
//             alteração vem do SQLite (`/edicao`).
//   ESCRITA   cadastrar, alterar e excluir gravam no SQLite (orm.py). A nota chega ao Elasticsearch pela integração
//             (outbox → RabbitMQ → consumidor), alguns segundos depois: a tela acompanha em `/situacao` (RN15) e só
//             então recarrega a lista. Nada é inserido, alterado ou removido da lista por conta própria.
//   ESTADO    `GET /integracao/api/estado` (T2.2) a cada 4 s. Fora de `ativa`, ou sem confirmação, a página fica
//             somente leitura (RN14, RN16, RN26). A API também recusa (503): o bloqueio da tela não a substitui.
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
  idEmEdicao: null,      // null = cadastro; número = id_nota (SQLite) da nota em edição
  modoZero: false,       // false = só ids de cadastros existentes; true = id OU dados de cadastro novo
  salvando: false,       // impede envio duplicado do formulário
  abrindoEdicao: false,  // impede abrir a edição duas vezes
  idDetalhe: null,
  idParaExcluir: null,
  seqLista: 0,           // descarta respostas de listagem que chegam fora de ordem
  escrita: false,        // gravação liberada? Só com a integração confirmada em `ativa` (começa bloqueada)
  integracao: null,      // último estado aplicado: ativa | desativada | falha | sincronizando | indisponivel
  sincronizacoes: new Map(),   // id_nota -> acompanhamento da sincronização (vários ao mesmo tempo)
};

// ================================================================ formatação
const moeda = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const inteiro = new Intl.NumberFormat("pt-BR");
const decimal = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 4 });
const formatarMoeda = (v) => (v === null || v === undefined || v === "" || isNaN(Number(v)) ? "—" : moeda.format(Number(v)));
const formatarData = (d) => (d ? String(d).slice(0, 10).split("-").reverse().join("/") : "—");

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

// `atualizaStatus: false` nas rotas que não dependem do Elasticsearch (SQLite): um 503 delas não significa
// "Elasticsearch indisponível" e não deve mudar o indicador do menu lateral.
async function chamarApi(url, opcoes = {}, { atualizaStatus = true } = {}) {
  let resposta;
  try {
    resposta = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opcoes });
  } catch (_) {
    atualizarStatusServico(false, "Servidor inacessível");
    throw new ErroApi("Não foi possível comunicar com o servidor. Verifique sua conexão.", 0);
  }
  let corpo = null;
  try { corpo = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
  if (atualizaStatus) {
    if (resposta.status === 503) atualizarStatusServico(false);
    else atualizarStatusServico(true);
  }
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
// "Total de notas" e "Valor da página" vêm do Elasticsearch; "Integração" e "Pendentes de sincronização", do estado
// da integração (abaixo).
async function carregarIndicadores() {
  const total = $("#ind-total");
  total.classList.add("carregando-texto");
  try {
    total.textContent = inteiro.format((await chamarApi(`${API}?limit=1`)).total);
  } catch (_) {
    total.textContent = "—";
  } finally {
    total.classList.remove("carregando-texto");
  }
}

// ================================================================ estado da integração e modo somente leitura
// Contrato (T2.2, mesmo formato de `controle.situacao()`): GET /integracao/api/estado ->
//   {estado: "ativa"|"desativada"|"falha"|"sincronizando", pode_escrever, componentes: {nome: bool}, pendencias: int,
//    falhas: [{id_nota, falhou_em, erro}]}.
// Gravação liberada SÓ com `estado === "ativa"` (e `pode_escrever` diferente de false). Qualquer outra resposta,
// estado desconhecido, erro HTTP, falha de rede ou demora acima de 5 s = "indisponivel": tudo que grava fica bloqueado
// até a próxima confirmação. `sincronizando` cobre a reativação (RN16) e a carga em massa (RN26).
// Os elementos que gravam têm a classe `escrita` (botões da página, das linhas, dos modais e o "Salvar"/"Excluir").
const URL_ESTADO = "/integracao/api/estado";
const INTERVALO_ESTADO_MS = 4000;
const TEMPO_LIMITE_ESTADO_MS = 5000;
const ESTADOS_INTEGRACAO = {
  ativa: { rotulo: "Ativa", aviso: "" },
  desativada: { rotulo: "Desativada",
    aviso: "A integração entre os bancos está desativada: o cadastro está somente para consulta. Ative a integração em /integracao para gravar." },
  falha: { rotulo: "Em falha",
    aviso: "A integração entre os bancos está em falha (algum componente fora do ar): o cadastro está somente para consulta até ela voltar. Veja /integracao." },
  sincronizando: { rotulo: "Sincronizando",
    aviso: "Os bancos estão sincronizando (reativação ou carga inicial): o cadastro está somente para consulta até terminar." },
};
const INDISPONIVEL = { rotulo: "Não confirmado",
  aviso: "Não foi possível confirmar o estado da integração. A gravação fica bloqueada até a confirmação; a consulta continua." };
const NOMES_COMPONENTES = { sqlite: "SQLite", publicador: "publicador", rabbitmq: "RabbitMQ", consumidor: "consumidor",
                            elasticsearch: "Elasticsearch" };
let timerEstado = null;
let consultandoEstado = false;

function textoAviso(s, info) {
  if (!s || s.estado !== "falha" || !s.componentes || typeof s.componentes !== "object") return info.aviso;
  const fora = Object.entries(s.componentes).filter(([, ok]) => ok === false).map(([n]) => NOMES_COMPONENTES[n] || n);
  return fora.length ? `${info.aviso} Fora do ar: ${fora.join(", ")}.` : info.aviso;
}

function aplicarIntegracao(s) {
  const valida = Boolean(s) && typeof s === "object" && Object.hasOwn(ESTADOS_INTEGRACAO, s.estado);
  const chave = valida ? s.estado : "indisponivel";
  const info = valida ? ESTADOS_INTEGRACAO[s.estado] : INDISPONIVEL;
  const liberada = valida && s.estado === "ativa" && s.pode_escrever !== false;
  const anterior = estado.integracao;
  const estavaBloqueada = !estado.escrita;

  const ind = $("#ind-integracao");
  ind.textContent = info.rotulo;
  ind.dataset.estado = chave;
  $("#ind-integracao-nota").textContent = liberada ? "gravação liberada" : "somente consulta";
  const pendencias = valida && Number.isInteger(s.pendencias) ? s.pendencias : null;
  const falhas = valida && Array.isArray(s.falhas) ? s.falhas.length : 0;
  $("#ind-pendencias").textContent = pendencias === null ? "—" : inteiro.format(pendencias);
  $("#ind-pendencias-nota").textContent = pendencias === null ? "não informado"
    : [pendencias === 1 ? "nota aguardando o Elasticsearch" : "notas aguardando o Elasticsearch",
       falhas ? `${inteiro.format(falhas)} com falha de envio` : ""].filter(Boolean).join(" · ");

  estado.integracao = chave;
  definirEscrita(liberada, textoAviso(valida ? s : null, info), chave);
  // Escrita liberada de novo (fim da reativação, da carga ou da falha): a lista pode ter mudado no Elasticsearch.
  if (liberada && estavaBloqueada && anterior !== null) {
    notificar("sucesso", "Gravação liberada", "A integração está ativa: cadastrar, alterar e excluir voltaram a funcionar.");
    agendarRecargaLista();
  }
}

// Aplica (ou retira) o modo somente leitura em todos os elementos de gravação e nos avisos.
function definirEscrita(liberada, aviso, chave) {
  estado.escrita = liberada;
  document.body.dataset.escrita = liberada ? "1" : "0";
  const caixa = $("#aviso-integracao");
  caixa.hidden = liberada;
  caixa.dataset.estado = chave;
  $("#aviso-integracao-texto").textContent = aviso;
  $$(".escrita").forEach(atualizarBotaoEscrita);
  for (const a of $$(".aviso-escrita")) {
    a.hidden = liberada;
    a.textContent = liberada ? "" : `Gravação bloqueada. ${aviso}` + (a.closest("#form-nota")
      ? " Os dados preenchidos são mantidos; o envio volta a ser possível quando a gravação for liberada." : "");
  }
}

// Um botão de gravação fica desabilitado se a escrita está bloqueada, se está ocupado (envio em andamento) ou se a
// nota da linha acabou de ser excluída e ainda está sendo removida do Elasticsearch.
function atualizarBotaoEscrita(botao) {
  botao.disabled = !estado.escrita || botao.dataset.ocupado === "1" || botao.dataset.excluida === "1";
}

async function verificarIntegracao() {
  clearTimeout(timerEstado);
  if (consultandoEstado) return;                  // a consulta em andamento agenda a próxima
  consultandoEstado = true;
  const cancelar = new AbortController();
  const limite = setTimeout(() => cancelar.abort(), TEMPO_LIMITE_ESTADO_MS);
  let situacao = null;
  try {
    const resposta = await fetch(URL_ESTADO, { headers: { Accept: "application/json" }, cache: "no-store", signal: cancelar.signal });
    if (resposta.ok) situacao = await resposta.json();
  } catch (_) { /* rede, tempo esgotado ou JSON inválido: estado não confirmado */ }
  finally {
    clearTimeout(limite);
    consultandoEstado = false;
  }
  aplicarIntegracao(situacao);
  timerEstado = setTimeout(verificarIntegracao, INTERVALO_ESTADO_MS);
}

// A API recusou a gravação (503): bloqueia já, mostra o motivo dado por ela e confirma o estado em seguida.
function bloquearAteConfirmar(mensagem) {
  definirEscrita(false, mensagem, estado.integracao === "ativa" ? "falha" : (estado.integracao || "indisponivel"));
  verificarIntegracao();
}

function exigirEscrita() {
  if (estado.escrita) return true;
  notificar("erro", "Gravação indisponível", $("#aviso-integracao-texto").textContent);
  return false;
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
// A listagem vem do Elasticsearch (GET /crud/api/notas). O texto procura participante, documento e produto e, se tiver
// só números, também o nº da nota (odm._query_filtros): a tela não repete essa regra, só a anuncia no rótulo da busca.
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
  const larguras = ["50%", "70%", "85%", "85%", "40%", "70%", "60%"];   // 7 colunas
  const linhas = Array.from({ length: 6 }, () =>
    el("tr", { class: "linha-esqueleto" }, larguras.map((w) => el("td", {}, el("span", { class: "esqueleto", style: `width:${w}` })))));
  $("#tabela").replaceChildren(...linhas);
}

async function carregarLista() {
  if (!validarFiltros()) return;
  const seq = ++estado.seqLista;
  mostrarCarregando(true);
  try {
    const dados = await chamarApi(`${API}?${parametrosConsulta()}`);
    if (seq !== estado.seqLista) return;                     // uma consulta mais nova já foi pedida
    if (!dados.notas.length && estado.offset > 0 && dados.total > 0) {   // a página ficou vazia (ex.: exclusão)
      estado.offset = Math.max(0, Math.ceil(Math.min(dados.total, LIMITE_ELASTIC) / estado.limite) - 1) * estado.limite;
      carregarLista();
      return;
    }
    estado.total = dados.total;
    estado.notas = dados.notas;
    renderizarLista();
  } catch (erro) {
    if (seq !== estado.seqLista) return;
    estado.total = 0;
    estado.notas = [];
    renderizarErroLista(erro);
    notificar("erro", "Não foi possível carregar as notas", erro.message);
  } finally {
    if (seq === estado.seqLista) {
      mostrarCarregando(false);
      atualizarPaginacao();
      atualizarIndicadorPagina();
    }
  }
}

// Várias sincronizações podem terminar juntas: uma recarga só.
let timerRecarga = null;
function agendarRecargaLista() {
  clearTimeout(timerRecarga);
  timerRecarga = setTimeout(() => { carregarLista(); carregarIndicadores(); }, 300);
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
        ? "Revise os termos de busca (nome, documento, produto ou nº da nota) ou o período e tente novamente."
        : "Cadastre a primeira nota fiscal para começar a acompanhar as operações." }),
      el("div", { class: "botoes" },
        comFiltro ? el("button", { type: "button", class: "btn btn-secundario", text: "Limpar filtros", onclick: limparFiltros }) : null,
        el("button", { type: "button", class: "btn btn-primario escrita", disabled: !estado.escrita,
                       onclick: () => { if (exigirEscrita()) abrirFormulario(null, false); } }, icone("mais"), "Nova nota fiscal")),
    )));
    return;
  }
  corpo.replaceChildren(...estado.notas.map(linhaNota));
}

// 7 colunas. Editar, Alterar tudo do zero e Excluir são de gravação (classe `escrita`). Os totais exibidos são os
// calculados pelo sistema e gravados no documento (RN08, RN09).
function linhaNota(n) {
  const v = n.vendedor || {};
  const c = n.comprador || {};
  const qtdItens = (n.itens || []).length;
  const linha = el("tr", { class: "linha-nota", "data-id": n._id },
    el("td", { class: "td-id", "data-rotulo": "Nota" }, el("span", { class: "id-nota", title: n._id, text: n._id })),
    el("td", { class: "td-data", "data-rotulo": "Emissão" }, el("span", { class: "data", text: formatarData(n.data_emissao) })),
    el("td", { class: "td-vendedor", "data-rotulo": "Vendedor" }, pessoa(v)),
    el("td", { class: "td-comprador", "data-rotulo": "Comprador" }, pessoa(c)),
    el("td", { class: "num td-itens", "data-rotulo": "Itens", text: inteiro.format(qtdItens) }),
    el("td", { class: "num td-valor", "data-rotulo": "Valor total" }, el("span", { class: "valor", text: formatarMoeda(n.valor_total) })),
    el("td", { class: "td-acoes" }, el("div", { class: "acoes" },
      botaoAcao("ver", `Visualizar nota ${n._id}`, () => verNota(n._id)),
      botaoAcao("editar", `Editar nota ${n._id}`, () => editarNota(n._id), "escrita"),
      botaoAcao("editar-zero", `Alterar nota ${n._id} tudo do zero`, () => editarNota(n._id, true), "escrita"),
      botaoAcao("excluir", `Excluir nota ${n._id}`, () => pedirExclusao(n), "perigo escrita"),
    )),
  );
  marcarLinhaSincronizando(linha);
  return linha;
}

// Nota com gravação ainda não refletida no Elasticsearch: a linha mostra o que o Elasticsearch tem, com um selo.
// Se foi excluída, os botões de gravação dela ficam travados (ela já não existe no SQLite).
function marcarLinhaSincronizando(linha) {
  const acomp = estado.sincronizacoes.get(Number(linha.dataset.id));
  const pendente = Boolean(acomp && acomp.pendente);
  let selo = $(".selo-sync", linha);
  if (pendente && !selo) $(".td-id", linha).append(selo = el("span", { class: "selo selo-sync" }));
  if (selo && pendente) selo.textContent = acomp.operacao === "excluida" ? "Excluindo…" : "Sincronizando…";
  else if (selo) selo.remove();
  const excluida = Boolean(acomp && acomp.operacao === "excluida");
  $$(".escrita", linha).forEach((b) => { b.dataset.excluida = excluida ? "1" : ""; atualizarBotaoEscrita(b); });
}

function pessoa(p) {
  return el("div", { class: "pessoa" },
    el("strong", { text: p.nome || "—", title: p.nome || "" }),
    el("small", { text: p.documento || "Documento não informado" }));
}

function botaoAcao(nomeIcone, rotulo, acao, classeExtra = "") {
  const botao = el("button", { type: "button", class: `btn-icone ${classeExtra}`.trim(), title: rotulo, "aria-label": rotulo, onclick: acao },
                   icone(nomeIcone));
  if (botao.classList.contains("escrita")) atualizarBotaoEscrita(botao);
  return botao;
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
  botao.dataset.ocupado = ocupado ? "1" : "";
  if (botao.classList.contains("escrita")) atualizarBotaoEscrita(botao);
  else botao.disabled = ocupado;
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

// O detalhe vem do Elasticsearch (pode estar alguns segundos atrás do SQLite). Sem origem nem tipo de pessoa (RN20).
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
  if (!exigirEscrita()) return;
  fecharModal($("#modal-detalhe"));
  if (estado.idDetalhe) editarNota(estado.idDetalhe);
});
$("#btn-detalhe-editar-zero").addEventListener("click", () => {
  if (!exigirEscrita()) return;
  fecharModal($("#modal-detalhe"));
  if (estado.idDetalhe) editarNota(estado.idDetalhe, true);
});

// ================================================================ formulário (CREATE / UPDATE)
// Dois modos (RN02; roadmap, fluxos "Inserir" e "Alterar"):
//   padrão         participantes e produtos por ID de cadastros existentes. Os dados cadastrais (nome e documento;
//                  nome, GTIN e unidade) ficam SEMPRE bloqueados e mostram o cadastro do ID, para conferência.
//   tudo do zero   cada participante e cada produto: ID existente OU dados de um cadastro novo. Com o ID preenchido,
//                  os dados ficam bloqueados e mostram o cadastro (o /crud nunca altera cadastro existente); ao apagar
//                  o ID, os dados anteriores são limpos e os campos ficam livres para um cadastro novo.
// Com ID, o envio leva SÓ o id; os campos bloqueados nunca são enviados.
// RN19: os textos vão para a API exatamente como foram digitados (sem trim); `trim` só decide se o campo está vazio.
// Nenhum total aparece no formulário: o do item e o da nota são calculados pelo sistema (RN08, RN09).
// O formulário de alteração é lido do SQLite (`/edicao`), e não do Elasticsearch, que pode estar atrasado (RN14).
let contadorItens = 0;
const ATRASO_CONSULTA_MS = 350;
const URL_CADASTRO = { participante: "/crud/api/participantes", produto: "/crud/api/produtos" };
const PESSOAS = [["v", "vendedor"], ["c", "comprador"]];
const SEM_STATUS = { atualizaStatus: false };   // rotas do SQLite: não mexem no indicador do Elasticsearch

function camposPessoa(prefixo) {
  return { id: $(`#${prefixo}-id`), nome: $(`#${prefixo}-nome`), documento: $(`#${prefixo}-documento`),
           parecidos: $(`#${prefixo}-parecidos`) };
}

// ID digitado: inteiro positivo, sem sinal, decimal ou expoente, e dentro do inteiro seguro do JavaScript.
function idValido(texto) {
  return /^[0-9]+$/.test(texto) && Number(texto) > 0 && Number.isSafeInteger(Number(texto));
}

// Campos `type="number"` com conteúdo inválido devolvem value "" e `validity.badInput`.
const conteudoInvalido = (input) => Boolean(input.validity && input.validity.badInput);

// ---------------------------------------------------------------- consulta por ID (nome ao lado do campo)
// Cada campo de ID guarda a última consulta em `input.consulta` = {valor, estado, dados}. `input.seq` descarta
// respostas que chegam depois de o campo mudar (respostas assíncronas desatualizadas).
function textoReferencia(tipo, dados) {
  if (tipo === "participante") return [dados.nome, dados.documento].filter(Boolean).join(" · ");
  return [dados.nome_produto || "Produto sem nome", dados.gtin ? `GTIN ${dados.gtin}` : null, dados.unidade]
    .filter(Boolean).join(" · ");
}

function mostrarReferencia(input, estadoRef, texto) {
  input.referencia.dataset.estado = estadoRef;
  input.referencia.textContent = texto;
}

function cancelarConsultas(input) {
  input.seq = (input.seq || 0) + 1;
  clearTimeout(input.timer);
}

function reiniciarId(input, valor = "", dados = null) {
  cancelarConsultas(input);
  input.value = valor === null || valor === undefined ? "" : String(valor);
  input.consulta = dados ? { valor: input.value, estado: "ok", dados } : null;
  if (dados) mostrarReferencia(input, "ok", textoReferencia(input.dataset.tipo, dados));
  else mostrarReferencia(input, "", "");
}

function consultarId(input) {
  cancelarConsultas(input);
  const seq = input.seq;
  const valor = input.value.trim();
  if (!valor && !conteudoInvalido(input)) { input.consulta = null; mostrarReferencia(input, "", ""); return; }
  if (!idValido(valor)) {
    input.consulta = { valor, estado: "invalido" };
    mostrarReferencia(input, "inexistente", "Informe um número inteiro positivo.");
    return;
  }
  const anterior = input.consulta;
  if (anterior && anterior.valor === valor && anterior.estado === "ok") {
    mostrarReferencia(input, "ok", textoReferencia(input.dataset.tipo, anterior.dados));
    sincronizarBloqueio(input);
    return;
  }
  mostrarReferencia(input, "consultando", "Consultando…");
  input.timer = setTimeout(async () => {
    let resultado;
    try {
      const dados = await chamarApi(`${URL_CADASTRO[input.dataset.tipo]}/${valor}`, {}, SEM_STATUS);
      resultado = { valor, estado: "ok", dados };
    } catch (erro) {
      resultado = { valor, estado: erro.status === 404 ? "inexistente" : "falha", mensagem: erro.message };
    }
    if (seq !== input.seq || input.value.trim() !== valor) return;          // resposta desatualizada
    input.consulta = resultado;
    sincronizarBloqueio(input);                                             // mostra (ou não) o cadastro
    if (resultado.estado === "ok") mostrarReferencia(input, "ok", textoReferencia(input.dataset.tipo, resultado.dados));
    else if (resultado.estado === "inexistente") mostrarReferencia(input, "inexistente", resultado.mensagem);
    else mostrarReferencia(input, "falha", `Não foi possível consultar o id agora. ${resultado.mensagem}`);
  }, ATRASO_CONSULTA_MS);
}

// ---------------------------------------------------------------- bloqueio e exibição dos dados cadastrais
// `inputId.camposDados` = [[campo, chave do cadastro], ...]; `inputId.caixaParecidos` = aviso de parecidos.
// Com ID preenchido: campos bloqueados, mostrando o cadastro SÓ se a última consulta confirmou ESTE id (consulta em
// andamento, id inexistente ou falha = campos vazios). Assim uma resposta antiga nunca repõe dados num campo já limpo
// ou trocado. Sem ID: um campo que estava bloqueado é limpo (perde os dados do cadastro anterior); no modo padrão
// continua bloqueado (exige outro ID), no "tudo do zero" fica livre e o que o usuário digitar é preservado.
function sincronizarBloqueio(inputId) {
  const valor = inputId.value.trim();
  const comId = valor !== "" || conteudoInvalido(inputId);
  const c = inputId.consulta;
  const dados = comId && c && c.estado === "ok" && c.valor === valor ? c.dados : null;
  for (const [campo, chave] of inputId.camposDados) {
    if (comId || campo.disabled) {
      const novo = dados && dados[chave] !== null && dados[chave] !== undefined ? String(dados[chave]) : "";
      if (campo.value !== novo) campo.value = novo;
    }
    if (comId || !estado.modoZero) limparErro(campo);
    campo.disabled = comId || !estado.modoZero;
  }
  if (comId || !estado.modoZero) esconderParecidos(inputId.caixaParecidos);
}

function usarId(inputId, id, dados) {
  reiniciarId(inputId, id, dados);
  limparErro(inputId);
  inputId.dispatchEvent(new Event("input", { bubbles: true }));   // aplica o bloqueio (a consulta já está em cache)
  inputId.focus();
}

// ---------------------------------------------------------------- aviso de cadastros parecidos
// Só no modo "tudo do zero" e só sem ID: mesmo documento (participante) ou mesmo GTIN (produto), comparando os
// dígitos no servidor. O aviso é uma ajuda: falha na consulta não bloqueia o cadastro.
function esconderParecidos(caixa) {
  caixa.hidden = true;
  caixa.replaceChildren();
}

function procurarParecidos(campo, tipo, caixa, usar) {
  campo.seqParecidos = (campo.seqParecidos || 0) + 1;
  const seq = campo.seqParecidos;
  clearTimeout(campo.timerParecidos);
  const valor = campo.value.trim();
  if (!estado.modoZero || campo.disabled || !/[0-9]/.test(valor)) { esconderParecidos(caixa); return; }
  campo.timerParecidos = setTimeout(async () => {
    let achados = [];
    try {
      const parametro = tipo === "participante" ? "documento" : "gtin";
      achados = await chamarApi(`${URL_CADASTRO[tipo]}/parecidos?${parametro}=${encodeURIComponent(valor)}`, {}, SEM_STATUS);
    } catch (_) { /* sem aviso */ }
    if (seq !== campo.seqParecidos || campo.value.trim() !== valor || campo.disabled) return;
    renderizarParecidos(caixa, tipo, achados, usar);
  }, ATRASO_CONSULTA_MS);
}

function renderizarParecidos(caixa, tipo, achados, usar) {
  if (!Array.isArray(achados) || !achados.length) { esconderParecidos(caixa); return; }
  const participante = tipo === "participante";
  caixa.replaceChildren(
    el("p", { text: participante
      ? "Já existe participante com este documento. Se for o mesmo, use o id dele em vez de criar outro cadastro:"
      : "Já existe produto com este GTIN. Se for o mesmo, use o id dele em vez de criar outro cadastro:" }),
    el("ul", {}, achados.map((a) => {
      const id = participante ? a.id_participante : a.id_produto;
      const nome = participante ? a.nome : a.nome_produto;
      return el("li", {},
        el("span", { text: `Id ${id} · ${textoReferencia(tipo, a)}` }),
        el("button", { type: "button", class: "btn btn-secundario btn-pequeno", text: "Usar este id",
                       "aria-label": `Usar o id ${id} (${nome || "sem nome"})`, onclick: () => usar(id, a) }));
    })));
  caixa.hidden = false;
}

// ---------------------------------------------------------------- participantes (campos fixos do HTML)
for (const [prefixo] of PESSOAS) {
  const c = camposPessoa(prefixo);
  c.id.referencia = $(`#${prefixo}-ref`);
  c.id.camposDados = [[c.nome, "nome"], [c.documento, "documento"]];
  c.id.caixaParecidos = c.parecidos;
  c.id.addEventListener("input", () => {
    limparErro(c.id);
    cancelarConsultas(c.id);
    sincronizarBloqueio(c.id);
    consultarId(c.id);
  });
  c.documento.addEventListener("input", () =>
    procurarParecidos(c.documento, "participante", c.parecidos, (id, dados) => usarId(c.id, id, dados)));
}

// ---------------------------------------------------------------- itens
function campoItem(classe, rotulo, input, idErro, ...extras) {
  return el("div", { class: `campo ${classe}` },
    el("label", { for: input.id, text: rotulo }), input, el("p", { class: "erro-campo", id: idErro }), ...extras);
}

function adicionarItem(item = {}, focar = false) {
  const n = ++contadorItens;
  const criar = (nome, props) => el("input", { id: `item-${n}-${nome}`, name: nome, "aria-describedby": `erro-item-${n}-${nome}`, ...props });
  const entradas = {
    id_produto: criar("id_produto", { type: "number", min: "1", step: "1", inputMode: "numeric", autocomplete: "off" }),
    quantidade: criar("quantidade", { type: "number", min: "0", step: "any", inputMode: "decimal" }),
    valor_unitario: criar("valor_unitario", { type: "number", min: "0", step: "any", inputMode: "decimal" }),
    nome_produto: criar("nome_produto", { type: "text", maxLength: 100, autocomplete: "off", placeholder: "Descrição do produto" }),
    gtin: criar("gtin", { type: "text", maxLength: 20, autocomplete: "off", inputMode: "numeric", placeholder: "Opcional" }),
    unidade: criar("unidade", { type: "text", maxLength: 20, autocomplete: "off", placeholder: "UN, KG…" }),
  };
  const idProduto = entradas.id_produto;
  idProduto.dataset.tipo = "produto";
  idProduto.referencia = el("p", { class: "ref-nome", id: `item-${n}-ref`, "aria-live": "polite" });
  idProduto.setAttribute("aria-describedby", `erro-item-${n}-id_produto item-${n}-ref`);
  for (const nome of ["quantidade", "valor_unitario"]) {
    const valor = item[nome];
    entradas[nome].value = valor === null || valor === undefined ? "" : String(valor);
  }
  const parecidos = el("div", { class: "parecidos", role: "status", hidden: true });
  idProduto.camposDados = [[entradas.nome_produto, "nome_produto"], [entradas.gtin, "gtin"], [entradas.unidade, "unidade"]];
  idProduto.caixaParecidos = parecidos;

  const linha = el("div", { class: "linha-item" },
    el("span", { class: "item-numero", "aria-hidden": "true" }),
    campoItem("campo-id", estado.modoZero ? "Id do produto (se já cadastrado)" : "Id do produto *", idProduto,
              `erro-item-${n}-id_produto`, idProduto.referencia),
    campoItem("campo-qtd", "Quantidade *", entradas.quantidade, `erro-item-${n}-quantidade`),
    campoItem("campo-unit", "Valor unitário *", entradas.valor_unitario, `erro-item-${n}-valor_unitario`),
    campoItem("campo-produto", "Nome do produto", entradas.nome_produto, `erro-item-${n}-nome_produto`),
    campoItem("campo-gtin", "GTIN", entradas.gtin, `erro-item-${n}-gtin`),
    campoItem("campo-unidade", "Unidade", entradas.unidade, `erro-item-${n}-unidade`),
    parecidos,
    el("button", { type: "button", class: "btn-icone perigo", title: "Remover produto", "aria-label": "Remover produto",
                   onclick: () => { cancelarConsultas(idProduto); linha.remove(); atualizarItens(); } }, icone("excluir")),
  );
  linha.addEventListener("input", (e) => limparErro(e.target));
  idProduto.addEventListener("input", () => {
    cancelarConsultas(idProduto);
    sincronizarBloqueio(idProduto);
    consultarId(idProduto);
  });
  entradas.gtin.addEventListener("input", () =>
    procurarParecidos(entradas.gtin, "produto", parecidos, (id, dados) => usarId(idProduto, id, dados)));

  // Na alteração, o item vem do SQLite com o nome do produto: o nome aparece sem consultar de novo.
  const temDados = item.id_produto !== undefined && item.id_produto !== null && item.nome_produto !== undefined;
  reiniciarId(idProduto, item.id_produto, temDados ? item : null);
  sincronizarBloqueio(idProduto);
  if (item.id_produto !== undefined && item.id_produto !== null && !temDados) consultarId(idProduto);

  $("#itens").append(linha);
  atualizarItens();
  if (focar) idProduto.focus();
}

function atualizarItens() {
  const linhas = $$("#itens .linha-item");
  linhas.forEach((linha, i) => {
    $(".item-numero", linha).textContent = i + 1;
    $(":scope > .btn-icone", linha).setAttribute("aria-label", `Remover produto ${i + 1}`);
  });
  $("#itens-vazio").hidden = linhas.length > 0;
}

// ---------------------------------------------------------------- abrir o formulário
// `nota` vem do `/edicao` (SQLite): vendedor/comprador com `id_participante` e itens com `id_produto`.
function abrirFormulario(nota = null, zero = false) {
  estado.idEmEdicao = nota ? nota.id_nota : null;
  estado.modoZero = zero;
  const form = $("#form-nota");
  form.reset();
  limparErros();
  $$("#itens .linha-item [name='id_produto']").forEach(cancelarConsultas);
  $("#itens").replaceChildren();
  contadorItens = 0;
  form.classList.toggle("modo-zero", zero);
  $$("#form-nota [data-rotulo-padrao]").forEach((rotulo) => {
    rotulo.textContent = zero ? rotulo.dataset.rotuloZero : rotulo.dataset.rotuloPadrao;
  });

  const id = nota ? nota.id_nota : null;
  $("#titulo-form").textContent = nota
    ? (zero ? `Alterar nota fiscal ${id} (tudo do zero)` : `Editar nota fiscal ${id}`)
    : (zero ? "Inserir nota fiscal (tudo do zero)" : "Nova nota fiscal");
  $("#subtitulo-form").textContent = [
    zero ? "Para cada participante e produto, informe o id de um cadastro existente ou os dados de um novo."
         : "Informe os ids de participantes e produtos já cadastrados.",
    nota ? "Os itens informados substituem os atuais." : "",
    "Campos com * são obrigatórios.",
  ].filter(Boolean).join(" ");
  $("#n-id").textContent = nota ? String(id) : "Gerado automaticamente";
  $("#btn-salvar .rotulo-btn").textContent = nota ? "Salvar alterações" : "Cadastrar nota fiscal";

  if (nota) $("#n-data").value = nota.data_emissao ? String(nota.data_emissao).slice(0, 10) : "";
  for (const [prefixo, papel] of PESSOAS) {
    const c = camposPessoa(prefixo);
    const p = (nota && nota[papel]) || {};
    reiniciarId(c.id, p.id_participante, p.nome !== undefined ? p : null);
    sincronizarBloqueio(c.id);
  }
  if (nota) (nota.itens || []).forEach((item) => adicionarItem(item));
  else adicionarItem();

  abrirModal($("#modal-form"));
  $(".modal-corpo", $("#modal-form")).scrollTop = 0;
  $("#n-data").focus();
}

async function editarNota(id, zero = false) {
  if (!exigirEscrita()) return;
  if (estado.abrindoEdicao) return;                      // evita abrir duas vezes com cliques repetidos
  estado.abrindoEdicao = true;
  try {
    abrirFormulario(await chamarApi(`${API}/${encodeURIComponent(id)}/edicao`, {}, SEM_STATUS), zero);
  } catch (erro) {
    notificar("erro", "Não foi possível carregar a nota para edição", erro.message);
    if (erro.status === 404) carregarLista();
  } finally {
    estado.abrindoEdicao = false;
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

// Regras do cliente (o servidor repete todas): data; vendedor e comprador (id válido OU, no modo "tudo do zero",
// nome + documento); pelo menos 1 item; por item id_produto (ou, no modo "tudo do zero", nome + unidade),
// quantidade > 0 e valor unitário >= 0. Nenhum total é validado: o sistema calcula.
function validarFormulario() {
  limparErros();
  const erros = [];
  const avisos = [];
  const exigir = (input, condicao, mensagem) => { if (!condicao) { marcarErro(input, mensagem); erros.push(input); } };
  const vazio = (input) => input.value.trim() === "" && !conteudoInvalido(input);
  const exigirId = (input, rotulo) => {
    const valor = input.value.trim();
    if (!idValido(valor)) { exigir(input, false, `O id ${rotulo} deve ser um número inteiro positivo.`); return; }
    const consulta = input.consulta;
    if (consulta && consulta.valor === valor && consulta.estado === "inexistente")
      exigir(input, false, input.referencia.textContent || `Não existe ${rotulo} com o id ${valor}.`);
  };

  exigir($("#n-data"), !vazio($("#n-data")) && !conteudoInvalido($("#n-data")), "Informe a data de emissão.");

  for (const [prefixo, papel] of PESSOAS) {
    const c = camposPessoa(prefixo);
    if (!vazio(c.id)) exigirId(c.id, `do ${papel}`);
    else if (!estado.modoZero) exigir(c.id, false, `Informe o id do ${papel}.`);
    else {
      exigir(c.nome, !vazio(c.nome), `Informe o nome do ${papel} novo (ou o id de um já cadastrado).`);
      exigir(c.documento, !vazio(c.documento), `Informe o CPF ou CNPJ do ${papel} novo.`);
    }
  }

  const linhas = $$("#itens .linha-item");
  if (!linhas.length) avisos.push("A nota precisa de pelo menos um item.");
  for (const linha of linhas) {
    const campo = (nome) => $(`[name="${nome}"]`, linha);
    if (!vazio(campo("id_produto"))) exigirId(campo("id_produto"), "do produto");
    else if (!estado.modoZero) exigir(campo("id_produto"), false, "Informe o id do produto.");
    else {
      exigir(campo("nome_produto"), !vazio(campo("nome_produto")), "Informe o nome do produto novo (ou o id de um já cadastrado).");
      exigir(campo("unidade"), !vazio(campo("unidade")), "Informe a unidade.");
    }
    const qtd = campo("quantidade");
    exigir(qtd, !vazio(qtd) && !conteudoInvalido(qtd) && Number(qtd.value) > 0,
           vazio(qtd) ? "Informe a quantidade." : "A quantidade deve ser um número maior que zero.");
    const unit = campo("valor_unitario");
    exigir(unit, !vazio(unit) && !conteudoInvalido(unit) && Number(unit.value) >= 0,
           vazio(unit) ? "Informe o valor unitário." : "O valor unitário deve ser um número maior ou igual a zero.");
  }

  if (erros.length || avisos.length) {
    const partes = [...avisos];
    if (erros.length) partes.push(erros.length === 1 ? "Corrija o campo destacado." : `Corrija os ${erros.length} campos destacados.`);
    mostrarAlertaForm(partes.join(" "));
    (erros[0] || $("#btn-add-item")).focus();
  }
  return erros.length === 0 && avisos.length === 0;
}

function mostrarAlertaForm(texto) {
  const alerta = $("#alerta-form");
  alerta.replaceChildren(icone("erro"), el("span", { text: texto }));
  alerta.hidden = false;
}

// Erros 422 trazem "loc": do pydantic (ex.: ["body","itens",0,"quantidade"]) ou das regras do ORM
// (`{"type": "regra", "loc": ["body", *campo]}`, ex.: ["body","id_vendedor"]). Cada erro é levado ao campo.
function traduzirErro(e) {
  const mapa = {
    missing: "Campo obrigatório.",
    string_too_short: "Campo obrigatório.",
    string_too_long: "Texto maior que o permitido.",
    string_type: "Informe um texto.",
    greater_than: "Deve ser maior que zero.",
    greater_than_equal: "Não pode ser negativo.",
    less_than_equal: "Número maior que o permitido.",
    int_parsing: "Informe um número inteiro.",
    int_type: "Informe um número inteiro.",
    date_from_datetime_parsing: "Data inválida.",
    date_parsing: "Data inválida.",
    date_type: "Data inválida.",
    too_short: "A nota precisa de pelo menos um item.",
    extra_forbidden: "Campo não permitido: os totais são calculados pelo sistema.",
  };
  if (mapa[e.type]) return mapa[e.type];
  return String(e.msg || "Valor inválido.").replace(/^Value error, /, "");
}

const CAMPOS_ITEM = ["id_produto", "quantidade", "valor_unitario", "nome_produto", "gtin", "unidade"];

function campoDoErro(loc) {
  const caminho = (loc || []).filter((p) => p !== "body");
  if (!caminho.length) return null;
  if (caminho[0] === "data_emissao") return $("#n-data");
  const prefixo = { vendedor: "v", comprador: "c", id_vendedor: "v", id_comprador: "c" }[caminho[0]];
  if (prefixo) {
    if (caminho[1] === "nome" || caminho[1] === "documento") return $(`#${prefixo}-${caminho[1]}`);
    return $(`#${prefixo}-id`);                     // id inexistente, id e dados juntos ou nenhum dos dois
  }
  if (caminho[0] === "itens" && Number.isInteger(caminho[1])) {
    const linha = $$("#itens .linha-item")[caminho[1]];
    if (!linha) return null;
    const ultimo = caminho[caminho.length - 1];
    return $(`[name="${CAMPOS_ITEM.includes(ultimo) ? ultimo : "id_produto"}"]`, linha);
  }
  return null;                                       // ex.: ["itens"] (nota sem item): vai para o alerta
}

function mostrarErrosServidor(erro) {
  if (!Array.isArray(erro.detalhe)) { mostrarAlertaForm(erro.message); return; }
  const soltos = [];
  let primeiro = null;
  for (const e of erro.detalhe) {
    const input = campoDoErro(e.loc);
    const visivel = input && input.tagName === "INPUT" && !input.disabled && input.offsetParent !== null;
    if (visivel) { marcarErro(input, traduzirErro(e)); primeiro = primeiro || input; }
    else soltos.push(traduzirErro(e));
  }
  mostrarAlertaForm(soltos.length ? soltos.join(" ") : "O servidor recusou alguns campos. Verifique os itens destacados.");
  if (primeiro) primeiro.focus();
}

// ---------------------------------------------------------------- envio
// Com ID preenchido vai SÓ o id; sem ID (modo "tudo do zero"), só os dados do cadastro novo. O corpo nunca leva
// `valor_total`, `tipo_pessoa` nem `origem` (a API recusa campos extras com 422). Quantidade e valor unitário vão como
// TEXTO, como o SQLite guarda (o `<input type="number">` já entrega o número com ponto decimal).
// RN19: nome, documento, nome do produto, GTIN e unidade vão COMO FORAM DIGITADOS (acentos, máscaras e espaços).
// GTIN vazio vai como null (sem GTIN); só com espaços vai como digitado e o servidor o trata como "sem GTIN".
function lerPessoa(prefixo) {
  const c = camposPessoa(prefixo);
  const id = c.id.value.trim();
  if (id) return { id_participante: Number(id) };
  return { nome: c.nome.value, documento: c.documento.value };
}

function lerItem(linha) {
  const v = (nome) => $(`[name="${nome}"]`, linha).value;
  const id = v("id_produto").trim();
  const item = id
    ? { id_produto: Number(id) }
    : { produto: { nome_produto: v("nome_produto"), gtin: v("gtin") === "" ? null : v("gtin"), unidade: v("unidade") } };
  item.quantidade = v("quantidade").trim();
  item.valor_unitario = v("valor_unitario").trim();
  return item;
}

function lerFormulario() {
  return {
    data_emissao: $("#n-data").value,
    vendedor: lerPessoa("v"),
    comprador: lerPessoa("c"),
    itens: $$("#itens .linha-item").map(lerItem),
  };
}

// Depois do 201/200 a nota está no SQLite; a lista (Elasticsearch) só muda quando a integração a sincronizar, e a tela
// acompanha isso em `acompanharSincronizacao`. Com a gravação bloqueada, o envio não sai (o aviso já está no formulário).
async function salvar(evento) {
  evento.preventDefault();
  if (estado.salvando || !estado.escrita) return;        // envio duplicado (Enter repetido, duplo clique) ou bloqueado
  if (!validarFormulario()) return;
  const botao = $("#btn-salvar");
  estado.salvando = true;
  definirOcupado(botao, true);
  const editando = estado.idEmEdicao;
  try {
    const nota = lerFormulario();
    const resposta = editando
      ? await chamarApi(`${API}/${encodeURIComponent(editando)}`, { method: "PUT", body: JSON.stringify(nota) }, SEM_STATUS)
      : await chamarApi(API, { method: "POST", body: JSON.stringify(nota) }, SEM_STATUS);
    fecharModal($("#modal-form"));
    notificar("sucesso", `Nota ${resposta.id_nota} gravada`, resposta.mensagem);
    acompanharSincronizacao(resposta.id_nota, editando ? "alterada" : "criada");
  } catch (erro) {
    if (erro.status === 422) mostrarErrosServidor(erro);
    else if (erro.status === 503) {                      // a API recusou a gravação (estado mudou) ou o SQLite caiu
      mostrarAlertaForm(erro.message);
      bloquearAteConfirmar(erro.message);
    }
    else if (erro.status === 404) {
      fecharModal($("#modal-form"));
      notificar("erro", "A nota não existe mais", erro.message);
      carregarLista();
    } else {
      mostrarAlertaForm(erro.message);
      notificar("erro", "Não foi possível salvar a nota", erro.message);
    }
  } finally {
    estado.salvando = false;
    definirOcupado(botao, false);
  }
}

// ================================================================ DELETE
// Fluxo "Excluir no /crud": com confirmação, a API apaga a nota e os itens no SQLite (participantes e produtos ficam,
// RN05); o evento remove o documento do Elasticsearch, e a tela acompanha até a nota sair da lista.
function pedirExclusao(nota) {
  if (!exigirEscrita()) return;
  estado.idParaExcluir = nota._id;
  const texto = $("#texto-excluir");
  texto.replaceChildren("A nota ", el("strong", { text: nota._id }),
    ` de ${formatarData(nota.data_emissao)}, emitida por `, el("strong", { text: (nota.vendedor || {}).nome || "—" }),
    ", no valor de ", el("strong", { text: formatarMoeda(nota.valor_total) }),
    ", será excluída do banco relacional (SQLite), com todos os seus itens, e depois removida do Elasticsearch pela "
    + "integração. Os participantes e os produtos continuam cadastrados.");
  abrirModal($("#modal-excluir"));
}

async function confirmarExclusao() {
  const id = estado.idParaExcluir;
  if (!id || !estado.escrita) return;
  const botao = $("#btn-confirmar-exclusao");
  if (botao.dataset.ocupado === "1") return;             // clique repetido
  definirOcupado(botao, true);
  try {
    const resposta = await chamarApi(`${API}/${encodeURIComponent(id)}`, { method: "DELETE" }, SEM_STATUS);
    fecharModal($("#modal-excluir"));
    estado.idParaExcluir = null;
    notificar("sucesso", `Nota ${resposta.id_nota} excluída`, resposta.mensagem);
    acompanharSincronizacao(resposta.id_nota, "excluida");
  } catch (erro) {
    if (erro.status === 503) {                           // fica aberto: a exclusão pode ser confirmada ao liberar
      bloquearAteConfirmar(erro.message);
      notificar("erro", "Não foi possível excluir a nota", erro.message);
      return;
    }
    fecharModal($("#modal-excluir"));
    estado.idParaExcluir = null;
    notificar("erro", "Não foi possível excluir a nota", erro.message);
    if (erro.status === 404) carregarLista();
  } finally {
    definirOcupado(botao, false);
  }
}

// ================================================================ acompanhamento da sincronização (RN15)
// Depois de cada gravação, `GET /crud/api/notas/{id}/situacao` (T7.7: "sincronizada" | "pendente" | "falha") a cada
// 1,5 s, no máximo 40 vezes (~60 s). Cada nota tem o seu acompanhamento (várias ao mesmo tempo); a próxima consulta só
// é agendada quando a anterior termina, e uma nova gravação da MESMA nota substitui o acompanhamento anterior (`seq`).
//   sincronizada   recarrega a lista (uma vez só, mesmo com várias terminando juntas) e some depois de alguns segundos.
//   falha          a gravação vale (RN15), mas o envio falhou: remete a /integracao, onde se reenvia (RN18).
//   limite         40 consultas sem confirmação: avisa, sem consultar mais, e oferece "Verificar de novo".
// Falha de rede ou 503 na consulta conta como tentativa e não interrompe o acompanhamento.
const INTERVALO_SITUACAO_MS = 1500;
const MAX_CONSULTAS_SITUACAO = 40;
const TEMPO_AVISO_CONCLUIDO_MS = 6000;
const VERBOS_OPERACAO = { criada: "cadastrada", alterada: "alterada", excluida: "excluída" };

function acompanharSincronizacao(idNota, operacao) {
  const id = Number(idNota);
  let acomp = estado.sincronizacoes.get(id);
  if (acomp) clearTimeout(acomp.timer);
  else {
    acomp = { id, seq: 0, item: el("li", { class: "sync-item" }) };
    estado.sincronizacoes.set(id, acomp);
    $("#sync-status").append(acomp.item);
  }
  Object.assign(acomp, { operacao, tentativas: 0, pendente: true, seq: acomp.seq + 1 });
  $("#sync-status").hidden = false;
  mostrarSincronizacao(acomp, "pendente", textoPendente(acomp));
  atualizarLinhaDaNota(id);
  agendarSituacao(acomp);
}

function textoPendente(acomp, problema = "") {
  const destino = acomp.operacao === "excluida" ? "Removendo do Elasticsearch…" : "Sincronizando com o Elasticsearch…";
  return `Nota ${acomp.id} ${VERBOS_OPERACAO[acomp.operacao]} no SQLite. ${destino}${problema}`;
}

function agendarSituacao(acomp) {
  const seq = acomp.seq;
  acomp.timer = setTimeout(async () => {
    if (seq !== acomp.seq) return;
    acomp.tentativas += 1;
    let situacao = null;
    let problema = "";
    try {
      situacao = (await chamarApi(`${API}/${acomp.id}/situacao`, {}, SEM_STATUS)).situacao;
    } catch (erro) {
      problema = ` Não foi possível consultar a situação agora (${erro.message}); nova tentativa em instantes.`;
    }
    if (seq !== acomp.seq) return;                       // substituído por uma gravação mais nova da mesma nota
    if (situacao === "sincronizada") concluirSincronizacao(acomp);
    else if (situacao === "falha") encerrarSincronizacao(acomp, "falha");
    else if (acomp.tentativas >= MAX_CONSULTAS_SITUACAO) encerrarSincronizacao(acomp, "limite");
    else {
      mostrarSincronizacao(acomp, "pendente", textoPendente(acomp, problema));
      agendarSituacao(acomp);
    }
  }, INTERVALO_SITUACAO_MS);
}

function concluirSincronizacao(acomp) {
  acomp.pendente = false;
  const verbo = VERBOS_OPERACAO[acomp.operacao];
  const excluida = acomp.operacao === "excluida";
  mostrarSincronizacao(acomp, "sincronizada", excluida
    ? `Nota ${acomp.id} excluída e removida do Elasticsearch.`
    : `Nota ${acomp.id} ${verbo} e sincronizada com o Elasticsearch.`,
    excluida ? null : el("button", { type: "button", class: "btn btn-secundario btn-pequeno", text: "Ver nota",
                                     onclick: () => verNota(String(acomp.id)) }));
  atualizarLinhaDaNota(acomp.id);
  agendarRecargaLista();
  const seq = acomp.seq;
  setTimeout(() => { if (seq === acomp.seq) removerSincronizacao(acomp); }, TEMPO_AVISO_CONCLUIDO_MS);
}

function encerrarSincronizacao(acomp, motivo) {
  acomp.pendente = false;
  const verbo = VERBOS_OPERACAO[acomp.operacao];
  const integracao = el("a", { href: "/integracao", text: "/integracao" });
  if (motivo === "falha") {
    mostrarSincronizacao(acomp, "falha", el("span", {},
      `A nota ${acomp.id} foi ${verbo} no SQLite e a gravação vale, mas o envio ao Elasticsearch falhou. `,
      "Veja e reenvie em ", integracao, "."));
  } else {
    mostrarSincronizacao(acomp, "limite", el("span", {},
      `A nota ${acomp.id} foi ${verbo} no SQLite, mas ainda não chegou ao Elasticsearch depois de 60 s. `,
      "A lista muda quando a integração a sincronizar; acompanhe em ", integracao, "."),
      el("button", { type: "button", class: "btn btn-secundario btn-pequeno", text: "Verificar de novo",
                     onclick: () => acompanharSincronizacao(acomp.id, acomp.operacao) }));
  }
  atualizarLinhaDaNota(acomp.id);
  agendarRecargaLista();
}

function mostrarSincronizacao(acomp, situacao, texto, extra = null) {
  const icones = { sincronizada: "ok", falha: "erro", limite: "alerta" };
  acomp.item.dataset.situacao = situacao;
  const partes = [
    situacao === "pendente" ? el("span", { class: "spinner", "aria-hidden": "true" }) : icone(icones[situacao]),
    el("span", { class: "sync-texto" }, texto),
    extra,
    situacao === "pendente" ? null : el("button", { type: "button", class: "btn-icone", "aria-label": `Fechar aviso da nota ${acomp.id}`,
                                                    title: "Fechar aviso", onclick: () => removerSincronizacao(acomp) }, icone("fechar")),
  ];
  acomp.item.replaceChildren(...partes.filter(Boolean));     // replaceChildren escreveria "null" como texto
}

function removerSincronizacao(acomp) {
  clearTimeout(acomp.timer);
  acomp.seq += 1;
  acomp.item.remove();
  estado.sincronizacoes.delete(acomp.id);
  $("#sync-status").hidden = estado.sincronizacoes.size === 0;
  atualizarLinhaDaNota(acomp.id);
}

function atualizarLinhaDaNota(id) {
  $$("#tabela tr.linha-nota").filter((tr) => Number(tr.dataset.id) === id).forEach(marcarLinhaSincronizando);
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
$("#btn-add-item").addEventListener("click", () => { adicionarItem({}, true); $("#alerta-form").hidden = true; });
$("#form-nota").addEventListener("input", (e) => {
  if (e.target.closest(".linha-item")) return;      // itens tratam o próprio evento
  limparErro(e.target);
});
$("#form-nota").addEventListener("submit", salvar);
$("#btn-confirmar-exclusao").addEventListener("click", confirmarExclusao);
$("#btn-menu").addEventListener("click", () => alternarMenu(!$("#lateral").classList.contains("aberta")));
$("#cortina").addEventListener("click", () => alternarMenu(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("#lateral").classList.contains("aberta")) alternarMenu(false); });
window.matchMedia("(min-width: 1201px)").addEventListener("change", (m) => { if (m.matches) alternarMenu(false); });

document.addEventListener("visibilitychange", () => { if (!document.hidden) verificarIntegracao(); });

definirEscrita(false, $("#aviso-integracao-texto").textContent, "verificando");   // bloqueada até confirmar
verificarIntegracao();
carregarLista();
carregarIndicadores();
