"use strict";
/* Painel da prova: a página fala com o servidor local (scripts/painel.py) por JSON. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const PAGINAS = {
  inicio: ["Início", "Visão geral e atalhos"],
  arquivo: ["Arquivo do professor", "O arquivo que o TX transmite (e que o RX usa para conferir o que chegou)"],
  "prova-a": ["Prova A · velocidade", "Na sala: TX na mesa do professor, RX no fundo"],
  "prova-b": ["Prova B · alcance", "Área externa: metade do caminho (P1) e final (P2)"],
  alcance: ["Relatório de alcance", "Goodput e PER por distância, e a maior distância validada"],
  resultados: ["Resultados", "Cada ensaio com veredito, métricas, gráficos e a mensagem recebida"],
  espectro: ["Espectro ao vivo", "O que o RTL está ouvindo agora"],
  galeria: ["Galeria", "Todas as figuras geradas pelo projeto"],
  calibracao: ["Calibração", "Erro de frequência do par Pluto + RTL"],
  configuracao: ["Configuração", "Pluto e diagnóstico"],
  registro: ["Registro", "A saída completa dos scripts"],
};
const est = {
  papel: "tx", perfilA: "prova-a", desde: 0, tarefa: null, prefs: {},
  ensaios: [], filtro: "", aberto: null, aoVivo: false, pagina: "inicio", arquivo: null,
  recomendacao: { perfil: null, relatorio: null },
  tarefaId: null, log: [],
};
const MAX_LOG = 400, LINHAS_NA_PAGINA = 16;

/* ---------- utilidades ---------- */
async function api(rota, corpo) {
  const opcoes = corpo === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo),
  };
  const r = await fetch(rota, opcoes);
  const dados = await r.json();
  if (!r.ok) throw new Error(dados.erro || r.statusText);
  return dados;
}
function avisar(texto, bom = false) {
  const el = $("#aviso");
  el.textContent = texto;
  el.className = "aviso" + (bom ? " bom" : "");
  clearTimeout(avisar.t);
  avisar.t = setTimeout(() => el.classList.add("escondido"), 5000);
}
async function acao(rota, corpo, sucesso) {
  try {
    const r = await api(rota, corpo);
    if (sucesso) avisar(sucesso, true);
    return r;
  } catch (e) {
    avisar(e.message);
    return null;
  }
}
const num = (v) => (v === "" || v === null || v === undefined ? null : Number(String(v).replace(",", ".")));
const url = (caminho) => "/arquivo?c=" + encodeURIComponent(caminho);
const BR = (v, casas = 1) => Number(v).toLocaleString("pt-BR", { maximumFractionDigits: casas });
function tamanho(n) {
  if (n < 1024) return `${n} bytes`;
  if (n < 1024 * 1024) return `${BR(n / 1024)} KB`;
  return `${BR(n / 1024 / 1024, 2)} MB`;
}
function duracao(s) {
  if (s < 120) return `${BR(s, s < 10 ? 2 : 1)} s`;
  const min = Math.floor(s / 60), seg = Math.round(s % 60);
  return min < 120 ? `${min} min${seg ? " " + seg + " s" : ""}` : `${BR(s / 3600)} h`;
}
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------- navegação e papel ---------- */
function ir(pagina) {
  est.pagina = pagina;
  $$(".pagina").forEach((p) => p.classList.toggle("ativa", p.dataset.pagina === pagina));
  $$("#menu a").forEach((a) => a.classList.toggle("ativo", a.dataset.ir === pagina));
  const [t, s] = PAGINAS[pagina];
  $("#titulo").textContent = t;
  $("#subtitulo").textContent = s;
  if (pagina === "resultados") carregarEnsaios();
  if (pagina === "galeria") carregarGaleria();
  if (pagina === "alcance") carregarPosicoes();
  if (pagina === "calibracao") carregarCalibracao();
  if (pagina === "configuracao") carregarEspaco();
  if (pagina === "prova-b") carregarProvaB(false);
  if (pagina === "arquivo" || pagina === "prova-a" || pagina === "prova-b") carregarArquivos();
}
function aplicarPapel(papel, salvar = true) {
  est.papel = papel;
  document.body.classList.toggle("papel-tx", papel === "tx");
  document.body.classList.toggle("papel-rx", papel === "rx");
  $$("button[data-papel]").forEach((b) => b.classList.toggle("ativo", b.dataset.papel === papel));
  if (salvar) acao("/api/preferencias", { papel });
}
function escolherPerfilA(perfil) {
  est.perfilA = perfil;
  $$("#perfis-a button").forEach((b) => b.classList.toggle("ativo", b.dataset.perfil === perfil));
  desenharEscolhaContraSinal();
}
function escolherPosicao(p) {
  $("#posicao-b").value = p;
  $$("#posicoes-b button").forEach((b) => b.classList.toggle("ativo", b.dataset.posicao === p));
}

/* ---------- ações das provas ---------- */
function pedidoTx(prova, teste) {
  return {
    arquivo: est.arquivo ? est.arquivo.caminho : "", prova, perfil: prova === "a" ? est.perfilA : "prova-b",
    ganho_db: 0, uri: $("#uri").value.trim(), teste, // potência total, sempre
    deslocamento_hz: prova === "b" ? num($("#deslocamento-b").value) : null,
  };
}
function pedidoRx(prova, teste) {
  const b = prova === "b";
  return {
    prova, perfil: b ? "prova-b" : est.perfilA, teste,
    ganho_db: num($(b ? "#ganho-rx-b" : "#ganho-rx-a").value),
    posicao: b ? $("#posicao-b").value.trim() : null,
    distancia_m: num($(b ? "#distancia-b" : "#distancia-a").value),
    deslocamento_hz: b ? num($("#deslocamento-b").value) : null,
  };
}
async function executar(nome, prova) {
  const rotas = {
    "tx-teste": ["/api/tx", () => pedidoTx(prova, true)],
    tx: ["/api/tx", () => pedidoTx(prova, false)],
    "rx-teste": ["/api/rx", () => pedidoRx(prova, true)],
    rx: ["/api/rx", () => pedidoRx(prova, false)],
    canal: ["/api/canal", () => ({})],
  };
  const [rota, corpo] = rotas[nome];
  if (nome.startsWith("rx") || nome === "canal") definirAoVivo(false, true);
  await acao(rota, corpo());
  atualizarEstado();
}

async function simular(prova) {
  const b = prova === "b";
  await acao("/api/simular", {
    arquivo: est.arquivo ? est.arquivo.caminho : "", prova, perfil: b ? "prova-b" : est.perfilA,
    ebn0_db: num($(`#sim-ebn0-${prova}`).value), duracao_s: num($(`#sim-duracao-${prova}`).value),
    posicao: b ? $("#posicao-b").value.trim() : "sala", distancia_m: b ? num($("#distancia-b").value) : null,
  });
  atualizarEstado();
}

/* ---------- estado e faixa ---------- */
const ROTULOS = {
  tx: {
    iniciando: ["info", "Preparando", "Abrindo o arquivo do professor"],
    gerando: ["info", "Gerando o sinal", "Cerca de 1 minuto. O RX ainda não grava."],
    pronto: ["pronto", "PRONTO · AVISE O RX PARA GRAVAR", "No ar em 10 segundos"],
    no_ar: ["no-ar", "NO AR", "Transmitindo o arquivo do professor"],
    concluido: ["sucesso", "Transmissão concluída", "O log do TX ficou na pasta de hoje"],
  },
  rx: {
    iniciando: ["no-ar", "Gravando", "O RTL está gravando o ar"],
    gravando: ["no-ar", "Gravando", "O RTL está gravando o ar"],
    decodificando: ["info", "Decodificando", "Achando os quadros e conferindo o CRC (1 a 3 min)"],
    resultado: ["info", "Montando o relatório", "Quase lá"],
    concluido: ["sucesso", "Resultado pronto", "Veja em Resultados"],
  },
  canal: { _: ["info", "Ouvindo o canal", "10 s sem o TX, medindo os surtos de cada deslocamento"], concluido: ["sucesso", "Canal medido", "Veja os mais limpos na prova B"] },
  tom: { _: ["no-ar", "Tom de calibração no ar", "O RX pode calibrar agora"], concluido: ["sucesso", "Tom encerrado", ""] },
  calibracao: { _: ["info", "Calibrando o RTL", "Duas capturas do tom"], concluido: ["sucesso", "Calibração concluída", "Veja a correção medida"] },
  alcance: { _: ["info", "Gerando o relatório de alcance", ""], concluido: ["sucesso", "Relatório de alcance pronto", ""] },
  simulado: { _: ["info", "Ensaio simulado (sem rádio)", "Gerando o sinal, passando pelo canal e decodificando"], concluido: ["sucesso", "Simulação concluída", "Veja em Resultados"] },
  ambiente: { _: ["info", "Diagnóstico do ambiente", ""], concluido: ["sucesso", "Diagnóstico concluído", "Veja em Registro"] },
};
function desenharFaixa(t) {
  const faixa = $("#faixa");
  let [classe, titulo, detalhe] = ["ocioso", "Pronto para começar", "Escolha uma prova no menu."];
  if (t) {
    const mapa = ROTULOS[t.tipo] || {};
    const problema = problemasParaMostrar(t).filter((p) => p.estado === "erro").pop();
    if (t.etapa === "erro") [classe, titulo, detalhe] = ["erro", problema ? problema.titulo : "Terminou com erro", problema ? problema.acao : "Veja a saída em Registro"];
    else if (t.etapa === "parado") [classe, titulo, detalhe] = ["ocioso", "Parado", "A tarefa foi interrompida"];
    else [classe, titulo, detalhe] = mapa[t.etapa] || mapa._ || ["info", t.script, t.etapa];
  }
  faixa.className = "faixa " + classe;
  $("#faixa-titulo").textContent = titulo;
  $("#faixa-detalhe").textContent = detalhe;
  const falta = t && t.rodando && t.falta_s !== null ? Math.ceil(t.falta_s) : null;
  $("#faixa-contagem").textContent = falta === null ? "" : `${falta}s`;
  const total = t && t.etapa === "pronto" ? 10 + t.duracao_s : t ? t.duracao_s : 0;
  const fracao = falta === null || !total ? (t && !t.rodando && t.etapa === "concluido" ? 1 : 0) : 1 - falta / total;
  $("#faixa-barra").style.width = `${Math.max(0, Math.min(1, fracao)) * 100}%`;
  $("#botao-parar").disabled = !(t && t.rodando) && !est.aoVivo;
}
// uma consulta por vez: o relógio de 0,7 s e os botões chamavam juntos e o log saía dobrado
async function atualizarEstado() {
  if (est.consultando) return;
  est.consultando = true;
  try { await consultarEstado(); } finally { est.consultando = false; }
}
async function consultarEstado() {
  let e;
  try {
    e = await api(`/api/estado?desde=${est.desde}`);
  } catch {
    $("#faixa-titulo").textContent = "Sem conexão com o painel";
    return;
  }
  est.prefs = e.preferencias;
  $("#chip-versao").textContent = e.versao;
  $("#chip-ppm").textContent = `RTL: ${e.correcao_ppm >= 0 ? "+" : ""}${e.correcao_ppm} ppm`;
  $("#chip-pluto").textContent = `Pluto: ${e.preferencias.uri || "automático"}`;
  $("#chip-pluto").classList.toggle("ok", !!e.preferencias.uri);
  $("#pasta-hoje").textContent = e.pasta_hoje;
  if (!$("#pasta-alcance").value) $("#pasta-alcance").value = e.pasta_hoje;
  est.aoVivo = e.ao_vivo;
  const t = e.tarefa;
  if (t && t.id !== est.tarefaId) {
    // tarefa nova: pede de novo desde a primeira linha
    const primeira = est.tarefaId === null && est.desde === 0;
    est.tarefaId = t.id;
    est.log = [];
    if (!primeira) { est.desde = 0; desenharLog(t); return consultarEstado(); }
  }
  if (t) {
    if (t.linhas.length) {
      t.linhas.forEach((l, i) => est.log.push([l, t.tons[i] || ""]));
      est.log.splice(0, Math.max(0, est.log.length - MAX_LOG));
      const c = $("#console");
      c.textContent += t.linhas.join("\n") + "\n";
      c.scrollTop = c.scrollHeight;
      if (t.tipo === "canal") $("#saida-canal").textContent += t.linhas.join("\n") + "\n";
    }
    est.desde = t.total_linhas;
    if (est.tarefa && est.tarefa.rodando && !t.rodando) aoTerminar(t);
  }
  est.tarefa = t;
  desenharFaixa(t);
  avisarEtapa(t);
  desenharLog(t);
  desenharNoAr(t);
  desenharRecebendo(t);
}
function problemasParaMostrar(t) {
  // com uma explicação específica (Pluto, RTL, arquivo), os erros genéricos só atrapalham
  const todos = (t && t.problemas || []).filter((p) => p.estado !== "info");
  const especificos = todos.filter((p) => !p.generico);
  return especificos.some((p) => p.estado === "erro") ? especificos : todos;
}
function desenharLog(t) {
  const linhas = est.log.slice(-LINHAS_NA_PAGINA).map(([l, tom]) => `<span class="tom-${tom || "normal"}">${esc(l)}</span>`).join("\n");
  const problemas = problemasParaMostrar(t).slice(-4).reverse();
  $$(".log-vivo").forEach((el) => {
    const pre = $(".linhas-log", el);
    if (est.log.length) { pre.innerHTML = linhas; pre.scrollTop = pre.scrollHeight; }
    $(".problemas", el).innerHTML = problemas.map((p) => `
      <div class="problema ${p.estado}"><b>${esc(p.titulo)}</b><span>${esc(p.acao)}</span></div>`).join("");
  });
}
function aoTerminar(t) {
  if ((t.tipo === "rx" || t.tipo === "simulado") && t.relatorio) {
    const teste = /\/teste_a_/.test(t.relatorio);
    abrirResultado(t.relatorio, teste);
    ir(teste ? "prova-a" : "resultados");
    carregarEnsaios();
    carregarProvaB();
  }
  if (t.tipo === "calibracao") carregarCalibracao(t.correcao_ppm);
  if (t.tipo === "alcance") carregarPosicoes(true);
  if (t.tipo === "canal") $("#saida-canal").classList.remove("escondido");
}

/* ---------- gráficos em SVG ---------- */
function eixos(largura, altura, m, xs, ys, rx, ry) {
  let s = `<defs><linearGradient id="gradiente-verde" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#22c55e" stop-opacity=".35"/><stop offset="1" stop-color="#22c55e" stop-opacity="0"/></linearGradient></defs>`;
  for (let i = 0; i <= 4; i++) {
    const y = m.t + (i / 4) * (altura - m.t - m.b);
    const v = ry[1] - (i / 4) * (ry[1] - ry[0]);
    s += `<line class="grade" x1="${m.l}" x2="${largura - m.r}" y1="${y}" y2="${y}"/><text x="${m.l - 6}" y="${y + 4}" text-anchor="end">${v.toFixed(0)}</text>`;
  }
  for (let i = 0; i <= 5; i++) {
    const x = m.l + (i / 5) * (largura - m.l - m.r);
    const v = rx[0] + (i / 5) * (rx[1] - rx[0]);
    s += `<text x="${x}" y="${altura - m.b + 16}" text-anchor="middle">${v.toFixed(0)}</text>`;
  }
  return s + `<line class="eixo" x1="${m.l}" x2="${largura - m.r}" y1="${altura - m.b}" y2="${altura - m.b}"/>`;
}
function grafico(el, xs, ys, opcoes = {}) {
  const largura = el.clientWidth || 600, altura = el.clientHeight || 260;
  const m = { l: 46, r: 14, t: 14, b: 30 };
  if (!xs || !xs.length) { el.innerHTML = `<p class="mudo">sem dados</p>`; return; }
  const rx = [Math.min(...xs), Math.max(...xs)];
  const ry = opcoes.barras ? [0, Math.max(...ys) * 1.1 || 1] : [Math.min(...ys) - 3, Math.max(...ys) + 3];
  const px = (x) => m.l + ((x - rx[0]) / (rx[1] - rx[0] || 1)) * (largura - m.l - m.r);
  const py = (y) => m.t + (1 - (y - ry[0]) / (ry[1] - ry[0] || 1)) * (altura - m.t - m.b);
  let s = eixos(largura, altura, m, xs, ys, rx, ry);
  if (opcoes.faixa) s += `<rect class="faixa-sinal" x="${px(opcoes.faixa[0])}" y="${m.t}" width="${px(opcoes.faixa[1]) - px(opcoes.faixa[0])}" height="${altura - m.t - m.b}"/>`;
  if (opcoes.barras) {
    const w = Math.max(1, (largura - m.l - m.r) / xs.length - 1);
    xs.forEach((x, i) => { s += `<rect class="barra" x="${px(x) - w / 2}" y="${py(ys[i])}" width="${w}" height="${py(0) - py(ys[i])}" rx="1"/>`; });
  } else {
    const pts = xs.map((x, i) => `${px(x).toFixed(1)},${py(ys[i]).toFixed(1)}`).join(" ");
    s += `<polygon class="area" points="${px(xs[0])},${py(ry[0])} ${pts} ${px(xs[xs.length - 1])},${py(ry[0])}"/><polyline class="curva" points="${pts}"/>`;
  }
  (opcoes.marcas || []).forEach((v) => { s += `<line class="marca" x1="${px(v)}" x2="${px(v)}" y1="${m.t}" y2="${altura - m.b}"/>`; });
  if (opcoes.rotuloX) s += `<text x="${largura - m.r}" y="${altura - 2}" text-anchor="end">${opcoes.rotuloX}</text>`;
  el.innerHTML = `<svg viewBox="0 0 ${largura} ${altura}" preserveAspectRatio="none">${s}</svg>`;
}

/* ---------- resultados ---------- */
async function carregarEnsaios() {
  const r = await acao("/api/ensaios");
  if (!r) return;
  est.ensaios = r.ensaios;
  desenharEnsaios();
  if (!est.aberto && r.ensaios.length) abrirResultado(r.ensaios[0].relatorio);
  desenharInicio();
  desenharResumoA();
  carregarRecomendacaoA();
}
function desenharEnsaios() {
  const lista = est.ensaios.filter((e) => !est.filtro || e.prova === est.filtro);
  $("#ensaios").innerHTML = lista.map((e) => `
    <div class="ensaio ${e.relatorio === est.aberto ? "ativo" : ""}" data-relatorio="${esc(e.relatorio)}">
      <span class="selo ${e.passou ? "sim" : "nao"}"></span>
      <b>${esc(e.nome)}</b>
      <span class="valor">${e.goodput_kbps} kbit/s</span>
      <small>Prova ${e.prova.toUpperCase()} · ${esc(e.perfil)}${e.posicao ? " · " + esc(e.posicao) : ""} · ${new Date(e.quando * 1000).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}</small>
    </div>`).join("") || `<p class="mudo">Nenhum ensaio gravado.</p>`;
}
async function abrirResultado(relatorio, aplicarRecomendacao = false) {
  est.aberto = relatorio;
  desenharEnsaios();
  $("#painel-resultado").innerHTML = `<div class="cartao vazio">Carregando o ensaio…</div>`;
  const r = await acao("/api/resultado?relatorio=" + encodeURIComponent(relatorio));
  if (!r) return;
  desenharResultado(r);
  const maisNovoA = est.ensaios.find((e) => e.prova === "a");
  const valeComoRecomendacao = aplicarRecomendacao || !maisNovoA || maisNovoA.relatorio === relatorio;
  if (r.prova === "a" && valeComoRecomendacao && /--perfil (\S+)/.test(r.recomendacao)) {
    mostrarRecomendacao(r.recomendacao, aplicarRecomendacao, relatorio, r.perfil);
  }
}
// ao abrir o painel, a recomendação vem do ensaio mais recente da prova A (sem abrir o resultado)
async function carregarRecomendacaoA() {
  const maisNovoA = est.ensaios.find((e) => e.prova === "a");
  if (!maisNovoA || est.recomendacao.relatorio === maisNovoA.relatorio) return;
  const r = await api("/api/resultado?relatorio=" + encodeURIComponent(maisNovoA.relatorio)).catch(() => null);
  if (r && /--perfil (\S+)/.test(r.recomendacao)) mostrarRecomendacao(r.recomendacao, false, maisNovoA.relatorio, r.perfil);
}
function desenharResultado(r) {
  const c = r.cartoes;
  const principais = ["Goodput", "PER", "Pacotes recebidos"];
  const classe = (k) => (k === "PER" && !r.passou ? "kpi ruim" : principais.includes(k) ? "kpi principal" : "kpi");
  const d = r.distancia || {};
  const de = d.estimada;
  const kpis = Object.entries(c).filter(([k]) => k !== "Distância").map(([k, v]) => `<div class="${classe(k)}"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("") +
    `<div class="kpi"><span>Distância medida (m)</span><div class="linha-distancia"><input id="distancia-medida" type="number" step="any" min="0" value="${d.medida ?? ""}" placeholder="trena, passos, mapa"><button class="botao fantasma mini" id="salvar-distancia">Gravar</button></div></div>` +
    (de ? `<div class="kpi principal" title="régua: ${esc(de.referencia)}"><span>Distância pelo sinal</span><b>≈ ${BR(de.metros, 0)} m</b><small>${BR(de.minimo, 0)} a ${BR(de.maximo, 0)} m${d.medida !== null && d.medida !== undefined ? ` · medida: ${BR(d.medida)} m` : ""}</small></div>`
      : `<div class="kpi"><span>Distância pelo sinal</span><b>-</b><small>${esc(d.motivo || "")}</small></div>`);
  const p = r.previa;
  $("#painel-resultado").innerHTML = `
    <div class="veredito ${r.passou ? "sim" : "nao"}">
      <div><strong>${r.passou ? "PASSA" : "NÃO PASSA"}</strong><p>${esc(r.veredito)}</p></div>
      <div class="etiqueta">Prova ${r.prova.toUpperCase()}<br>${esc(r.perfil)}<br>${esc(r.relatorio.split("/").pop().replace("_relatorio.md", ""))}</div>
    </div>
    ${diagnosticoHtml(r)}
    ${r.recomendacao ? `<div class="recomendacao">${esc("Recomendação pelo sinal medido: " + amigavel(r.recomendacao))}</div>` : ""}
    <div class="cartoes">${kpis}</div>
    <div class="graficos">
      <div class="cartao"><h3>Espectro do ensaio</h3><div class="grafico" id="g-espectro"></div></div>
      <div class="cartao"><h3>Pacotes aceitos por segundo</h3><div class="grafico" id="g-pacotes"></div></div>
    </div>
    ${conferencia(r)}
    <div class="cartao">
      <h3>Pacotes recebidos, na ordem da sequência</h3>
      ${p ? `<p>${p.tamanho.toLocaleString("pt-BR")} bytes remontados na ordem da sequência · SHA-256</p><p class="hash">${p.sha256}</p><pre class="mensagem">${esc(p.hexa.join("\n"))}</pre>` : `<p class="mudo">Nenhum pacote recebido.</p>`}
      <div class="acoes">
        ${r.arquivo_recebido ? `<a class="botao fantasma" href="${url(r.arquivo_recebido)}" download>Baixar os pacotes em sequência</a>` : ""}
        <a class="botao fantasma" href="${url(r.relatorio)}" target="_blank">Relatório em texto</a>
      </div>
    </div>
    ${r.figura ? `<div class="cartao"><h3>Figura do relatório</h3><img class="figura" src="${url(r.figura)}" data-legenda="${esc(r.figura)}"></div>` : ""}`;
  $("#salvar-distancia").addEventListener("click", () => gravarDistancia(r.relatorio, $("#distancia-medida").value, true));
  if (r.espectro) grafico($("#g-espectro"), r.espectro.f_khz, r.espectro.db, { marcas: r.limites_banda_khz, rotuloX: "kHz do centro" });
  else $("#g-espectro").innerHTML = `<p class="mudo">A gravação foi apagada para liberar espaço; o espectro do ensaio está na figura do relatório, abaixo.</p>`;
  grafico($("#g-pacotes"), r.por_segundo.map((_, i) => i), r.por_segundo, { barras: true, rotuloX: "segundos" });
}
const ICONES = { ok: "✓", alerta: "!", erro: "✕", info: "i" };
function diagnosticoHtml(r) {
  const d = r.diagnostico;
  if (!d) return "";
  const c = d.causa;
  const causa = c
    ? `<div class="causa ${c.estado}"><span class="causa-rotulo">${r.passou ? "Atenção" : "Por que não passou"}</span><b>${esc(c.titulo)}</b><p>${esc(c.detalhe)}</p>${c.acao ? `<p class="acao"><b>O que fazer:</b> ${esc(c.acao)}</p>` : ""}</div>`
    : `<div class="causa ok"><span class="causa-rotulo">Diagnóstico</span><b>${r.passou ? "Tudo dentro do esperado" : "Nenhuma causa clara"}</b><p>${r.passou ? "Nenhuma verificação apontou problema." : "As verificações não acharam um problema; repita o ensaio e compare."}</p></div>`;
  const itens = d.itens.map((i) => `
    <li class="${i.estado}"><span class="marca-estado">${ICONES[i.estado]}</span><div><b>${esc(i.titulo)}</b><small>${esc(i.detalhe)}</small>${i.acao && i.estado !== "ok" ? `<small class="acao">${esc(i.acao)}</small>` : ""}</div></li>`).join("");
  const resumo = `${d.erros} erro${d.erros === 1 ? "" : "s"}, ${d.alertas} alerta${d.alertas === 1 ? "" : "s"}`;
  return `<div class="cartao diagnostico">${causa}
    <h3 class="subtitulo">Verificações <span class="mudo pequeno">(${resumo})</span></h3>
    <ul class="verificacoes">${itens}</ul></div>`;
}
function conferencia(r) {
  const c = r.conferencia;
  if (!c) {
    return r.previa ? `<div class="cartao conferencia vazia"><h3>Arquivo do professor recuperado</h3><p class="mudo">Para o painel refazer o arquivo e conferir byte a byte, coloque neste PC a mesma cópia que o TX transmitiu, na página <a data-ir="arquivo">Arquivo do professor</a>.</p></div>` : "";
  }
  const faltam = c.pedacos - c.iguais;
  return `<div class="cartao conferencia ${c.identico ? "sim" : "parcial"}">
    <div class="conferencia-topo">
      <div><h3>Arquivo do professor recuperado</h3><p class="mudo">${esc(c.original)} · refeito só com o que chegou pelo ar</p></div>
      <span class="pilula ${c.identico ? "sim" : "nao"}">${c.identico ? "IDÊNTICO AO ORIGINAL" : `FALTAM ${faltam.toLocaleString("pt-BR")} PEDAÇOS`}</span>
    </div>
    <div class="cartoes">
      <div class="kpi principal"><span>Recuperado</span><b>${BR(c.percentual, 2)}%</b></div>
      <div class="kpi"><span>Pedaços iguais</span><b>${c.iguais.toLocaleString("pt-BR")} de ${c.pedacos.toLocaleString("pt-BR")}</b></div>
      <div class="kpi"><span>SHA-256</span><b class="pequeno">${c.sha256 === c.sha256_original ? "confere com o original" : "diferente do original"}</b></div>
    </div>
    <p class="hash">${c.sha256}</p>
    ${c.texto !== null ? `<pre class="mensagem texto">${esc(c.texto)}</pre>` : ""}
    <div class="acoes"><a class="botao" href="${url(c.arquivo)}" download="${esc(c.original)}">Baixar o arquivo recuperado</a></div>
  </div>`;
}
// as frases dos scripts falam em --perfil X; no painel, o nome do perfil
const amigavel = (texto) => String(texto).replace(/use --perfil (\S+)/g, (_, p) => `use ${NOMES_PERFIL[p] || p}`);
const NOMES_PERFIL = { "prova-a-8psk": "8-PSK", "prova-a": "DQPSK", "prova-a-fec": "DQPSK + FEC" };
// de onde veio a medida: "teste rápido (8-PSK, 09:54)" ou "ensaio (DQPSK + FEC, 10:25)"
function origemDaMedida(relatorio, perfil) {
  const nome = (relatorio || "").split("/").pop();
  const hora = /_\d{8}_(\d{2})(\d{2})\d{2}_relatorio\.md$/.exec(nome);
  const tipo = nome.startsWith("teste_") ? "Último teste rápido" : "Último ensaio";
  const detalhes = [NOMES_PERFIL[perfil] || perfil, hora ? `${hora[1]}:${hora[2]}` : ""].filter(Boolean).join(", ");
  return detalhes ? `${tipo} (${detalhes})` : tipo;
}
function mostrarRecomendacao(texto, aplicar = false, relatorio = "", perfil = "") {
  const m = /--perfil (\S+)/.exec(texto);
  est.recomendacao = { perfil: m ? m[1] : null, relatorio };
  $$("#perfis-a button").forEach((b) => b.classList.toggle("recomendado", m && b.dataset.perfil === m[1]));
  const el = $("#recomendacao-a");
  const origem = origemDaMedida(relatorio, perfil);
  if (aplicar && m) {
    escolherPerfilA(m[1]);
    acao("/api/preferencias", { perfil_a: m[1] });
    el.innerHTML = `<div class="instrucao">Use <b>${NOMES_PERFIL[m[1]] || m[1]}</b> no ensaio que vale. ${est.papel === "rx" ? "Diga ao TX para escolher o mesmo perfil." : ""}<br><small>${esc(origem)}: ${esc(amigavel(texto))}</small></div>`;
  } else {
    el.innerHTML = `<span>${esc(origem)}: ${esc(amigavel(texto))}</span>`;
  }
  el.classList.remove("escondido");
  desenharEscolhaContraSinal();
}
// escolheu um perfil acima do que o sinal medido aguenta: avisa (a borda verde é a escolha)
const ORDEM_PERFIS_A = ["prova-a-fec", "prova-a", "prova-a-8psk"];
function desenharEscolhaContraSinal() {
  const el = $("#recomendacao-a");
  const aviso = $("#aviso-escolha", el);
  if (aviso) aviso.remove();
  const rec = est.recomendacao && est.recomendacao.perfil;
  if (!rec || !est.perfilA || el.classList.contains("escondido")) return;
  if (ORDEM_PERFIS_A.indexOf(est.perfilA) > ORDEM_PERFIS_A.indexOf(rec)) {
    el.insertAdjacentHTML("beforeend", `<div id="aviso-escolha" class="aviso-escolha">Escolhido: <b>${NOMES_PERFIL[est.perfilA]}</b>, acima do que o sinal medido aguenta (<b>${NOMES_PERFIL[rec]}</b>): o ensaio pode não passar. Rode o teste rápido de novo com as antenas na posição final.</div>`);
  }
}
function desenharResumoA() {
  const daSala = est.ensaios.filter((x) => x.prova === "a" && !x.nome.startsWith("teste_a"));
  const passaram = daSala.filter((x) => x.passou).sort((x, y) => y.goodput_kbps - x.goodput_kbps);
  const e = passaram[0] || daSala[0]; // o maior goodput que passou; senão, o último ensaio
  if (!e) return;
  const sim = e.nome.startsWith("simulado") ? ' <span class="selo-sim">SIMULAÇÃO</span>' : "";
  $("#resumo-a").classList.remove("mudo");
  $("#resumo-a").innerHTML = `
    <div class="kpi ${e.passou ? "principal" : "ruim"}"><span>Veredito</span><b>${e.passou ? "PASSA" : "NÃO PASSA"}</b></div>
    <div class="kpi principal"><span>Goodput</span><b>${e.goodput_kbps} kbit/s</b></div>
    <div class="kpi"><span>PER</span><b>${e.per === null ? "-" : (100 * e.per).toFixed(3) + "%"}</b></div>
    <div class="kpi"><span>Perfil</span><b>${esc(NOMES_PERFIL[e.perfil] || e.perfil)}</b></div>
    <div class="kpi ensaio-link" data-relatorio="${esc(e.relatorio)}"><span>Ensaio${sim}</span><b class="pequeno">${esc(e.nome)}</b></div>`;
}
function textoDistancia(p) {
  const e = p.estimada;
  const faixa = e ? `faixa provável ${BR(e.minimo, 0)} a ${BR(e.maximo, 0)} m; régua: ${esc(e.referencia)}` : "";
  if (p.distancia_m !== null) {
    return `<b>${BR(p.distancia_m)} m</b>` + (e ? `<small class="pelo-sinal" title="${faixa}">pelo sinal ≈ ${BR(e.metros, 0)} m</small>` : "");
  }
  if (e) return `<span title="${faixa}">≈ ${BR(e.metros, 0)} m</span>`;
  return `<span class="mudo" title="${esc(p.motivo || "")}">-</span>`;
}
async function carregarProvaB(trocarPosicao = true) {
  const r = await acao("/api/posicoes");
  if (!r) return;
  const medida = r.maior_distancia_m, estimada = r.maior_estimada_m;
  $("#maior-b").textContent = medida !== null ? `${BR(medida)} m` : estimada !== null ? `≈ ${BR(estimada, 0)} m` : "-";
  $("#maior-b-nota").textContent = medida === null && estimada !== null ? "estimada pelo sinal"
    : estimada !== null && estimada > medida ? `≈ ${BR(estimada, 0)} m estimada pelo sinal` : "";
  $("#tabela-b").innerHTML = `<tr><th>Posição</th><th>Distância</th><th>Resultado</th><th>Goodput</th><th>PER</th><th>Pacotes</th><th>Eb/N0</th></tr>` +
    (r.posicoes.map((p) => `<tr class="clicavel ensaio-link" data-relatorio="${esc(p.relatorio)}">
      <td><b>${esc(p.nome)}</b></td><td class="num">${textoDistancia(p)}</td>
      <td><span class="pilula ${p.passou ? "sim" : "nao"}">${p.passou ? "PASSOU" : "não passou"}</span></td>
      <td class="num">${p.goodput_kbps} kbit/s</td><td class="num">${p.per === null ? "-" : (100 * p.per).toFixed(2) + "%"}</td>
      <td class="num">${p.pacotes ?? "-"}</td><td class="num">${p.ebn0_db === null ? "-" : p.ebn0_db.toFixed(1) + " dB"}</td></tr>`).join("") ||
      `<tr><td colspan="7" class="mudo">Nenhuma posição gravada hoje.</td></tr>`);
  if (trocarPosicao) escolherPosicao(r.proxima);
}
function desenharInicio() {
  const e = est.ensaios[0];
  if (!e) return;
  $("#inicio-ultimo-corpo").innerHTML = `
    <div class="ensaio" data-relatorio="${esc(e.relatorio)}"><span class="selo ${e.passou ? "sim" : "nao"}"></span><b>${esc(e.nome)}</b><span class="valor">${e.goodput_kbps} kbit/s</span><small>Prova ${e.prova.toUpperCase()} · ${esc(e.perfil)} · ${e.passou ? "PASSA" : "NÃO PASSA"}</small></div>`;
}

/* ---------- espectro ao vivo ---------- */
async function definirAoVivo(ligar, silencioso = false) {
  if (!ligar && !est.aoVivo) return;
  const r = await acao("/api/ao_vivo", { ligar, perfil: $("#perfil-espectro").value, ganho_db: num($("#ganho-espectro").value) });
  if (!r) return;
  est.aoVivo = r.ligado;
  $("#botao-espectro").textContent = r.ligado ? "Desligar" : "Ligar";
  if (!silencioso && r.ligado) lacoAoVivo();
}
async function lacoAoVivo() {
  for (let i = 0; i < 100000 && est.aoVivo; i++) {
    const r = await acao("/api/quadro_ao_vivo");
    if (!r || !r.ligado) {
      est.aoVivo = false;
      $("#botao-espectro").textContent = "Ligar";
      if (r && r.erro) avisar("RTL: " + r.erro);
      return;
    }
    const q = r.quadro;
    if (q && est.pagina === "espectro") {
      grafico($("#grafico-espectro"), q.f_khz, q.db, { faixa: q.sinal_khz, rotuloX: "kHz do centro" });
      $("#nivel-espectro").textContent = `${q.nivel_dbfs} dBFS`;
      $("#saturadas-espectro").textContent = `${q.saturadas}%`;
    }
    await new Promise((ok) => setTimeout(ok, 600));
  }
}

/* ---------- alcance, galeria, calibração, configuração ---------- */
async function carregarPosicoes(depoisDoRelatorio = false) {
  const r = await acao("/api/posicoes?pasta=" + encodeURIComponent($("#pasta-alcance").value));
  if (!r) return;
  $("#tabela-posicoes").innerHTML = `<tr><th>Posição</th><th>Resultado</th><th>Distância (m)</th></tr>` +
    (r.posicoes.map((p) => `<tr><td><b>${esc(p.nome)}</b></td><td><span class="pilula ${p.passou ? "sim" : "nao"}">${p.passou ? "PASSOU" : "não passou"}</span></td><td><input data-posicao="${esc(p.nome)}" data-relatorio="${esc(p.relatorio)}" data-estimada="${p.estimada ? Math.round(p.estimada.metros) : ""}" type="number" step="any" value="${p.distancia_m ?? ""}" placeholder="${p.estimada ? "≈ " + Math.round(p.estimada.metros) + " (estimada)" : ""}"></td></tr>`).join("") ||
      `<tr><td colspan="3" class="mudo">Nenhuma posição da prova B nesta pasta.</td></tr>`);
  $$("#tabela-posicoes input").forEach((i) => i.addEventListener("change", () => gravarDistancia(i.dataset.relatorio, i.value)));
  const img = $("#figura-alcance");
  img.classList.toggle("escondido", !r.figura);
  if (r.figura) { img.src = url(r.figura) + "&t=" + Date.now(); img.dataset.legenda = r.figura; }
  if (depoisDoRelatorio) {
    const linha = $("#console").textContent.split("\n").reverse().find((l) => l.startsWith("Maior distância validada"));
    if (linha) $("#alcance-maior").textContent = linha.replace(/\*/g, "").replace("Maior distância validada: ", "Maior distância validada: ");
  }
}
async function carregarGaleria() {
  const r = await acao("/api/imagens");
  if (!r) return;
  $("#galeria").innerHTML = r.grupos.map((g) => `
    <div class="galeria-grupo"><h3>${esc(g.titulo)} <span class="mudo pequeno">(${g.imagens.length})</span></h3>
    <div class="miniaturas">${g.imagens.map((i) => `<div class="miniatura"><img loading="lazy" src="${url(i.caminho)}" data-legenda="${esc(i.caminho)}"><p>${esc(i.nome)}</p></div>`).join("")}</div></div>`).join("");
}
async function carregarCalibracao(nova) {
  const e = await acao("/api/estado?desde=999999");
  if (e) $("#ppm-atual").textContent = `${e.correcao_ppm >= 0 ? "+" : ""}${e.correcao_ppm} ppm`;
  if (nova !== undefined && nova !== null) {
    $("#ppm-novo").textContent = `${nova >= 0 ? "+" : ""}${nova} ppm`;
    $("#calibracao-nova").classList.remove("escondido");
    $("#botao-aplicar").dataset.ppm = nova;
  }
  const g = await acao("/api/imagens");
  const cal = g && g.grupos.find((x) => x.titulo === "Calibração");
  const img = $("#figura-calibracao");
  if (cal && cal.imagens.length) { img.src = url(cal.imagens[0].caminho); img.dataset.legenda = cal.imagens[0].caminho; img.classList.remove("escondido"); }
}
async function carregarArquivos() {
  const r = await acao("/api/arquivos");
  if (!r) return;
  est.arquivo = r.escolhido;
  $("#pasta-professor").textContent = r.pasta;
  const escolhido = r.escolhido && r.escolhido.caminho;
  $("#lista-arquivos").innerHTML = r.arquivos.map((a) => `
    <button class="arquivo-item ${a.caminho === escolhido ? "ativo" : ""}" data-caminho="${esc(a.caminho)}">
      <b>${esc(a.nome)}</b><small>${tamanho(a.tamanho)} · ${a.pacotes.toLocaleString("pt-BR")} pacotes · ${new Date(a.modificado * 1000).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}</small>
    </button>`).join("") || `<p class="mudo">A pasta está vazia. Arraste o arquivo do professor para a caixa ao lado.</p>`;
  $$("#lista-arquivos .arquivo-item").forEach((b) => b.addEventListener("click", async () => {
    if (await acao("/api/usar_arquivo", { caminho: b.dataset.caminho })) carregarArquivos();
  }));
  desenharArquivoEscolhido(r.escolhido);
  desenharArquivoAtual(r.escolhido);
}
function desenharArquivoAtual(i) {
  $$(".arquivo-atual").forEach((el) => {
    el.classList.toggle("falta", !i);
    $(".nome-arquivo-atual", el).textContent = i ? i.nome : "Nenhum arquivo ainda";
    $(".info-arquivo-atual", el).textContent = !i ? "Clique aqui e coloque o arquivo do professor" : i.erro ? i.erro : `${tamanho(i.tamanho)} · ${i.pacotes.toLocaleString("pt-BR")} pacotes de 128 bytes · ${i.tipo}`;
  });
}
function desenharArquivoEscolhido(i) {
  const el = $("#arquivo-escolhido");
  if (!i) { el.innerHTML = `<h3>Arquivo da prova</h3><p class="mudo">Nenhum arquivo ainda. Arraste o arquivo do professor para a caixa acima.</p>`; return; }
  if (i.erro) { el.innerHTML = `<h3>${esc(i.nome)}</h3><p class="aviso-texto">${esc(i.erro)}</p>`; return; }
  const linhas = i.tempos.map((t) => `<tr><td><b>${esc(t.nome)}</b></td><td class="num">${BR(t.goodput_kbps)} kbit/s</td><td class="num">${duracao(t.envio_s)}</td>
    <td>${t.fracao_em_60_s >= 1 ? `<span class="pilula sim">inteiro</span> ${BR(t.voltas_em_60_s)} vezes` : `<span class="pilula nao">${BR(100 * t.fracao_em_60_s)}%</span> do arquivo`}</td></tr>`).join("");
  el.innerHTML = `
    <div class="conferencia-topo"><div><h3>${esc(i.nome)}</h3><p class="mono">${esc(i.caminho)}</p></div><span class="pilula sim">ARQUIVO DA PROVA</span></div>
    <div class="cartoes">
      <div class="kpi principal"><span>Tamanho</span><b>${tamanho(i.tamanho)}</b></div>
      <div class="kpi principal"><span>Pacotes de 128 bytes</span><b>${i.pacotes.toLocaleString("pt-BR")}</b></div>
      <div class="kpi"><span>Como o TX lê</span><b class="pequeno">${esc(i.tipo)}</b></div>
    </div>
    ${i.aviso ? `<p class="mudo pequeno">${esc(i.aviso)}</p>` : ""}
    <p class="hash">SHA-256 ${i.sha256}</p>
    <h3 class="subtitulo">No ar, em cada perfil</h3>
    <table class="tabela"><tr><th>Perfil</th><th>Goodput</th><th>O arquivo inteiro leva</th><th>Nos 60 s da prova vai</th></tr>${linhas}</table>
    <h3 class="subtitulo">Começo do arquivo</h3>
    <pre class="mensagem${i.texto !== null ? " texto" : ""}">${esc(i.texto !== null ? i.texto : i.hexa.join("\n"))}</pre>`;
}
async function enviarArquivo(f) {
  if (!f) return;
  avisar(`Copiando ${f.name} para a pasta do professor…`, true);
  try {
    const r = await fetch("/api/receber_arquivo", { method: "POST", headers: { "X-Nome": encodeURIComponent(f.name) }, body: f });
    const d = await r.json();
    if (!r.ok) throw new Error(d.erro || r.statusText);
    avisar(`${f.name} está na pasta do professor e é o arquivo da prova`, true);
    if (est.pagina !== "arquivo") ir("arquivo"); else carregarArquivos();
  } catch (e) {
    avisar("Não deu para copiar: " + e.message);
  }
}

/* ---------- ligações ---------- */
function ligar() {
  $$("button[data-papel]").forEach((b) => b.addEventListener("click", () => aplicarPapel(b.dataset.papel)));
  $$("#perfis-a button").forEach((b) => b.addEventListener("click", () => { escolherPerfilA(b.dataset.perfil); acao("/api/preferencias", { perfil_a: b.dataset.perfil }); }));
  $$("#posicoes-b button").forEach((b) => b.addEventListener("click", () => escolherPosicao(b.dataset.posicao)));
  $$("[data-acao]").forEach((b) => b.addEventListener("click", () => executar(b.dataset.acao, b.dataset.prova)));
  $$("[data-simular]").forEach((b) => b.addEventListener("click", () => simular(b.dataset.simular)));
  $$("#filtro-prova button").forEach((b) => b.addEventListener("click", () => {
    est.filtro = b.dataset.filtro;
    $$("#filtro-prova button").forEach((x) => x.classList.toggle("ativo", x === b));
    desenharEnsaios();
  }));
  document.addEventListener("click", (ev) => {
    const destino = ev.target.closest("[data-ir]");
    if (destino) { ir(destino.dataset.ir); return; }
    const ensaio = ev.target.closest(".ensaio, .ensaio-link");
    if (ensaio) { abrirResultado(ensaio.dataset.relatorio); if (est.pagina !== "resultados") ir("resultados"); }
    const img = ev.target.closest("img[data-legenda]");
    if (img) { const cx = $("#caixa-imagem"); $("img", cx).src = img.src; $("p", cx).textContent = img.dataset.legenda; cx.classList.remove("escondido"); }
  });
  $("#caixa-imagem").addEventListener("click", () => $("#caixa-imagem").classList.add("escondido"));
  $("#botao-parar").addEventListener("click", async () => { est.aoVivo = false; await acao("/api/parar", {}); $("#botao-espectro").textContent = "Ligar"; atualizarEstado(); });
  $("#botao-espectro").addEventListener("click", () => definirAoVivo(!est.aoVivo));
  $("#botao-posicoes").addEventListener("click", () => carregarPosicoes());
  $("#botao-estimadas").addEventListener("click", () => {
    $$("#tabela-posicoes input").forEach((i) => { if (!i.value && i.dataset.estimada) i.value = i.dataset.estimada; });
  });
  $("#botao-alcance").addEventListener("click", () => {
    const distancias = Object.fromEntries($$("#tabela-posicoes input").map((i) => [i.dataset.posicao, i.value]));
    acao("/api/alcance", { pasta: $("#pasta-alcance").value, distancias }).then(atualizarEstado);
  });
  $("#botao-tom").addEventListener("click", () => acao("/api/tom", { freq_tom_hz: num($("#tom-freq").value), duracao_s: num($("#tom-duracao").value) * 60, uri: $("#uri").value.trim() }).then(atualizarEstado));
  $("#botao-calibrar").addEventListener("click", () => acao("/api/calibrar", { freq_tom_hz: num($("#cal-freq").value), minutos_ligado: num($("#cal-minutos").value) }).then(atualizarEstado));
  $("#botao-aplicar").addEventListener("click", async () => { const r = await acao("/api/aplicar_calibracao", { ppm: num($("#botao-aplicar").dataset.ppm) }, "Correção gravada no rtl.toml"); if (r) carregarCalibracao(); });
  $("#entrada-arquivo").addEventListener("change", (ev) => { enviarArquivo(ev.target.files[0]); ev.target.value = ""; });
  $("#botao-pasta").addEventListener("click", () => acao("/api/abrir_pasta", {}));
  let arrastando = 0;
  window.addEventListener("dragenter", (ev) => { ev.preventDefault(); arrastando++; document.body.classList.add("arrastando"); });
  window.addEventListener("dragleave", () => { if (--arrastando <= 0) { arrastando = 0; document.body.classList.remove("arrastando"); } });
  window.addEventListener("dragover", (ev) => ev.preventDefault());
  window.addEventListener("drop", (ev) => {
    ev.preventDefault();
    arrastando = 0;
    document.body.classList.remove("arrastando");
    enviarArquivo(ev.dataTransfer && ev.dataTransfer.files[0]);
  });
  $("#uri").addEventListener("change", () => acao("/api/preferencias", { uri: $("#uri").value.trim() }));
  $("#botao-pluto").addEventListener("click", async () => {
    avisar("Procurando o Pluto…", true);
    const r = await acao("/api/plutos", {});
    if (!r) return;
    $("#lista-uri").innerHTML = r.respondem.map((u) => `<option value="${esc(u)}">`).join("");
    if (r.respondem.length) { $("#uri").value = r.respondem[0]; avisar("Pluto encontrado em " + r.respondem[0], true); }
    else avisar("Nenhum Pluto respondeu: confira o cabo USB e espere ele ligar (30 s).");
    atualizarEstado();
  });
  $("#botao-ambiente").addEventListener("click", () => acao("/api/ambiente", {}).then(() => { ir("registro"); atualizarEstado(); }));
}

async function iniciar() {
  ligar();
  $("#perfil-espectro").innerHTML = ["prova-a", "prova-a-8psk", "prova-a-fec", "prova-b"].map((p) => `<option>${p}</option>`).join("");
  const e = await api("/api/estado?desde=0").catch(() => null);
  const p = (e && e.preferencias) || {};
  // o endereço pode pedir página, papel, ensaio e pasta (/?papel=rx&relatorio=...#resultados):
  // é assim que o ferramentas/capturar_painel.py tira os prints sem mexer nas preferências
  const pedido = new URLSearchParams(location.search);
  aplicarPapel(pedido.get("papel") || p.papel || "tx", false);
  escolherPerfilA(p.perfil_a || "prova-a");
  escolherPosicao("P1");
  carregarProvaB();
  $("#uri").value = p.uri || "";
  if (pedido.get("pasta")) $("#pasta-alcance").value = pedido.get("pasta");
  carregarArquivos();
  const relatorio = pedido.get("relatorio");
  if (relatorio) est.aberto = relatorio; // a lista não abre o mais novo por cima dele
  const inicial = location.hash.slice(1);
  ir(PAGINAS[inicial] ? inicial : "inicio");
  await carregarEnsaios();
  if (relatorio) abrirResultado(relatorio);
  atualizarEstado();
  setInterval(atualizarEstado, 700);
  setInterval(() => { $("#relogio").textContent = new Date().toLocaleTimeString("pt-BR"); }, 1000);
}
iniciar();

/* ---------- no ar agora (TX): o pedaço do arquivo que está saindo ---------- */
const ESTADOS_TX = { iniciando: "preparando", gerando: "gerando o sinal", pronto: "PRONTO", no_ar: "NO AR",
  concluido: "concluída", erro: "parou com erro", parado: "parado" };
let buscandoTrecho = false;
function pacotesPorSegundo(perfil) {
  const t = est.arquivo && (est.arquivo.tempos || []).find((x) => x.perfil === perfil);
  return t ? (t.goodput_kbps * 1000) / 1024 : null;
}
async function desenharNoAr(t) {
  if (!t || t.tipo !== "tx" || buscandoTrecho || !$$(".no-ar-agora").length) return;
  const pps = pacotesPorSegundo(t.perfil);
  let enviados = 0;
  if (pps && t.etapa === "no_ar" && t.falta_s !== null) enviados = Math.max(0, Math.floor((t.duracao_s - t.falta_s) * pps));
  if (pps && !t.rodando && t.etapa === "concluido") enviados = Math.floor(t.duracao_s * pps);
  buscandoTrecho = true;
  let r = null;
  try { r = await api(`/api/trecho?enviados=${enviados}`); } catch { r = null; } finally { buscandoTrecho = false; }
  if (!r) return;
  const noAr = t.etapa === "no_ar";
  const kpi = (rotulo, valor, principal = false) => `<div class="kpi${principal ? " principal" : ""}"><span>${rotulo}</span><b>${valor}</b></div>`;
  const numeros = [
    kpi("Pacote no ar", `${(r.atual + 1).toLocaleString("pt-BR")} de ${r.pacotes.toLocaleString("pt-BR")}`, noAr),
    kpi("Volta do arquivo", r.volta.toLocaleString("pt-BR")),
    kpi("Pacotes enviados", enviados.toLocaleString("pt-BR"), noAr),
    kpi("Bytes úteis enviados", tamanho(enviados * 128)),
    kpi("Taxa (goodput)", pps ? `${BR((pps * 1024) / 1000)} kbit/s` : "-"),
    kpi("Arquivo", esc(t.arquivo || "-")),
  ].join("");
  const fatias = r.trechos.map((p) => r.texto
    ? `<span class="fatia${p.indice === r.atual ? " atual" : ""}" title="pacote ${p.indice + 1}">${esc(p.texto)}</span>`
    : `<div class="fatia-hexa${p.indice === r.atual ? " atual" : ""}"><small>pacote ${(p.indice + 1).toLocaleString("pt-BR")}</small><pre>${esc(p.hexa.join("\n"))}</pre></div>`).join("");
  $$(".no-ar-agora").forEach((el) => {
    const estado = $(".noar-estado", el);
    estado.textContent = ESTADOS_TX[t.etapa] || t.etapa;
    estado.className = "pilula noar-estado " + (noAr ? "nao" : t.etapa === "concluido" ? "sim" : "");
    $(".noar-numeros", el).innerHTML = numeros;
    $(".barra-arquivo div", el).style.width = `${(100 * (r.atual + 1)) / r.pacotes}%`;
    $(".noar-trechos", el).innerHTML = (r.texto ? `<div class="texto-no-ar">${fatias}</div>` : `<div class="hexa-no-ar">${fatias}</div>`) +
      `<p class="mudo pequeno">${noAr ? "O destaque é o pacote saindo agora (pelo relógio do TX: a taxa no ar é fixa)." : "O começo do arquivo, que sai primeiro."}${r.texto ? "" : " Arquivo binário ou criptografado: os bytes em hexadecimal."}</p>`;
  });
}

/* ---------- recebendo agora (RX): pacotes e velocidade enquanto decodifica ---------- */
function desenharRecebendo(t) {
  const cartoes = $$(".recebendo");
  if (!t || !(t.tipo === "rx" || t.tipo === "simulado") || !cartoes.length) return;
  const av = t.avanco || [];
  const ultimo = av[av.length - 1];
  // velocidade por bloco: pacotes novos * 1024 bits / segundos de gravação do bloco
  const xs = [], ys = [];
  let bits = 0, segundos = 0;
  av.forEach(([lido, , certos], i) => {
    const [antes, , certosAntes] = i ? av[i - 1] : [0, 0, 0];
    const dt = lido - antes, novos = certos - certosAntes;
    if (dt <= 0) return;
    xs.push(lido); ys.push((novos * 1024) / dt / 1000);
    if (novos > 0) { bits += novos * 1024; segundos += dt; }
  });
  const gravando = t.etapa === "gravando" || (t.etapa === "iniciando" && t.tipo === "rx");
  const estado = !t.rodando ? (t.etapa === "erro" ? "erro" : "concluído") : ultimo ? "decodificando" : gravando ? "gravando" : "preparando";
  const kpi = (rotulo, valor, principal = false) => `<div class="kpi${principal ? " principal" : ""}"><span>${rotulo}</span><b>${valor}</b></div>`;
  const numeros = [
    kpi("Pacotes certos", ultimo ? ultimo[2].toLocaleString("pt-BR") : "-", true),
    kpi("Goodput até agora", segundos ? `${BR(bits / segundos / 1000)} kbit/s` : "-", true),
    kpi("Decodificado", ultimo ? `${BR(ultimo[0])} de ${BR(ultimo[1])} s` : "-"),
    kpi("Bytes úteis", ultimo ? tamanho(ultimo[2] * 128) : "-"),
  ].join("");
  cartoes.forEach((el) => {
    el.classList.add("mostrar");
    const pilula = $(".rx-estado", el);
    pilula.textContent = gravando && t.rodando ? `gravando${t.falta_s !== null ? " · " + Math.ceil(t.falta_s) + " s" : ""}` : estado;
    pilula.className = "pilula rx-estado " + (estado === "concluído" ? "sim" : t.rodando ? "nao" : "");
    $(".rx-numeros", el).innerHTML = numeros;
    $(".barra-arquivo div", el).style.width = ultimo ? `${(100 * ultimo[0]) / ultimo[1]}%` : "0%";
    if (xs.length) grafico($(".rx-grafico", el), xs, ys, { barras: true, rotuloX: "s da gravação · kbit/s" });
  });
}

/* ---------- aviso sonoro: PRONTO, NO AR, fim e erro (ninguém precisa ficar olhando a tela) ---------- */
// O som é gerado pelo próprio navegador (Web Audio), sem arquivo. O navegador só libera o som
// depois de um clique na página: o primeiro clique (por exemplo, no TRANSMITIR) já libera.
const SONS = {
  pronto: [[880, 0.18], [0, 0.08], [880, 0.18], [0, 0.08], [1320, 0.45]], // três bipes: avise o RX
  no_ar: [[660, 0.6]],
  gravando: [[660, 0.25]],
  concluido: [[523, 0.15], [659, 0.15], [784, 0.3]],
  erro: [[220, 0.35], [0, 0.1], [180, 0.5]],
};
let audio = null;
let somLigado = (() => { try { return localStorage.getItem("som") !== "desligado"; } catch { return true; } })();
function liberarSom() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch { audio = null; }
}
function tocar(nome) {
  if (!somLigado || !SONS[nome]) return;
  liberarSom();
  if (!audio) return;
  let t = audio.currentTime + 0.02;
  for (const [freq, dur] of SONS[nome]) {
    if (freq > 0) {
      const osc = audio.createOscillator(), ganho = audio.createGain();
      osc.type = "square";
      osc.frequency.value = freq;
      ganho.gain.setValueAtTime(0.0001, t);
      ganho.gain.exponentialRampToValueAtTime(0.25, t + 0.01);
      ganho.gain.exponentialRampToValueAtTime(0.0001, t + dur);
      osc.connect(ganho).connect(audio.destination);
      osc.start(t);
      osc.stop(t + dur + 0.02);
    }
    t += dur;
  }
}
const TITULO = document.title;
let piscar = null;
function piscarTitulo(texto, segundos) {
  clearInterval(piscar);
  let n = 0;
  piscar = setInterval(() => {
    document.title = n % 2 ? TITULO : texto;
    if (++n > segundos * 2) { clearInterval(piscar); document.title = TITULO; }
  }, 500);
}
const etapasAvisadas = { id: null, etapa: null };
function avisarEtapa(t) {
  if (!t) return;
  if (etapasAvisadas.id !== t.id) { etapasAvisadas.id = t.id; etapasAvisadas.etapa = t.etapa; return; }
  if (etapasAvisadas.etapa === t.etapa) return;
  etapasAvisadas.etapa = t.etapa;
  const nome = t.etapa === "pronto" ? "pronto" : t.etapa === "no_ar" ? "no_ar"
    : t.etapa === "gravando" ? "gravando" : t.etapa === "concluido" ? "concluido" : t.etapa === "erro" ? "erro" : null;
  if (!nome) return;
  tocar(nome);
  if (nome === "pronto") {
    setTimeout(() => tocar("pronto"), 1500); // repete: não dá para perder
    piscarTitulo("🔔 PRONTO: GRAVE NO RX", 10);
  }
}
document.addEventListener("click", liberarSom, { capture: true });
function desenharSom() {
  const chip = $("#chip-som");
  chip.textContent = somLigado ? "Som: ligado" : "Som: desligado";
  chip.classList.toggle("ok", somLigado);
}
$("#chip-som").addEventListener("click", () => {
  somLigado = !somLigado;
  try { localStorage.setItem("som", somLigado ? "ligado" : "desligado"); } catch { /* sem armazenamento: vale só nesta aba */ }
  desenharSom();
  if (somLigado) tocar("pronto"); // ao ligar, toca o aviso para conferir o volume
});
desenharSom();

/* ---------- distância medida: gravada no ensaio, vira régua para os outros ---------- */
async function gravarDistancia(relatorio, valor, reabrir = false) {
  const r = await acao("/api/distancia", { relatorio, distancia_m: valor === "" ? null : num(valor) },
    valor === "" ? "Distância apagada" : `Distância de ${valor} m gravada no ensaio`);
  if (!r) return;
  carregarProvaB(false);
  if (reabrir) abrirResultado(relatorio);
}

/* ---------- espaço em disco: apagar gravações já decodificadas ---------- */
const GB = (b) => `${BR(b / 1e9, 1)} GB`;
async function carregarEspaco() {
  const r = await acao("/api/espaco");
  if (!r) return;
  $("#espaco-info").textContent = r.gravacoes
    ? `${r.gravacoes} gravações já decodificadas ocupam ${GB(r.bytes)} (${r.de_hoje} de hoje, ${GB(r.bytes_de_hoje)}).`
    : "Nenhuma gravação decodificada ocupando espaço.";
  $("#liberar-antigas").disabled = r.gravacoes - r.de_hoje === 0;
  $("#liberar-todas").disabled = r.gravacoes === 0;
}
async function liberar(incluirHoje) {
  const r0 = await acao("/api/espaco");
  if (!r0) return;
  const n = incluirHoje ? r0.gravacoes : r0.gravacoes - r0.de_hoje;
  const b = incluirHoje ? r0.bytes : r0.bytes - r0.bytes_de_hoje;
  const aviso = `Apagar ${n} gravações (${GB(b)})?\n\nOs resultados, relatórios, gráficos e o arquivo recuperado ficam. ` +
    "Não dá para desfazer: essas gravações não poderão mais ser reprocessadas com outro perfil.";
  if (!n || !confirm(aviso)) return;
  const r = await acao("/api/liberar", { incluir_hoje: incluirHoje });
  if (r) avisar(`${r.apagadas} gravações apagadas: ${GB(r.bytes)} liberados`, true);
  carregarEspaco();
}
$("#liberar-antigas").addEventListener("click", () => liberar(false));
$("#liberar-todas").addEventListener("click", () => liberar(true));
