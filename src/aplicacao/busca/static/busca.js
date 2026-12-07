const $ = (s) => document.querySelector(s);
let filtro = { data_inicial: null, data_final: null };
let candidatos = [];   // {coluna, rotulo, valor, score, ativo}
let documentos = [];

async function post(url, corpo) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
  if (!r.ok) {
    let d = r.statusText;
    try { d = (await r.json()).detail || d; } catch (_) {}
    throw new Error(typeof d === "string" ? d : JSON.stringify(d));
  }
  return r.json();
}

function mostrar(etapa) {
  for (const id of ["etapa-a", "etapa-b", "etapa-c"]) $("#" + id).hidden = id !== etapa;
}

function atualizarContador() {
  const n = candidatos.filter((c) => c.ativo).length;
  $("#contador").textContent = `${n} de ${candidatos.length} selecionado(s)`;
  $("#btn-avancar").disabled = n === 0;
}

function renderCandidatos() {
  const raiz = $("#candidatos");
  raiz.replaceChildren();
  const grupos = new Map();
  candidatos.forEach((c) => {
    if (!grupos.has(c.rotulo)) grupos.set(c.rotulo, []);
    grupos.get(c.rotulo).push(c);
  });
  for (const [rotulo, itens] of grupos) {
    const g = document.createElement("div");
    g.className = "grupo";
    const h = document.createElement("h3");
    h.textContent = rotulo;
    const chips = document.createElement("div");
    chips.className = "chips";
    itens.forEach((c) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (c.ativo ? "" : " removido");
      b.setAttribute("aria-pressed", String(c.ativo));
      // [E2 T8.1] Mostrar `c.exibicao || c.valor` (candidatos de id e de GTIN trazem "<valor> : <nome>").
      b.textContent = c.valor;
      const s = document.createElement("small");
      s.textContent = Math.round(c.score) + "%";
      b.append(s);
      b.addEventListener("click", () => {
        c.ativo = !c.ativo;
        b.className = "chip" + (c.ativo ? "" : " removido");
        b.setAttribute("aria-pressed", String(c.ativo));
        atualizarContador();
      });
      chips.append(b);
    });
    g.append(h, chips);
    raiz.append(g);
  }
  atualizarContador();
}

const brl = (v) => (v ?? 0).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const dataBr = (iso) => (iso ? iso.split("-").reverse().join("/") : "");

function renderDocumentos() {
  const tb = $("#tabela");
  tb.replaceChildren();
  documentos.forEach((d) => {
    const tr = document.createElement("tr");
    const cel = (t, cls) => { const td = document.createElement("td"); td.textContent = t; if (cls) td.className = cls; return td; };
    tr.append(
      cel(d.id_nota ?? "—"), cel(dataBr(d.data_emissao)),
      cel(d.vendedor?.nome ?? ""), cel(d.comprador?.nome ?? ""),
      cel((d.itens || []).length, "num"), cel(brl(d.valor_total), "num"),
    );
    tb.append(tr);
  });
}

$("#form-busca").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#msg-a").textContent = "Buscando...";
  filtro = { data_inicial: $("#data-ini").value || null, data_final: $("#data-fim").value || null };
  try {
    const r = await post("/busca/api/candidatos", { termo: $("#termo").value, ...filtro });
    candidatos = r.candidatos.map((c) => ({ ...c, ativo: true }));
    if (!candidatos.length) { $("#msg-a").textContent = "Nenhum elemento semelhante encontrado."; return; }
    $("#msg-a").textContent = "";
    renderCandidatos();
    $("#msg-b").textContent = "";
    mostrar("etapa-b");
  } catch (err) {
    $("#msg-a").textContent = err.message;
  }
});

$("#btn-nova").addEventListener("click", () => { mostrar("etapa-a"); });

$("#btn-avancar").addEventListener("click", async () => {
  // [E2 T8.1] Enviar também `nome: c.nome` em cada selecionado (REF-A).
  const selecionados = candidatos.filter((c) => c.ativo).map((c) => ({ coluna: c.coluna, valor: c.valor }));
  $("#msg-b").textContent = "Recuperando documentos...";
  try {
    const r = await post("/busca/api/documentos", { selecionados, ...filtro });
    documentos = r.documentos;
    $("#resumo").textContent = r.resumo;
    $("#btn-download").disabled = documentos.length === 0;
    renderDocumentos();
    mostrar("etapa-c");
  } catch (err) {
    $("#msg-b").textContent = err.message;
  }
});

$("#btn-voltar").addEventListener("click", () => mostrar("etapa-b"));

$("#btn-download").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(documentos, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "documentos_busca.json";
  a.click();
  URL.revokeObjectURL(a.href);
});
