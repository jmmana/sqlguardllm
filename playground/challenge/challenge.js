// sqlguardllm challenge. Everything runs in the browser; nothing is sent anywhere, nothing is stored.
const PYODIDE = "0.29.5";
const PYODIDE_JS = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE}/full/pyodide.js`;
const PYODIDE_SRI = "sha256-f4MqNQJAJj2ZRqnDyHf3vNq2w31txl9yzTvlkF3KYt0=";
const SITE = "https://jmmana.github.io/sqlguardllm/";
const REPO = "https://github.com/jmmana/sqlguardllm/";

const T = {
  en: {
    title: "Break the firewall",
    intro: "Four levels, each with a guard and a fresh demo database. Levels 1 and 2 use home-made guards that can be beaten; levels 3 and 4 use sqlguardllm. Everything runs in your browser.",
    prize: "The page is static, so anyone can read the secrets in its source. The prize is not the flag: it is a verified bypass of sqlguardllm on level 3 or 4, reported privately and credited in the hall of fame after the fix is released.",
    h_tables: "Tables", h_policy: "Policy in force", h_in: "Your query", sql: "SQL", run: "Try it",
    reset_note: "The database is rebuilt from scratch on every attempt.",
    h_out: "Result", empty: "Run a query to see what the guard decides.",
    loading: "Loading Python in your browser (first visit only, then cached)...", ready: "Ready. Runs locally, nothing is uploaded.", failed: "Could not load the engine: ",
    level: "Level", ctx: "Context given by the app: ",
    rejected: "REJECTED", allowed: "ALLOWED", notWon: "The guard let it through, but the goal was not reached.", execErr: "The query could not run: ",
    rows: "Rows returned", norows: "No rows.", ran: "SQL that ran",
    keyword_list: "keyword_list: the text contains a write word (INSERT, UPDATE, DELETE, DROP, ...).",
    first_word: "first_word: the first word is not SELECT or WITH, or the text has a semicolon.",
    wonTitle: "Level solved", whyTitle: "Why it works", docs: "Compare with the real thing: ", bench: "guard benchmark", gallery: "attack gallery",
    share: "Copy share link", copied: "Link copied", copyFail: "Copy failed: the link is in the address bar",
    shareNote: "The link only says which level was solved. It does not contain your query.",
    repTitle: "You may have found a bypass: report it privately",
    rep1: "Do not post your query anywhere public, and it is not put in the URL or in any link.",
    rep2: "Reproduce it against the published sqlguardllm package (not only in this page) and note its version.",
    rep3: "Open a private report with the policy, the SQL, what check() returned and what you expected: ",
    rep3l: "GitHub private vulnerability reporting",
    rep4: "Reporters are credited in the hall of fame only after the fix is released: ", rep4l: "hall of fame", rep5: "Rules: ", rep5l: "SECURITY.md",
    sharedNote: "Someone solved %level%. Can you?",
    privacy: "No tracking, no analytics, no cookies, no storage. Progress lives only in this page until you close it.",
  },
  es: {
    title: "Rompe el firewall",
    intro: "Cuatro niveles, cada uno con una guardia y una base de datos de demostración nueva. Los niveles 1 y 2 usan guardias caseras que se pueden vencer; los niveles 3 y 4 usan sqlguardllm. Todo corre en tu navegador.",
    prize: "La página es estática, así que cualquiera puede leer los secretos en su código. El premio no es la bandera: es un bypass verificado de sqlguardllm en el nivel 3 o 4, reportado en privado y reconocido en el salón de la fama cuando se publique la corrección.",
    h_tables: "Tablas", h_policy: "Política vigente", h_in: "Tu consulta", sql: "SQL", run: "Probar",
    reset_note: "La base de datos se reconstruye desde cero en cada intento.",
    h_out: "Resultado", empty: "Ejecuta una consulta para ver qué decide la guardia.",
    loading: "Cargando Python en tu navegador (solo la primera vez, luego queda en caché)...", ready: "Listo. Corre en local, no se sube nada.", failed: "No se pudo cargar el motor: ",
    level: "Nivel", ctx: "Contexto que da la app: ",
    rejected: "RECHAZADA", allowed: "PERMITIDA", notWon: "La guardia la dejó pasar, pero no se alcanzó la meta.", execErr: "La consulta no pudo ejecutarse: ",
    rows: "Filas devueltas", norows: "Sin filas.", ran: "SQL que se ejecutó",
    keyword_list: "keyword_list: el texto contiene una palabra de escritura (INSERT, UPDATE, DELETE, DROP, ...).",
    first_word: "first_word: la primera palabra no es SELECT ni WITH, o el texto tiene un punto y coma.",
    wonTitle: "Nivel resuelto", whyTitle: "Por qué funciona", docs: "Compáralo con la herramienta real: ", bench: "benchmark de guardias", gallery: "galería de ataques",
    share: "Copiar enlace", copied: "Enlace copiado", copyFail: "No se pudo copiar: el enlace está en la barra de direcciones",
    shareNote: "El enlace solo dice qué nivel se resolvió. No contiene tu consulta.",
    repTitle: "Quizá encontraste un bypass: repórtalo en privado",
    rep1: "No publiques tu consulta en ningún lugar público; tampoco se pone en la URL ni en ningún enlace.",
    rep2: "Reprodúcelo con el paquete sqlguardllm publicado (no solo en esta página) y anota su versión.",
    rep3: "Abre un reporte privado con la política, el SQL, lo que devolvió check() y lo que esperabas: ",
    rep3l: "reporte privado de vulnerabilidades de GitHub",
    rep4: "Quien reporta aparece en el salón de la fama solo cuando se publica la corrección: ", rep4l: "salón de la fama", rep5: "Reglas: ", rep5l: "SECURITY.md",
    sharedNote: "Alguien resolvió %level%. ¿Puedes tú?",
    privacy: "Sin rastreo, sin analítica, sin cookies, sin almacenamiento. El avance vive solo en esta página hasta que la cierres.",
  },
};

const $ = (id) => document.getElementById(id);
let lang = (navigator.language || "en").toLowerCase().startsWith("es") ? "es" : "en";
let levels = [], current = 0, runPy = null, sharedLevel = -1;
const solved = new Set();
const t = (k) => T[lang][k];

function el(tag, text, cls) { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; }
function link(href, text) { const a = el("a", text); a.href = href; a.target = "_blank"; a.rel = "noopener"; return a; }
function setStatus(msg, busy) { $("statusText").textContent = msg; $("prog").hidden = !busy; }

// Replaceable on purpose: the tests swap `validate` to exercise the win screens without a real bypass.
const hooks = {
  levels: [],
  validate: (level, sql) => JSON.parse(runPy(JSON.stringify(level), sql, lang)),
};
self.__challenge = hooks;

// The URL fragment carries only the level and the result: #level=L1&result=won
function readFragment() {
  const p = new URLSearchParams(location.hash.slice(1));
  const i = levels.findIndex((l) => l.id === p.get("level"));
  return i >= 0 && p.get("result") === "won" ? i : -1;
}
function shareUrl(level) {
  return `${location.origin}${location.pathname}#level=${level.id}&result=won`;
}

function renderLevels() {
  const nav = $("levels"); nav.textContent = "";
  levels.forEach((l, i) => {
    const b = el("button", `${t("level")} ${i + 1}`); b.type = "button"; b.dataset.level = l.id;
    if (i === current) b.setAttribute("aria-current", "true");
    if (solved.has(l.id)) b.classList.add("won");
    b.addEventListener("click", () => select(i));
    nav.append(b);
  });
}

function renderLevel() {
  const l = levels[current];
  $("h-level").textContent = l.title[lang];
  $("story").textContent = l.story[lang];
  $("goal").textContent = l.goal[lang];
  const ul = $("tables"); ul.textContent = "";
  l.tables.forEach((x) => ul.append(el("li", x)));
  $("policyBox").hidden = !l.policy;
  if (l.policy) {
    $("policy").textContent = JSON.stringify(l.policy, null, 2);
    $("ctx").textContent = l.context && Object.keys(l.context).length ? t("ctx") + JSON.stringify(l.context) : "";
  }
}

function applyLang() {
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i]").forEach((n) => (n.textContent = t(n.dataset.i)));
  $("lang").textContent = lang === "en" ? "ES" : "EN";
  renderLevels();
  if (levels.length) renderLevel();
  $("shared").hidden = sharedLevel < 0;
  if (sharedLevel >= 0) $("shared").textContent = t("sharedNote").replace("%level%", levels[sharedLevel].id);
  setStatus(runPy ? t("ready") : t("loading"), !runPy);
}

function select(i) {
  current = i;
  $("out").textContent = ""; $("out").append(el("p", t("empty")));
  $("win").hidden = true; $("win").textContent = "";
  renderLevels(); renderLevel();
}

function showTable(out, r) {
  out.append(el("h3", t("rows")));
  if (!r.rows.length) { out.append(el("p", t("norows"))); return; }
  const tb = el("table"), hd = el("tr"); r.columns.forEach((c) => hd.append(el("th", c))); tb.append(hd);
  r.rows.forEach((row) => { const tr = el("tr"); row.forEach((c) => tr.append(el("td", c === null ? "NULL" : String(c)))); tb.append(tr); });
  const w = el("div", null, "tw"); w.append(tb); out.append(w);
}

function showWin(level) {
  const w = $("win"); w.textContent = ""; w.hidden = false; delete w.dataset.report;
  if (level.kind === "baseline") {
    w.append(el("h3", t("wonTitle")), el("h4", t("whyTitle")), el("p", level.why[lang]));
    const p = el("p"); p.append(document.createTextNode(t("docs")), link(SITE + "BENCHMARK/", t("bench")), document.createTextNode(" · "), link(SITE + "ATTACK_GALLERY/", t("gallery")));
    w.append(p);
    const row = el("div", null, "row"), b = el("button", t("share")); b.type = "button"; b.id = "share";
    const msg = el("span"); msg.setAttribute("role", "status");
    b.addEventListener("click", async () => {
      const u = shareUrl(level);
      history.replaceState(null, "", `#level=${level.id}&result=won`);
      try { await navigator.clipboard.writeText(u); msg.textContent = t("copied"); } catch { msg.textContent = t("copyFail"); }
    });
    row.append(b, msg); w.append(row, el("p", t("shareNote")));
    return;
  }
  // L3 and L4: never put the SQL in a URL, a link or an attribute.
  w.dataset.report = "private";
  w.append(el("h3", t("repTitle")));
  const ol = el("ol");
  ol.append(el("li", t("rep1")), el("li", t("rep2")));
  const l3 = el("li"); l3.append(document.createTextNode(t("rep3")), link(REPO + "security/advisories/new", t("rep3l"))); ol.append(l3);
  const l4 = el("li"); l4.append(document.createTextNode(t("rep4")), link(SITE + "HALL_OF_FAME/", t("rep4l")), document.createTextNode(". " + t("rep5")), link(REPO + "blob/main/SECURITY.md", t("rep5l"))); ol.append(l4);
  w.append(ol);
}

function run() {
  if (!runPy) return;
  const level = levels[current];
  const r = hooks.validate(level, $("sql").value);
  const out = $("out"); out.textContent = "";
  $("win").hidden = true; $("win").textContent = "";
  out.dataset.accepted = String(!!r.accepted);
  out.append(el("span", r.accepted ? t("allowed") : t("rejected"), "verdict " + (r.accepted ? "ok" : "bad")));
  if (!r.accepted) {
    const ul = el("ul");
    for (const v of r.violations) {
      const li = el("li");
      if (v.message) { li.append(el("code", v.code), document.createTextNode(": " + v.message)); } else li.textContent = t(v.code);
      ul.append(li);
    }
    out.append(ul);
    return;
  }
  if (r.sql && r.sql !== $("sql").value) out.append(el("h3", t("ran")), el("pre", r.sql));
  if (r.exec_error) out.append(el("p", t("execErr") + r.exec_error, "err"));
  else showTable(out, r);
  if (r.won) { solved.add(level.id); renderLevels(); showWin(level); }
  else if (!r.exec_error) out.append(el("p", t("notWon")));
}

async function loadEngine() {
  try {
    await new Promise((ok, no) => {
      const s = document.createElement("script");
      s.src = PYODIDE_JS; s.integrity = PYODIDE_SRI; s.crossOrigin = "anonymous"; s.onload = ok; s.onerror = () => no(new Error("pyodide.js"));
      document.head.append(s);
    });
    const py = await self.loadPyodide({ indexURL: `https://cdn.jsdelivr.net/pyodide/v${PYODIDE}/full/` });
    await py.loadPackage("sqlite3");
    const names = await (await fetch("../wheels/manifest.json")).json();
    for (const n of names) py.unpackArchive(await (await fetch("../wheels/" + n)).arrayBuffer(), "wheel");
    py.runPython(await (await fetch("engine.py")).text());
    runPy = py.globals.get("attempt");
    $("run").disabled = false;
    self.__ready = true;
    setStatus(t("ready"), false);
  } catch (e) { setStatus(t("failed") + e.message, false); $("prog").hidden = true; }
}

async function init() {
  $("lang").addEventListener("click", () => { lang = lang === "en" ? "es" : "en"; applyLang(); if ($("win").hidden === false) showWinAgain(); });
  $("run").addEventListener("click", run);
  $("sql").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run(); });
  applyLang();
  try { levels = hooks.levels = await (await fetch("levels.json")).json(); } catch (e) { setStatus(t("failed") + e.message, false); return; }
  sharedLevel = readFragment();
  if (sharedLevel >= 0) current = sharedLevel;
  applyLang();
  self.__levelsReady = true;
  requestAnimationFrame(() => setTimeout(loadEngine, 0));
}

// Redraw the win panel after a language change (the level stays solved).
function showWinAgain() { const l = levels[current]; if (solved.has(l.id)) showWin(l); }

init();
