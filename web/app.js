"use strict";
const TOKEN = document.querySelector('meta[name="token"]').content;
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const st = {
  trabalhos: new Map(), fila: {}, config: {}, presets: {},
  projetos: [], projetoSel: null, selecionados: new Map(),
  detalhes: new Map(), relatorios: new Map(), semCapa: new Set(),
  vista: "fila", busca: "",
};
const ATIVOS = new Set(["espera", "renderizando", "pausado", "erro"]);

// ================================================================ API
async function api(caminho, corpo) {
  const op = { headers: { "X-Token": TOKEN } };
  if (corpo !== undefined) {
    op.method = "POST";
    op.headers["Content-Type"] = "application/json";
    op.body = JSON.stringify(corpo);
  }
  const r = await fetch(caminho, op);
  if (!r.ok) {
    let msg = `${r.status} ${caminho}`;
    try { msg = (await r.json()).erro || msg; } catch { /* sem corpo */ }
    throw new Error(msg);
  }
  return r.json();
}
const comToken = (url) => url + (url.includes("?") ? "&" : "?") + "t=" + TOKEN;
const enc = encodeURIComponent;

// ================================================================ formatação
function duracao(s) {
  if (s == null || isNaN(s)) return "";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
}
function gastoTxt(s) {
  if (!s) return "";
  if (s < 60) return `${Math.round(s)} s`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}`;
}
function falta(s) {
  if (s == null) return "calculando…";
  if (s < 60) return "falta menos de 1 min";
  const m = Math.round(s / 60);
  return m < 60 ? `faltam ${m} min` : `faltam ${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}`;
}
function resolucao(l, a) {
  if (!l || !a) return "";
  const menor = Math.min(l, a);
  const nome = menor >= 2160 ? "4K" : menor >= 1440 ? "1440p" : menor >= 1080 ? "1080p" : menor >= 720 ? "720p" : `${l}×${a}`;
  return a > l ? `${nome} vertical` : nome;
}
const fpsTxt = (f) => (f ? `${Math.round(f * 100) / 100} fps`.replace(".", ",") : "");
const vezes = (x) => `${x.toFixed(1).replace(".", ",")}×`;
function quando(ts) {
  if (!ts) return "";
  const d = Date.now() / 1000 - ts;
  if (d < 60) return "agora";
  if (d < 3600) return `há ${Math.floor(d / 60)} min`;
  if (d < 86400) return `há ${Math.floor(d / 3600)} h`;
  if (d < 86400 * 30) { const n = Math.floor(d / 86400); return `há ${n} dia${n > 1 ? "s" : ""}`; }
  return new Date(ts * 1000).toLocaleDateString("pt-BR");
}
const hoje = (ts) => ts && new Date(ts * 1000).toDateString() === new Date().toDateString();
const nomeArquivo = (p) => p.split(/[\\/]/).pop();
const pastaDe = (p) => p.slice(0, Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/")));
const pastaCurta = (p) => { const partes = p.split(/[\\/]/).filter(Boolean); return partes.slice(-2).join(" › "); };
const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
function el(tag, cls, texto) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (texto != null) e.textContent = texto;
  return e;
}
function svg(caminho, cls = "") {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("aria-hidden", "true");
  if (cls) s.setAttribute("class", cls);
  s.innerHTML = caminho;
  return s;
}
const ICONE = {
  check: '<path d="m5 12 5 5 9-10"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  pausar: '<rect class="cheio" x="6" y="5" width="4" height="14" rx="1"/><rect class="cheio" x="14" y="5" width="4" height="14" rx="1"/>',
  continuar: '<path class="cheio" d="M8 5v14l11-7z"/>',
  alca: '<circle cx="8" cy="6" r="2"/><circle cx="16" cy="6" r="2"/><circle cx="8" cy="12" r="2"/><circle cx="16" cy="12" r="2"/><circle cx="8" cy="18" r="2"/><circle cx="16" cy="18" r="2"/>',
  filme: '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3 9h18M8 5v4M16 5v4"/>',
  olho: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
};
const presetDe = (id) => st.presets[id] || st.presets.h264 || { nome: "", resumo: "" };
const vigiado = (projeto) => (st.config.vigiados || {})[projeto];
function minutos(s) { const m = Math.round(s / 60); return m === 1 ? "1 min" : `${m} min`; }
function nomeTrabalho(t) { return t.timeline === "Principal" ? t.projeto : t.timeline; }
function curtoProjeto(nome) { return nome.replace(/^Aulas \d{4}-\d\d-\d\d - /, "Aulas · ").replace(/^\d{8} - /, ""); }

// ================================================================ projetos (barra lateral + adicionar)
async function carregarProjetos(forcar = false) {
  try { st.projetos = await api("/api/projetos" + (forcar ? "?forcar=1" : "")); } catch { return; }
  if (!st.projetoSel || !st.projetos.some((p) => p.nome === st.projetoSel)) st.projetoSel = st.projetos[0]?.nome || null;
  desenharProjetos();
  desenharAdicionar();
}

function projetoTemProblema(p) {
  return p.timelines.some((t) => st.relatorios.get(p.nome + "\0" + t.id)?.n_offline > 0);
}

function desenharProjetos() {
  const raiz = $("#projetos");
  const b = st.busca.toLowerCase();
  const lista = st.projetos.filter((p) => !b || p.nome.toLowerCase().includes(b) || p.timelines.some((t) => t.nome.toLowerCase().includes(b)));
  raiz.replaceChildren(...lista.map((p) => {
    const item = el("button", "item-nav" + (p.nome === st.projetoSel ? " ativo" : ""));
    item.type = "button";
    item.title = p.nome;
    const vig = vigiado(p.nome);
    item.append(svg(vig ? ICONE.olho : ICONE.filme), el("span", "nome", curtoProjeto(p.nome)));
    if (vig) item.title += " (vigiado: entra na fila sozinho quando muda)";
    if (projetoTemProblema(p)) {
      const pt = el("span", "ponto laranja");
      pt.title = "Mídia offline";
      item.append(pt);
    }
    item.addEventListener("click", () => { st.projetoSel = p.nome; desenharProjetos(); desenharAdicionar(); });
    return item;
  }));
  if (!lista.length) raiz.append(el("div", "fraco pequeno", st.busca ? "Nenhum projeto encontrado." : "Nenhum projeto do CapCut."));
}

function desenharAdicionar() {
  const sel = $("#sel-projeto");
  sel.replaceChildren(...st.projetos.map((p) => new Option(p.nome, p.nome)));
  sel.value = st.projetoSel || "";
  atualizarSeletores();
  const p = st.projetos.find((x) => x.nome === st.projetoSel);
  const raiz = $("#timelines");
  if (!p) { raiz.replaceChildren(); $("#sel-projeto-sub").textContent = ""; atualizarBotaoAdicionar(); return; }
  $("#sel-projeto-sub").textContent = `${plural(p.timelines.length, "timeline", "timelines")} · editado ${quando(p.modificado)}`;
  raiz.replaceChildren(...p.timelines.map((t) => linhaTimeline(p, t)));
  desenharVigia(p);
  atualizarBotaoAdicionar();
}

function desenharVigia(p) {
  const v = vigiado(p.nome);
  const espera = minutos(st.config.vigiar_espera_s || 120);
  $("#cfg-vigiar").checked = !!v;
  if (v) {
    const nomes = p.timelines.filter((t) => v.timelines.includes(t.id)).map((t) => t.nome);
    $("#vigia-txt").textContent = `Vigiando ${nomes.length === 1 ? nomes[0] : plural(nomes.length, "timeline", "timelines")} em ${presetDe(v.preset).nome}. `
      + `Quando você mexer no CapCut e parar por ${espera}, entra na fila sozinho.`;
  } else {
    $("#vigia-txt").textContent = `Ligado, as timelines marcadas entram na fila sozinhas ${espera} depois que você para de editar no CapCut.`;
  }
}

async function alternarVigia(ligar) {
  const p = st.projetos.find((x) => x.nome === st.projetoSel);
  if (!p) return;
  try {
    if (ligar) {
      const marcadas = [...(st.selecionados.get(p.nome) || [])];
      await api("/api/vigiar", { projeto: p.nome, timelines: marcadas, preset: $("#sel-preset").value });
    } else {
      await api("/api/vigiar/parar", { projeto: p.nome });
    }
  } finally {
    await sincronizar();
    desenharProjetos();
    desenharAdicionar();
  }
}

function linhaTimeline(p, t) {
  const chave = p.nome + "\0" + t.id;
  const linha = el("label", "tl");
  const cx = el("input");
  cx.type = "checkbox";
  cx.checked = st.selecionados.get(p.nome)?.has(t.id) || false;
  cx.addEventListener("change", () => {
    const s = st.selecionados.get(p.nome) || new Set();
    if (cx.checked) s.add(t.id); else s.delete(t.id);
    st.selecionados.set(p.nome, s);
    atualizarBotaoAdicionar();
  });
  const marca = el("span", "marca-redonda");
  marca.append(svg(ICONE.check));
  const texto = el("span", "tl-texto");
  const sub = el("span", "tl-sub", "…");
  texto.append(el("div", "tl-nome", t.nome), sub);
  linha.append(cx, marca, texto);
  linha.title = t.nome;

  let preencher = () => {
    const d = st.detalhes.get(chave), r = st.relatorios.get(chave);
    sub.replaceChildren();
    const partes = [];
    if (d) partes.push(duracao(d.duracao_s), resolucao(d.largura, d.altura));
    sub.append(partes.filter(Boolean).join(" · "));
    if (!r) return;
    const sep = () => sub.append(partes.length ? " · " : "");
    if (r.vazia) { sep(); sub.append("vazia"); cx.disabled = true; cx.checked = false; return; }
    if (!r.pode_renderizar) { sep(); sub.append(botaoRelatorio("mídia offline", t.nome, r)); return; }
    if (r.avisos.length) {
      const n = r.avisos.reduce((a, x) => a + x.vezes, 0);
      sep(); sub.append(botaoRelatorio(plural(n, "aviso", "avisos"), t.nome, r));
      return;
    }
    sep(); sub.append("fiel");
  };
  const v = vigiado(p.nome);
  if (v && v.timelines.includes(t.id)) {
    const s = el("span", "selo-vigia", " · vigiada");
    const antes = preencher;
    preencher = () => { antes(); sub.append(s); };
  }
  if (!st.detalhes.has(chave)) api(`/api/detalhes?p=${enc(p.nome)}&tl=${enc(t.id)}`).then((d) => { st.detalhes.set(chave, d); preencher(); }).catch(() => {});
  if (!st.relatorios.has(chave)) api(`/api/relatorio?p=${enc(p.nome)}&tl=${enc(t.id)}`).then((r) => {
    st.relatorios.set(chave, r); preencher();
    if (r.n_offline) desenharProjetos();
  }).catch(() => { sub.textContent = "não consegui ler"; });
  preencher();
  return linha;
}

function botaoRelatorio(texto, titulo, r) {
  const b = el("button", "", texto);
  b.type = "button";
  b.addEventListener("click", (ev) => { ev.preventDefault(); mostrarRelatorio(titulo, r.avisos, r.offline, r.n_offline); });
  return b;
}

function atualizarBotaoAdicionar() {
  let n = 0;
  for (const s of st.selecionados.values()) n += s.size;
  const b = $("#btn-adicionar");
  b.disabled = n === 0;
  b.textContent = n === 0 ? "Escolha as timelines" : n === 1 ? "Adicionar 1 vídeo" : `Adicionar ${n} vídeos`;
}

async function adicionar() {
  const b = $("#btn-adicionar");
  b.disabled = true;
  try {
    for (const [projeto, s] of st.selecionados) {
      if (s.size) await api("/api/adicionar", { projeto, timelines: [...s], preset: $("#sel-preset").value });
    }
    st.selecionados.clear();
    desenharAdicionar();
    mudarVista("fila");
    await sincronizar();
  } finally { atualizarBotaoAdicionar(); }
}

function mostrarRelatorio(titulo, avisos, offline, nOffline) {
  $("#rel-titulo").textContent = titulo;
  const corpo = $("#rel-corpo");
  corpo.replaceChildren();
  nOffline = nOffline || offline.length;
  if (!avisos.length && !nOffline) corpo.append(el("p", "rel-intro", "Tudo neste projeto é reproduzido pelo motor."));
  if (nOffline) {
    corpo.append(el("p", "rel-intro", `${plural(nOffline, "arquivo de mídia não foi encontrado", "arquivos de mídia não foram encontrados")}. Conecte o disco ou a rede e tente de novo:`));
    for (const f of offline.slice(0, 12)) corpo.append(el("div", "rel-arquivo", f));
    if (nOffline > 12) corpo.append(el("div", "rel-arquivo", `… e mais ${nOffline - 12}`));
  }
  if (avisos.length) {
    corpo.append(el("p", "rel-intro", "O vídeo sai, mas sem estes itens (o motor ainda não os reproduz):"));
    for (const a of avisos) {
      const item = el("div", "rel-item");
      item.append(el("span", "", a.item + (a.vezes > 1 ? ` (${a.vezes}×)` : "")),
        el("span", "rel-onde", a.onde.slice(0, 6).join(", ") + (a.onde.length > 6 ? "…" : "")));
      corpo.append(item);
    }
  }
  $("#dlg-relatorio").showModal();
}

// ================================================================ fila
function filtrados() {
  const b = st.busca.toLowerCase();
  return [...st.trabalhos.values()].filter((t) => !b || `${t.projeto} ${t.timeline}`.toLowerCase().includes(b));
}

function desenharTudo() {
  const todos = [...st.trabalhos.values()];
  const ativos = todos.filter((t) => ATIVOS.has(t.estado));
  const feitos = todos.filter((t) => !ATIVOS.has(t.estado));
  const comAvisos = todos.filter((t) => t.estado === "erro" || t.resumo_avisos?.length || t.desatualizado);
  $("#n-fila").textContent = ativos.length;
  $("#n-feitos").textContent = feitos.filter((t) => t.estado === "pronto").length;
  $("#n-avisos").textContent = comAvisos.length;

  const lista = filtrados();
  const atual = lista.find((t) => t.estado === "renderizando" || t.estado === "pausado");
  const seguir = lista.filter((t) => t.estado === "espera" || t.estado === "erro").sort((a, b) => a.ordem - b.ordem);
  const prontos = lista.filter((t) => !ATIVOS.has(t.estado)).sort((a, b) => (b.terminado || 0) - (a.terminado || 0));

  $("#titulo").textContent = { fila: "Fila", feitos: "Concluídos", avisos: "Com avisos" }[st.vista];
  $("#atual").hidden = st.vista !== "fila" || !atual;
  if (atual) desenharAtual(atual);

  if (st.vista === "fila") {
    $("#sec-seguir").hidden = false;
    $("#seguir-titulo").textContent = "A seguir";
    montarLista($("#lista-seguir"), seguir, linhaFila, atual ? "Nada mais na fila." : "Nada na fila. Escolha timelines à direita e adicione.");
    const deHoje = prontos.filter((t) => hoje(t.terminado)).slice(0, 5);
    $("#sec-feitos").hidden = !deHoje.length;
    $("#feitos-titulo").textContent = "Concluídos hoje";
    montarLista($("#lista-feitos"), deHoje, linhaFeito, "");
  } else if (st.vista === "feitos") {
    $("#sec-seguir").hidden = true;
    $("#sec-feitos").hidden = false;
    $("#feitos-titulo").textContent = "Todos";
    montarLista($("#lista-feitos"), prontos, linhaFeito, "Os vídeos prontos aparecem aqui.");
  } else {
    $("#sec-seguir").hidden = false;
    $("#sec-feitos").hidden = true;
    $("#seguir-titulo").textContent = "Precisam de atenção";
    const lis = lista.filter((t) => comAvisos.includes(t));
    montarLista($("#lista-seguir"), lis, (t) => (ATIVOS.has(t.estado) ? linhaFila(t) : linhaFeito(t)), "Nenhum vídeo com avisos.");
  }
  $("#btn-limpar").hidden = !prontos.length;
  atualizarTopo();
}

function montarLista(raiz, itens, fazer, vazio) {
  raiz.replaceChildren(...(itens.length ? itens.map(fazer) : [el("div", "vazio", vazio)]));
}

function miniatura(t, cls = "miniatura") {
  const m = el("div", cls);
  const img = el("img");
  img.alt = "";
  img.loading = "lazy";
  const src = t.tem_previa ? comToken(`/api/previa?id=${t.id}&v=${t._v || t.terminado || 0}`)
    : st.semCapa.has(t.projeto) ? null : comToken(`/api/capa?p=${enc(t.projeto)}`);
  if (src) img.src = src;
  img.addEventListener("error", () => { if (!t.tem_previa) st.semCapa.add(t.projeto); img.removeAttribute("src"); });
  m.append(img);
  return m;
}

function metaTrabalho(t, comProjeto = true) {
  return [comProjeto && t.timeline !== "Principal" ? curtoProjeto(t.projeto) : "", duracao(t.duracao_s),
    resolucao(t.largura, t.altura)].filter(Boolean).join(" · ");
}

function linhaFila(t) {
  const li = el("div", "linha-item");
  li.dataset.id = t.id;
  if (t.estado === "espera") {
    li.draggable = true;
    const alca = el("span", "alca");
    alca.title = "Arraste para mudar a ordem";
    alca.append(svg(ICONE.alca));
    li.append(alca);
    ligarArrasto(li, t);
  } else {
    li.append(el("span", "alca"));
  }
  li.append(miniatura(t));
  const tx = el("div", "texto-item");
  tx.append(el("div", "nome-item", nomeTrabalho(t)));
  if (t.estado === "erro") {
    const m = el("div", "meta-item erro", t.mensagem || "Erro no render");
    m.title = t.mensagem || "";
    tx.append(m);
  } else {
    tx.append(el("div", "meta-item", t.etapa === "interrompido" ? `${metaTrabalho(t)} · continua de onde parou` : metaTrabalho(t)));
  }
  li.append(tx);
  if (t.desatualizado) {
    const b = el("button", "aviso-item", "projeto mudou");
    b.type = "button";
    b.title = "Você mudou o projeto no CapCut depois de pôr na fila. Clique para usar a versão nova.";
    b.addEventListener("click", () => acao(t.id, "atualizar"));
    li.append(b);
  }
  if (t.resumo_avisos?.length) li.append(botaoAvisos(t));
  const pil = el("span", "pilula", presetDe(t.preset).resumo);
  pil.title = presetDe(t.preset).nome;
  li.append(pil);
  li.append(botaoMenu(t));
  return li;
}

function botaoAvisos(t) {
  const n = t.resumo_avisos.reduce((a, x) => a + x.vezes, 0);
  const b = el("button", "aviso-item", plural(n, "aviso", "avisos"));
  b.type = "button";
  b.title = t.resumo_avisos.map((x) => x.item).join(", ");
  b.addEventListener("click", () => mostrarRelatorio(nomeTrabalho(t), t.resumo_avisos, t.offline || [], (t.offline || []).length));
  return b;
}

function linhaFeito(t) {
  const li = el("div", "linha-item feito");
  const pronto = t.estado === "pronto";
  const ic = el("span", pronto ? "check-verde" : "x-cinza");
  ic.append(svg(pronto ? ICONE.check : ICONE.x));
  ic.title = pronto ? "Pronto" : "Cancelado";
  li.append(ic);
  const tx = el("div", "texto-item");
  tx.append(el("div", "nome-item", nomeTrabalho(t)));
  let meta = metaTrabalho(t);
  if (pronto && t.gasto_s) meta += ` · pronto ${quando(t.terminado)} em ${gastoTxt(t.gasto_s)}`;
  if (!pronto) meta += ` · cancelado ${quando(t.terminado)}`;
  tx.append(el("div", "meta-item", meta));
  li.append(tx);
  if (t.resumo_avisos?.length) li.append(botaoAvisos(t));
  if (pronto) {
    const b = el("button", "link", "Mostrar");
    b.type = "button";
    b.title = t.saida;
    b.addEventListener("click", () => acao(t.id, "mostrar"));
    li.append(b);
  }
  li.append(botaoMenu(t));
  return li;
}

// ----- menu "•••" -----
function botaoMenu(t) {
  const b = el("button", "btn-tres", "•••");
  b.type = "button";
  b.setAttribute("aria-label", "Mais opções");
  b.setAttribute("aria-haspopup", "menu");
  b.addEventListener("click", (ev) => { ev.stopPropagation(); abrirMenu(b, t); });
  return b;
}

function abrirMenu(ancora, t) {
  const m = $("#menu");
  const itens = [];
  const add = (texto, fn, perigo) => itens.push({ texto, fn, perigo });
  if (t.estado === "espera") {
    add("Renderizar em seguida", () => acao(t.id, "posicao", { posicao: 0 }));
    add("Renomear arquivo…", () => renomear(t));
    if (t.desatualizado) add("Usar a versão nova do projeto", () => acao(t.id, "atualizar"));
    add("Tirar da fila", () => acao(t.id, "remover"), true);
  } else if (t.estado === "erro") {
    add("Tentar de novo", () => acao(t.id, "repetir"));
    if (t.desatualizado) add("Usar a versão nova do projeto", () => acao(t.id, "atualizar"));
    add("Renomear arquivo…", () => renomear(t));
    add("Tirar da fila", () => acao(t.id, "remover"), true);
  } else if (t.estado === "pronto") {
    add("Mostrar na pasta", () => acao(t.id, "mostrar"));
    add("Renderizar de novo", () => acao(t.id, "repetir"));
    add("Tirar da lista", () => acao(t.id, "remover"));
  } else if (t.estado === "cancelado") {
    add("Renderizar de novo", () => acao(t.id, "repetir"));
    add("Tirar da lista", () => acao(t.id, "remover"));
  }
  m.replaceChildren(...itens.map((i) => {
    const b = el("button", i.perigo ? "perigo" : "", i.texto);
    b.type = "button";
    b.setAttribute("role", "menuitem");
    b.addEventListener("click", () => { fecharMenu(); i.fn(); });
    return b;
  }));
  m.hidden = false;
  const r = ancora.getBoundingClientRect();
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8)) + "px";
  m.style.top = (r.bottom + h + 8 > innerHeight ? r.top - h - 4 : r.bottom + 4) + "px";
  m.querySelector("button")?.focus();
}
function fecharMenu() { $("#menu").hidden = true; }
document.addEventListener("click", (ev) => { if (!$("#menu").contains(ev.target)) fecharMenu(); });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") fecharMenu(); });

// ----- arrastar para reordenar -----
let arrastado = null;
function ligarArrasto(li, t) {
  li.addEventListener("dragstart", (ev) => { arrastado = t.id; li.classList.add("arrastando"); ev.dataTransfer.effectAllowed = "move"; });
  li.addEventListener("dragend", () => { arrastado = null; $$(".linha-item").forEach((x) => x.classList.remove("arrastando", "alvo-acima", "alvo-abaixo")); });
  li.addEventListener("dragover", (ev) => {
    if (arrastado == null || arrastado === t.id) return;
    ev.preventDefault();
    const r = li.getBoundingClientRect();
    const acima = ev.clientY < r.top + r.height / 2;
    li.classList.toggle("alvo-acima", acima);
    li.classList.toggle("alvo-abaixo", !acima);
  });
  li.addEventListener("dragleave", () => li.classList.remove("alvo-acima", "alvo-abaixo"));
  li.addEventListener("drop", (ev) => {
    ev.preventDefault();
    if (arrastado == null || arrastado === t.id) return;
    const ordem = [...st.trabalhos.values()].filter((x) => x.estado === "espera" || x.estado === "erro").sort((a, b) => a.ordem - b.ordem).map((x) => x.id)
      .filter((id) => id !== arrastado);
    let pos = ordem.indexOf(t.id);
    if (li.classList.contains("alvo-abaixo")) pos += 1;
    acao(arrastado, "posicao", { posicao: pos });
  });
}

// ----- card do render atual -----
function desenharAtual(t) {
  const img = $("#atual-img");
  const src = t.tem_previa ? comToken(`/api/previa?id=${t.id}&v=${t._v || 0}`) : st.semCapa.has(t.projeto) ? "" : comToken(`/api/capa?p=${enc(t.projeto)}`);
  if (img.dataset.src !== src) {
    img.dataset.src = src;
    if (src) img.src = src; else img.removeAttribute("src");
    img.onerror = () => img.removeAttribute("src");
  }
  // posição do vídeo já renderizada (o vídeo é 90% do progresso; áudio e junção, o resto)
  $("#atual-dur").textContent = t.duracao_s && t.tem_previa ? duracao(Math.min(1, (t.fracao || 0) / 0.9) * t.duracao_s) : "";
  const pausado = t.estado === "pausado";
  const selo = $("#atual-selo");
  selo.className = pausado ? "selo-laranja" : "selo-verde";
  selo.innerHTML = "<i></i>";
  selo.append(pausado ? "Pausado" : etapaTxt(t));
  $("#atual-titulo").textContent = nomeTrabalho(t);
  $("#atual-titulo").title = `${t.projeto} · ${t.timeline}`;
  $("#atual-meta").textContent = [t.timeline !== "Principal" ? curtoProjeto(t.projeto) : "", resolucao(t.largura, t.altura),
    fpsTxt(t.fps), presetDe(t.preset).resumo, duracao(t.duracao_s)].filter(Boolean).join(" · ");
  const pct = Math.round((t.fracao || 0) * 1000) / 10;
  $("#atual-barra").style.width = pct + "%";
  $("#atual-barra-caixa").setAttribute("aria-valuenow", Math.round(pct));
  const decorrido = t.iniciado ? Date.now() / 1000 - t.iniciado : 0;
  const vel = decorrido > 5 && t.duracao_s ? (Math.min(t.fracao, 0.9) / 0.9) * t.duracao_s / decorrido : 0;
  $("#atual-vel").textContent = `${String(pct.toFixed(1)).replace(".", ",")}%` + (vel > 0.05 && !pausado ? ` · ${vezes(vel)} o tempo real` : "");
  $("#atual-falta").textContent = pausado ? "pausado: o PC fica livre" : falta(t.restante_s);

  const al = $("#atual-alertas");
  al.replaceChildren();
  if (t.resumo_avisos?.length) {
    const b = botaoAvisos(t);
    b.className = "selo-laranja";
    b.prepend(el("i"));
    al.append(b);
  }
  const bp = $("#atual-pausar");
  bp.replaceChildren(svg(pausado ? ICONE.continuar : ICONE.pausar));
  bp.setAttribute("aria-label", pausado ? "Continuar" : "Pausar");
  bp.title = pausado ? "Continuar" : "Pausar";
  bp.onclick = () => acao(t.id, pausado ? "retomar" : "pausar");
  $("#atual-cancelar").title = "Cancelar";
  $("#atual-cancelar").onclick = () => acao(t.id, "cancelar");
}

function etapaTxt(t) {
  return { "preparando reversos": "Preparando trechos em reverso", juntando: "Finalizando o arquivo",
    "lendo o projeto": "Lendo o projeto", planejando: "Planejando" }[t.etapa] || "Renderizando";
}

function atualizarTopo() {
  const todos = [...st.trabalhos.values()];
  const esperando = todos.filter((t) => t.estado === "espera");
  const atual = todos.find((t) => t.estado === "renderizando" || t.estado === "pausado");
  const n = esperando.length + (atual ? 1 : 0);
  let sub = n ? plural(n, "vídeo", "vídeos") : "Fila vazia";
  if (atual && atual.restante_s != null && atual.estado === "renderizando") {
    // quanto falta: o atual + os seguintes na velocidade do último render
    const ref = todos.filter((t) => t.estado === "pronto" && t.gasto_s && t.duracao_s).sort((a, b) => b.terminado - a.terminado)[0];
    const vel = ref ? ref.duracao_s / ref.gasto_s : 3;
    const resto = atual.restante_s + esperando.reduce((a, t) => a + (t.duracao_s || 0) / vel, 0);
    const fim = new Date(Date.now() + resto * 1000);
    sub += ` · termina por volta das ${fim.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`;
  } else if (esperando.length && !st.fila.ativo) {
    sub += " · fila parada";
  }
  $("#subtitulo").textContent = sub;
  document.title = atual ? `${Math.round((atual.fracao || 0) * 100)}% · CapCut Encoder` : "CapCut Encoder";

  const b = $("#btn-fila");
  if (st.fila.ativo) {
    b.textContent = "Pausar fila";
    b.title = "Termina o vídeo atual e não começa o próximo";
    b.disabled = false;
  } else {
    b.textContent = "Iniciar fila";
    b.title = "";
    b.disabled = !esperando.length;
  }
  $("#aviso-desligar").hidden = !st.fila.desligamento_agendado;
}

// ================================================================ ações
async function acao(id, nome, corpo = {}) {
  const t = st.trabalhos.get(id);
  if (nome === "cancelar" && t && t.fracao > 0.02) {
    $("#conf-texto").textContent = `O que já foi renderizado de "${nomeTrabalho(t)}" (${Math.round(t.fracao * 100)}%) será descartado. Para só dar uma pausa, use o botão de pausar.`;
    const d = $("#dlg-confirmar");
    d.returnValue = "";
    d.showModal();
    const resp = await new Promise((r) => d.addEventListener("close", () => r(d.returnValue), { once: true }));
    if (resp !== "sim") return;
  }
  try { await api(`/api/trabalho/${id}/${nome}`, corpo); } catch { /* o evento corrige */ }
  if (["posicao", "remover", "atualizar", "editar", "repetir"].includes(nome)) sincronizar();
}

function renomear(t) {
  const d = $("#dlg-nome");
  const campo = $("#campo-nome");
  campo.value = nomeArquivo(t.saida).replace(/\.mp4$/i, "");
  d.returnValue = "";
  d.showModal();
  campo.select();
  d.addEventListener("close", () => {
    if (d.returnValue !== "ok") return;
    const limpo = campo.value.replace(/[<>:"/\\|?*]/g, "_").trim();
    if (limpo) acao(t.id, "editar", { saida: pastaDe(t.saida) + "\\" + limpo + ".mp4" });
  }, { once: true });
}

function mudarVista(v) {
  st.vista = v;
  $$("[data-vista]").forEach((b) => b.classList.toggle("ativo", b.dataset.vista === v));
  desenharTudo();
}

// ================================================================ estado, config e eventos
async function sincronizar() {
  let d;
  try { d = await api("/api/estado"); } catch { return; }
  st.fila = d.fila;
  st.config = d.config;
  st.presets = d.presets;
  const vistos = new Set();
  for (const t of d.trabalhos) {
    const antigo = st.trabalhos.get(t.id);
    if (antigo?._v) t._v = antigo._v;
    st.trabalhos.set(t.id, t);
    vistos.add(t.id);
  }
  for (const id of [...st.trabalhos.keys()]) if (!vistos.has(id)) st.trabalhos.delete(id);
  preencherConfig();
  desenharTudo();
}

function preencherConfig() {
  const c = st.config;
  const sel = $("#sel-preset");
  sel.replaceChildren(...Object.entries(st.presets).map(([k, v]) => new Option(v.nome, k)),
    new Option("Gerenciar presets…", "__gerenciar"));
  sel.value = c.preset in st.presets ? c.preset : "h264";
  $("#cfg-windows").checked = !!c.iniciar_com_windows;
  $("#cfg-espera").value = String(c.vigiar_espera_s || 120);
  atualizarSeletores();
  $("#pasta-saida").textContent = pastaCurta(c.pasta_saida || "");
  $("#btn-pasta").title = `Salvar em: ${c.pasta_saida} (clique para trocar)`;
  $("#cfg-iniciar").checked = !!c.iniciar_ao_adicionar;
  $("#cfg-notificar").checked = !!c.notificar;
  $("#cfg-desligar").checked = !!c.desligar_ao_terminar;
}

async function salvarConfig(mudanca) {
  st.config = await api("/api/config", mudanca);
  preencherConfig();
}

function resumir(avisos) {
  const g = new Map();
  for (const a of avisos || []) {
    const m = a.match(/^(\d\d:\d\d:\d\d)\s+(.*?)( não aplicado)?$/);
    const item = m ? m[2] : a;
    if (!g.has(item)) g.set(item, []);
    if (m) g.get(item).push(m[1]);
  }
  return [...g].map(([item, onde]) => ({ item, vezes: Math.max(1, onde.length), onde: onde.slice(0, 20) }));
}

function conectarEventos() {
  const es = new EventSource(comToken("/api/eventos"));
  es.addEventListener("open", sincronizar);
  es.addEventListener("trabalho", (ev) => {
    const t = JSON.parse(ev.data);
    const antigo = st.trabalhos.get(t.id);
    t.resumo_avisos = resumir(t.avisos);
    t.tem_previa = antigo?.tem_previa || false;
    t._v = antigo?._v;
    t.desatualizado = antigo?.desatualizado || false;
    st.trabalhos.set(t.id, t);
    desenharTudo();
    if (!antigo || antigo.estado !== t.estado) setTimeout(sincronizar, 300);
  });
  es.addEventListener("progresso", (ev) => {
    const p = JSON.parse(ev.data);
    const t = st.trabalhos.get(p.id);
    if (!t) return;
    Object.assign(t, p);
    if (st.vista === "fila" && (t.estado === "renderizando" || t.estado === "pausado")) desenharAtual(t);
    atualizarTopo();
  });
  es.addEventListener("previa", (ev) => {
    const p = JSON.parse(ev.data);
    const t = st.trabalhos.get(p.id);
    if (!t) return;
    t.tem_previa = true;
    t._v = p.v;
    if (t.estado === "renderizando" || t.estado === "pausado") desenharAtual(t);
  });
  es.addEventListener("fila", (ev) => { st.fila = JSON.parse(ev.data); atualizarTopo(); });
  es.addEventListener("removido", (ev) => { st.trabalhos.delete(JSON.parse(ev.data).id); desenharTudo(); });
  es.addEventListener("ordem", sincronizar);
  es.addEventListener("presets", (ev) => { st.presets = JSON.parse(ev.data); preencherConfig(); desenharTudo(); desenharListaPresets(); });
  es.addEventListener("config", (ev) => { st.config = JSON.parse(ev.data); preencherConfig(); desenharProjetos(); desenharAdicionar(); });
}

async function atualizarPlaca() {
  if (document.visibilityState !== "visible") return;
  let d;
  try { d = await api("/api/sistema"); } catch { return; }
  if (!d.nome) { $("#placa").hidden = true; return; }
  const uso = Math.max(d.gpu, d.codificador);
  $("#placa").hidden = false;
  $("#placa-pct").textContent = uso + "%";
  $("#placa-barra").style.width = uso + "%";
  $("#placa-txt").textContent = d.codificador > 0 ? `${d.nome} · codificador ${d.codificador}%` : `${d.nome} · livre`;
}

// ================================================================ presets
let editandoPreset = null;      // id do preset em edição (null = novo)

function abrirPresets() {
  fecharEditorPreset();
  desenharListaPresets();
  $("#dlg-presets").showModal();
}

function desenharListaPresets() {
  const raiz = $("#lista-presets");
  if (!raiz) return;
  raiz.replaceChildren(...Object.entries(st.presets).map(([id, p]) => {
    const li = el("div", "linha-item preset-linha");
    const tx = el("div", "texto-item");
    tx.append(el("div", "nome-item", p.nome),
      el("div", "meta-item", `${p.resumo} · qualidade ${({ maxima: "máxima", alta: "alta", media: "média", leve: "leve" })[p.qualidade]} · áudio ${p.audio_kbps} kbps${p.embutido ? " · vem no app" : ""}`));
    li.append(tx);
    const acoes = el("div", "acoes-preset");
    const botao = (texto, fn, cls = "link") => { const b = el("button", cls, texto); b.type = "button"; b.addEventListener("click", fn); acoes.append(b); };
    if (!p.embutido) botao("Editar", () => editarPreset(id));
    botao("Duplicar", () => editarPreset(id, true));
    if (!p.embutido) botao("Apagar", () => apagarPreset(id, p.nome), "link perigo");
    li.append(acoes);
    return li;
  }));
}

function editarPreset(id, duplicar = false) {
  const base = id ? st.presets[id] : { nome: "", codec: "h264", qualidade: "alta", resolucao: "original", fps: "original", audio_kbps: 320 };
  editandoPreset = duplicar ? null : id;
  $("#editor-titulo").textContent = duplicar ? "Novo preset (cópia)" : id ? "Editar preset" : "Novo preset";
  $("#pr-nome").value = duplicar ? `${base.nome} (cópia)`.slice(0, 60) : base.nome;
  $("#pr-codec").value = base.codec;
  $("#pr-qualidade").value = base.qualidade;
  $("#pr-resolucao").value = base.resolucao;
  $("#pr-fps").value = base.fps;
  $("#pr-audio").value = String(base.audio_kbps);
  atualizarSeletores();
  $("#pr-erro").textContent = "";
  $("#lista-presets").hidden = true;
  $("#presets-acoes").hidden = true;
  $("#editor-preset").hidden = false;
  $("#pr-nome").focus();
  $("#pr-nome").select();
}

function fecharEditorPreset() {
  editandoPreset = null;
  $("#editor-preset").hidden = true;
  $("#lista-presets").hidden = false;
  $("#presets-acoes").hidden = false;
}

async function salvarPreset() {
  const dados = {
    nome: $("#pr-nome").value, codec: $("#pr-codec").value, qualidade: $("#pr-qualidade").value,
    resolucao: $("#pr-resolucao").value, fps: $("#pr-fps").value, audio_kbps: Number($("#pr-audio").value),
  };
  if (editandoPreset) dados.id = editandoPreset;
  try {
    const r = await api("/api/presets/salvar", dados);
    st.presets = r.presets;
    preencherConfig();
    desenharListaPresets();
    fecharEditorPreset();
  } catch (e) {
    $("#pr-erro").textContent = e.message;
  }
}

async function apagarPreset(id, nome) {
  const naFila = [...st.trabalhos.values()].filter((t) => t.preset === id && (t.estado === "espera" || t.estado === "erro")).length;
  $("#conf-titulo").textContent = `Apagar "${nome}"?`;
  $("#conf-texto").textContent = naFila
    ? `${plural(naFila, "vídeo na fila usa", "vídeos na fila usam")} este preset e ${naFila === 1 ? "vai" : "vão"} passar para H.264 alta qualidade.`
    : "Os vídeos que já ficaram prontos não mudam.";
  $("#conf-sim").textContent = "Apagar preset";
  const d = $("#dlg-confirmar");
  d.returnValue = "";
  d.showModal();
  const resp = await new Promise((r) => d.addEventListener("close", () => r(d.returnValue), { once: true }));
  $("#conf-titulo").textContent = "Cancelar render?";
  $("#conf-sim").textContent = "Cancelar render";
  if (resp !== "sim") return;
  const r = await api(`/api/presets/${id}/apagar`, {});
  st.presets = r.presets;
  await sincronizar();
  desenharListaPresets();
}

// ================================================================ seletores no estilo do app
// O <select> continua existindo (guarda o valor e dispara "change"); o que aparece é um botão
// com um menu próprio. O menu é um popover: fica por cima até dos diálogos abertos.
const CHEVRON = '<path d="m6 9 6 6 6-6"/>';
let seletorAberto = null;

function melhorarSeletor(sel) {
  const b = el("button", "seletor-botao");
  b.type = "button";
  b.setAttribute("aria-haspopup", "listbox");
  b.append(el("span"), svg(CHEVRON));
  sel.classList.add("visual-oculto");
  sel.tabIndex = -1;
  sel.after(b);
  sel._botao = b;
  b.addEventListener("click", (ev) => { ev.preventDefault(); abrirOpcoes(sel); });
  new MutationObserver(() => rotuloSeletor(sel)).observe(sel, { childList: true });
  rotuloSeletor(sel);
}

function rotuloSeletor(sel) {
  if (!sel._botao) return;
  const o = sel.options[sel.selectedIndex];
  sel._botao.firstChild.textContent = o ? o.text : "";
  sel._botao.title = o ? o.text : "";
  const rotulo = sel.closest("label")?.firstChild?.textContent?.trim();
  sel._botao.setAttribute("aria-label", `${rotulo || "Escolher"}: ${o ? o.text : ""}`);
}

function atualizarSeletores() { $$("select").forEach(rotuloSeletor); }

function abrirOpcoes(sel) {
  const caixa = $("#opcoes");
  caixa.replaceChildren();
  [...sel.options].forEach((o, i) => {
    const acao = o.value.startsWith("__");
    if (acao && i > 0) caixa.append(el("hr"));
    const b = el("button", acao ? "acao" : "");
    b.type = "button";
    b.setAttribute("role", "option");
    b.setAttribute("aria-selected", String(i === sel.selectedIndex));
    b.append(svg(ICONE.check), el("span", "", o.text));
    b.title = o.text;
    b.addEventListener("click", () => {
      caixa.hidePopover();
      if (sel.value !== o.value) {
        sel.value = o.value;
        rotuloSeletor(sel);
        sel.dispatchEvent(new Event("change"));
      }
      sel._botao.focus();
    });
    caixa.append(b);
  });
  seletorAberto = sel;
  caixa.showPopover();
  const r = sel._botao.getBoundingClientRect();
  const largura = Math.max(r.width, Math.min(caixa.scrollWidth, 380));
  caixa.style.minWidth = r.width + "px";
  caixa.style.left = Math.max(8, Math.min(r.right - largura, innerWidth - largura - 8)) + "px";
  const h = caixa.offsetHeight;
  caixa.style.top = (r.bottom + h + 8 > innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4) + "px";
  (caixa.querySelector('[aria-selected="true"]') || caixa.querySelector("button"))?.focus();
}

$("#opcoes").addEventListener("keydown", (e) => {
  const itens = $$("#opcoes button");
  const i = itens.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const j = e.key === "ArrowDown" ? Math.min(itens.length - 1, i + 1) : Math.max(0, i - 1);
    itens[j]?.focus();
  } else if (e.key === "Home" || e.key === "End") {
    e.preventDefault();
    itens[e.key === "Home" ? 0 : itens.length - 1]?.focus();
  } else if (e.key === "Tab") {
    e.preventDefault();
    $("#opcoes").hidePopover();
    seletorAberto?._botao.focus();
  }
});

// ================================================================ seletor de pasta ("Salvar em")
let pastaAtual = { caminho: "", pai: null, gravavel: true };
const ICONE_PASTA = '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>';
const ICONE_DISCO = '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 14h.01"/>';

async function abrirPastas() {
  $("#pasta-erro").textContent = "";
  $("#dlg-pasta").showModal();
  await irPara(st.config.pasta_saida || "");
}

async function irPara(caminho) {
  let d;
  try {
    d = await api("/api/pastas?caminho=" + enc(caminho));
  } catch (e) {
    $("#pasta-erro").textContent = e.message;
    return;
  }
  pastaAtual = d;
  const faltou = caminho && d.caminho.toLowerCase() !== caminho.replace(/[\\/]+$/, "").toLowerCase();
  $("#pasta-erro").textContent = !faltou ? ""
    : caminho === st.config.pasta_saida
      ? `A pasta "${caminho.split(/[\\/]/).pop()}" ainda não existe: ela é criada quando o primeiro vídeo ficar pronto.`
      : "Essa pasta não existe; mostrando a mais próxima.";
  $("#pasta-erro").classList.toggle("info", faltou && caminho === st.config.pasta_saida);
  $("#pasta-campo").value = d.caminho;
  $("#pasta-subir").disabled = !d.pai;
  $("#pasta-atalhos").replaceChildren(...d.atalhos.map((a) => {
    const b = el("button", "item-nav" + (d.caminho.toLowerCase() === a.caminho.replace(/\\$/, "").toLowerCase() ? " ativo" : ""));
    b.type = "button";
    b.title = a.caminho;
    const r = el("span", "com-icone");
    r.append(svg(a.tipo === "disco" ? ICONE_DISCO : ICONE_PASTA), a.nome);
    b.append(r);
    b.addEventListener("click", () => irPara(a.caminho));
    return b;
  }));
  const lista = $("#pasta-lista");
  lista.replaceChildren(...d.pastas.map((nome) => {
    const li = el("div", "linha-item");
    li.setAttribute("role", "option");
    li.tabIndex = 0;
    li.append(svg(ICONE_PASTA), el("span", "corta", nome));
    const entrar = () => irPara(d.caminho.replace(/[\\/]+$/, "") + "\\" + nome);
    li.addEventListener("click", entrar);
    li.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); entrar(); } });
    return li;
  }));
  if (!d.pastas.length) lista.append(el("div", "vazio", "Nenhuma pasta aqui dentro. Você pode salvar nesta mesma."));
  if (d.cortado) lista.append(el("div", "vazio", "Muitas pastas: mostrando as 500 primeiras. Cole o caminho acima."));
  $("#pasta-usar").textContent = `Salvar em "${d.caminho.split(/[\\/]/).filter(Boolean).pop() || d.caminho}"`;
}

function novaPasta() {
  const lista = $("#pasta-lista");
  if (lista.querySelector("input")) return;
  const li = el("div", "linha-item");
  const campo = el("input", "campo");
  campo.placeholder = "Nome da nova pasta";
  campo.maxLength = 120;
  li.append(svg(ICONE_PASTA), campo);
  lista.prepend(li);
  lista.scrollTop = 0;
  campo.focus();
  campo.addEventListener("keydown", async (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); li.remove(); return; }
    if (e.key !== "Enter") return;
    e.preventDefault();
    try {
      const r = await api("/api/pastas/criar", { pai: pastaAtual.caminho, nome: campo.value });
      await irPara(r.caminho);
    } catch (err) {
      $("#pasta-erro").classList.remove("info");
      $("#pasta-erro").textContent = err.message;
    }
  });
}

// ================================================================ início
$$("[data-vista]").forEach((b) => b.addEventListener("click", () => mudarVista(b.dataset.vista)));
$("#btn-recarregar").addEventListener("click", () => { st.detalhes.clear(); st.relatorios.clear(); carregarProjetos(true); });
$("#sel-projeto").addEventListener("change", (e) => { st.projetoSel = e.target.value; desenharProjetos(); desenharAdicionar(); });
$("#btn-adicionar").addEventListener("click", adicionar);
$("#btn-pasta").addEventListener("click", () => abrirPastas());
$("#pasta-subir").addEventListener("click", () => { if (pastaAtual.pai) irPara(pastaAtual.pai); });
$("#pasta-campo").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); irPara(e.target.value); } });
$("#pasta-nova").addEventListener("click", novaPasta);
$("#pasta-usar").addEventListener("click", async () => {
  if (!pastaAtual.gravavel) { $("#pasta-erro").textContent = "Não dá para salvar nesta pasta. Escolha outra."; return; }
  await salvarConfig({ pasta_saida: pastaAtual.caminho });
  $("#dlg-pasta").close();
});
$("#btn-fila").addEventListener("click", () => api(st.fila.ativo ? "/api/fila/parar" : "/api/fila/iniciar", {}));
$("#btn-limpar").addEventListener("click", () => api("/api/fila/limpar", {}).then(sincronizar));
$("#btn-nao-desligar").addEventListener("click", () => api("/api/desligamento/cancelar", {}));
$("#btn-config").addEventListener("click", () => $("#dlg-config").showModal());
$("#nome-cancelar").addEventListener("click", () => $("#dlg-nome").close("cancelar"));
$("#sel-preset").addEventListener("change", (e) => {
  if (e.target.value === "__gerenciar") {
    e.target.value = st.config.preset;
    abrirPresets();
    return;
  }
  salvarConfig({ preset: e.target.value });
});
$("#cfg-vigiar").addEventListener("change", (e) => alternarVigia(e.target.checked));
$("#cfg-windows").addEventListener("change", (e) => salvarConfig({ iniciar_com_windows: e.target.checked }));
$("#cfg-espera").addEventListener("change", (e) => salvarConfig({ vigiar_espera_s: Number(e.target.value) }).then(desenharAdicionar));
$("#btn-presets").addEventListener("click", () => { $("#dlg-config").close(); abrirPresets(); });
$("#pr-novo").addEventListener("click", () => editarPreset(null));
$("#pr-cancelar").addEventListener("click", () => fecharEditorPreset());
$("#pr-salvar").addEventListener("click", salvarPreset);
$("#cfg-iniciar").addEventListener("change", (e) => salvarConfig({ iniciar_ao_adicionar: e.target.checked }));
$("#cfg-notificar").addEventListener("change", (e) => salvarConfig({ notificar: e.target.checked }));
$("#cfg-desligar").addEventListener("change", (e) => salvarConfig({ desligar_ao_terminar: e.target.checked }));
$("#btn-busca").addEventListener("click", () => {
  const c = $("#busca-caixa");
  const abrir = !c.classList.contains("aberta");
  c.classList.toggle("aberta", abrir);
  if (abrir) $("#busca").focus();
  else { $("#busca").value = ""; st.busca = ""; desenharProjetos(); desenharTudo(); }
});
$("#busca").addEventListener("input", (e) => { st.busca = e.target.value.trim(); desenharProjetos(); desenharTudo(); });
window.addEventListener("focus", () => { carregarProjetos(); sincronizar(); });

$$("select").forEach(melhorarSeletor);
sincronizar().then(() => carregarProjetos());
conectarEventos();
atualizarPlaca();
setInterval(atualizarPlaca, 3000);
setInterval(() => { if (document.visibilityState === "visible") desenharTudo(); }, 30000);
