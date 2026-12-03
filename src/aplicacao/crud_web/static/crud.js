// Página /crud (integrante 5): CRUD de notas fiscais no Elasticsearch via API REST /crud/api/notas.
const API = "/crud/api/notas";
const POR_PAGINA = 20;
const $ = (s) => document.querySelector(s);

let offset = 0;
let total = 0;
let idEmEdicao = null;      // null = cadastro; string = _id da nota em edição
let notaOriginal = null;    // nota carregada para edição (preserva id_participante / id_produto)

// ---------------------------------------------------------------- utilidades
const moeda = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const formatarMoeda = (v) => (v === null || v === undefined || v === "" ? "—" : moeda.format(Number(v)));
const formatarData = (d) => (d ? d.split("-").reverse().join("/") : "—");

function mostrarMensagem(texto, tipo = "ok") {
  const m = $("#mensagem");
  m.textContent = texto;
  m.className = "mensagem " + tipo;
  m.hidden = false;
  m.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
const esconderMensagem = () => { $("#mensagem").hidden = true; };

// Lê o "detail" do FastAPI: texto (HTTPException) ou lista de erros (validação pydantic).
function textoDoErro(detail, status) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((e) => {
      const campo = (e.loc || []).filter((p) => p !== "body" && p !== "query").join(" › ");
      return campo ? `${campo}: ${e.msg}` : e.msg;
    }).join(" | ");
  }
  return `Erro HTTP ${status}`;
}

async function chamarApi(url, opcoes = {}) {
  let resposta;
  try {
    resposta = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opcoes });
  } catch (_) {
    throw new Error("Não foi possível falar com o servidor.");
  }
  let corpo = null;
  try { corpo = await resposta.json(); } catch (_) { /* resposta sem JSON */ }
  if (!resposta.ok) throw new Error(textoDoErro(corpo && corpo.detail, resposta.status));
  return corpo;
}

function botao(texto, classe, aoClicar) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = classe;
  b.textContent = texto;
  b.addEventListener("click", aoClicar);
  return b;
}

function celula(texto, classe) {
  const td = document.createElement("td");
  td.textContent = texto;
  if (classe) td.className = classe;
  return td;
}

// ---------------------------------------------------------------- READ (lista)
function filtrosAtuais() {
  const p = new URLSearchParams({ limit: POR_PAGINA, offset });
  const valores = {
    texto: $("#f-texto").value.trim(),
    data_inicial: $("#f-data-ini").value,
    data_final: $("#f-data-fim").value,
    origem: $("#f-origem").value,
  };
  for (const [chave, valor] of Object.entries(valores)) if (valor) p.set(chave, valor);
  return p;
}

async function carregarLista() {
  const corpo = $("#tabela");
  try {
    const dados = await chamarApi(`${API}?${filtrosAtuais()}`);
    total = dados.total;
    renderizarLista(dados.notas);
  } catch (erro) {
    total = 0;
    corpo.replaceChildren();
    mostrarMensagem("Erro ao listar notas: " + erro.message, "erro");
  }
  atualizarPaginacao();
}

function renderizarLista(notas) {
  const corpo = $("#tabela");
  corpo.replaceChildren();
  if (notas.length === 0) {
    const tr = document.createElement("tr");
    const td = celula("Nenhuma nota fiscal encontrada.", "vazio");
    td.colSpan = 8;
    tr.append(td);
    corpo.append(tr);
    return;
  }
  for (const n of notas) {
    const tr = document.createElement("tr");
    const acoes = document.createElement("td");
    acoes.className = "acoes";
    acoes.append(
      botao("Ver", "sec peq", () => verNota(n._id)),
      botao("Editar", "sec peq", () => editarNota(n._id)),
      botao("Excluir", "perigo peq", () => excluirNota(n._id)),
    );
    tr.append(
      celula(n._id),
      celula(formatarData(n.data_emissao)),
      celula(n.vendedor ? n.vendedor.nome : "—"),
      celula(n.comprador ? n.comprador.nome : "—"),
      celula(String((n.itens || []).length), "num"),
      celula(formatarMoeda(n.valor_total), "num"),
      celula(n.origem || "—"),
      acoes,
    );
    corpo.append(tr);
  }
}

function atualizarPaginacao() {
  const fim = Math.min(offset + POR_PAGINA, total);
  $("#info-pagina").textContent = total ? `${offset + 1}–${fim} de ${total} nota(s)` : "0 notas";
  $("#btn-anterior").disabled = offset === 0;
  $("#btn-proxima").disabled = fim >= total || offset + POR_PAGINA >= 10000;
}

// ---------------------------------------------------------------- READ (detalhe)
async function verNota(id) {
  esconderMensagem();
  try {
    const nota = await chamarApi(`${API}/${encodeURIComponent(id)}`);
    $("#detalhe-id").textContent = id;
    $("#detalhe-json").textContent = JSON.stringify(nota, null, 2);
    $("#secao-detalhe").hidden = false;
    $("#secao-detalhe").scrollIntoView({ behavior: "smooth" });
  } catch (erro) {
    mostrarMensagem("Erro ao consultar a nota: " + erro.message, "erro");
  }
}

// ---------------------------------------------------------------- formulário (CREATE / UPDATE)
function adicionarLinhaItem(item = {}) {
  const tr = document.createElement("tr");
  const campos = [
    ["nome_produto", "text", { maxLength: 100 }],
    ["gtin", "text", { maxLength: 20 }],
    ["unidade", "text", { maxLength: 20, required: true }],
    ["quantidade", "number", { min: "0", step: "any", required: true }],
    ["valor_unitario", "number", { min: "0", step: "0.01", required: true }],
    ["valor_total", "number", { min: "0", step: "0.01", placeholder: "auto" }],
  ];
  for (const [nome, tipo, atributos] of campos) {
    const td = document.createElement("td");
    const input = document.createElement("input");
    input.type = tipo;
    input.name = nome;
    Object.assign(input, atributos);
    input.value = item[nome] ?? "";
    td.append(input);
    tr.append(td);
  }
  tr.idProduto = item.id_produto ?? null;   // guarda o valor original (int no relacional)
  const tdRemover = document.createElement("td");
  tdRemover.append(botao("Remover", "perigo peq", () => tr.remove()));
  tr.append(tdRemover);
  $("#itens").append(tr);
}

function abrirFormulario(nota = null) {
  esconderMensagem();
  idEmEdicao = nota ? nota._id : null;
  notaOriginal = nota;
  $("#titulo-form").textContent = nota ? `Editar nota ${nota._id}` : "Nova nota fiscal";
  $("#form-nota").reset();
  $("#form-nota").querySelectorAll(".tocado").forEach((e) => e.classList.remove("tocado"));
  $("#itens").replaceChildren();

  if (nota) {
    $("#n-data").value = nota.data_emissao || "";
    $("#n-valor").value = nota.valor_total ?? "";
    for (const [prefixo, papel] of [["v", "vendedor"], ["c", "comprador"]]) {
      const p = nota[papel] || {};
      $(`#${prefixo}-nome`).value = p.nome || "";
      $(`#${prefixo}-documento`).value = p.documento || "";
      $(`#${prefixo}-tipo`).value = p.tipo_pessoa || "";
    }
    (nota.itens || []).forEach((item) => adicionarLinhaItem(item));
  } else {
    adicionarLinhaItem();
  }
  $("#secao-form").hidden = false;
  $("#secao-form").scrollIntoView({ behavior: "smooth" });
  $("#n-data").focus();
}

function fecharFormulario() {
  $("#secao-form").hidden = true;
  idEmEdicao = null;
  notaOriginal = null;
}

const valorOuNulo = (v) => (v === "" ? null : v);
const numeroOuNulo = (v) => (v === "" ? null : Number(v));

function lerParticipante(prefixo, papel) {
  const original = (notaOriginal && notaOriginal[papel]) || {};
  return {
    id_participante: original.id_participante ?? null,   // mantém o vínculo com o relacional
    nome: $(`#${prefixo}-nome`).value.trim(),
    documento: $(`#${prefixo}-documento`).value.trim(),
    tipo_pessoa: valorOuNulo($(`#${prefixo}-tipo`).value),
  };
}

function lerFormulario() {
  const itens = [...$("#itens").querySelectorAll("tr")].map((tr) => {
    const v = (nome) => tr.querySelector(`[name="${nome}"]`).value.trim();
    return {
      id_produto: tr.idProduto,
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

function somarItens() {
  let soma = 0;
  for (const tr of $("#itens").querySelectorAll("tr")) {
    const v = (nome) => Number(tr.querySelector(`[name="${nome}"]`).value || 0);
    soma += tr.querySelector('[name="valor_total"]').value ? v("valor_total") : v("quantidade") * v("valor_unitario");
  }
  $("#n-valor").value = soma.toFixed(2);
}

async function salvar(evento) {
  evento.preventDefault();
  const form = $("#form-nota");
  if (!form.checkValidity()) {
    form.querySelectorAll("input, select").forEach((e) => e.classList.add("tocado"));
    mostrarMensagem("Preencha os campos obrigatórios destacados.", "erro");
    form.reportValidity();
    return;
  }
  const btn = $("#btn-salvar");
  btn.disabled = true;
  try {
    const nota = lerFormulario();
    const resposta = idEmEdicao
      ? await chamarApi(`${API}/${encodeURIComponent(idEmEdicao)}`, { method: "PUT", body: JSON.stringify(nota) })
      : await chamarApi(API, { method: "POST", body: JSON.stringify(nota) });
    fecharFormulario();
    await carregarLista();
    mostrarMensagem(`${resposta.mensagem} (ID: ${resposta._id})`, "ok");
  } catch (erro) {
    mostrarMensagem("Não foi possível salvar: " + erro.message, "erro");
  } finally {
    btn.disabled = false;
  }
}

async function editarNota(id) {
  try {
    abrirFormulario(await chamarApi(`${API}/${encodeURIComponent(id)}`));
  } catch (erro) {
    mostrarMensagem("Erro ao carregar a nota para edição: " + erro.message, "erro");
  }
}

// ---------------------------------------------------------------- DELETE
async function excluirNota(id) {
  if (!confirm(`Excluir definitivamente a nota ${id}?`)) return;
  try {
    const resposta = await chamarApi(`${API}/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (idEmEdicao === id) fecharFormulario();
    $("#secao-detalhe").hidden = true;
    if (offset > 0 && offset >= total - 1) offset = Math.max(0, offset - POR_PAGINA);
    await carregarLista();
    mostrarMensagem(resposta.mensagem, "ok");
  } catch (erro) {
    mostrarMensagem("Não foi possível excluir: " + erro.message, "erro");
  }
}

// ---------------------------------------------------------------- eventos
$("#form-filtros").addEventListener("submit", (e) => { e.preventDefault(); offset = 0; esconderMensagem(); carregarLista(); });
$("#btn-limpar").addEventListener("click", () => { $("#form-filtros").reset(); offset = 0; esconderMensagem(); carregarLista(); });
$("#btn-anterior").addEventListener("click", () => { offset = Math.max(0, offset - POR_PAGINA); carregarLista(); });
$("#btn-proxima").addEventListener("click", () => { offset += POR_PAGINA; carregarLista(); });
$("#btn-nova").addEventListener("click", () => abrirFormulario());
$("#btn-cancelar").addEventListener("click", fecharFormulario);
$("#btn-add-item").addEventListener("click", () => adicionarLinhaItem());
$("#btn-somar").addEventListener("click", somarItens);
$("#btn-fechar-detalhe").addEventListener("click", () => { $("#secao-detalhe").hidden = true; });
$("#form-nota").addEventListener("submit", salvar);

carregarLista();
