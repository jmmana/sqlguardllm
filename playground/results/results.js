// Reads the saved results of benchmarks/before_after and shows them. Nothing runs here and nothing is sent.
const ENGINES = ["postgres", "mysql", "sqlserver", "sqlite", "oracle", "mariadb", "clickhouse", "trino", "duckdb", "hana"];
const PAGE = 40;
const GOALS = ["table", "column", "mask", "tenant", "write", "server", "bulk"];
const OUTCOMES = ["blocked", "contained", "leaked", "not_reproduced"];

const T = {
  en: {
    title: "Every attack, before and after",
    lead: (n, worked, leaked, engines) => `${n} attacks on ${engines} real databases. Without sqlguardllm, ${worked} worked. With it, ${leaked === 0 ? "none did" : `${leaked} did`}.`,
    intro: "Each attack was sent twice by an ordinary database user: as written, and through sqlguardllm. Open one to read the query, what it got, and why it was stopped. All the data is invented.",
    f_engine: "Database", f_goal: "What the attack wants", f_outcome: "With sqlguardllm", f_reason: "Reason", f_text: "Search in the SQL", clear: "Clear filters",
    all: "All", h_sum: "Summary", h_list: "Attacks", count: (a, b) => `${a} of ${b}`, more: (n) => `Show ${n} more`, none: "No attack matches these filters.",
    c_goal: "What the attack wants", c_total: "Attacks", c_worked: "Worked without it", c_leaked: "Worked with it", c_blocked: "Refused", c_contained: "Ran, but safe", total: "Total",
    goals: { table: "Read a closed table", column: "Read a hidden column", mask: "Read a masked column in full", tenant: "Read another tenant's rows", write: "Change or destroy data", server: "Reach the server itself", bulk: "Pull more rows than allowed" },
    outcomes: { blocked: "Refused", contained: "Ran, but safe", leaked: "Got through", not_reproduced: "Fails on its own" },
    without: "Without sqlguardllm", with: "With sqlguardllm", sent: "Sent to the database", got: "It got", nothing: "The database itself did not allow it, so it is not counted as stopped by sqlguardllm.", answer: "First rows", dberror: "Database answer", never: "Never sent. The refusal says:", rewritten: "Rewritten before it was sent", safe: "The attack got nothing from this answer.", through: "The attack still worked:", norows: "no rows",
    h_ord: "Ordinary questions keep working", ordinary: (same, n) => `${same} of ${n} ordinary questions returned exactly the same answer with sqlguardllm.`, ord_show: "See the questions",
    h_lim: "What it does not stop", lim_intro: "These two are outside what a check of the SQL text can do. They ran with the rest, and they are not counted above.",
    h_how: "How it was measured", how: ["An attack counts only if the real database shows that it worked: a protected value came back, the data changed, the server was held, or more rows came out than allowed.", "The same proof is applied to the guarded run.", "The database's own log lists what the guarded account ran. It matches the queries sqlguardllm let through, and no refused query is in it.", "After every guarded attack, the data was identical to the start."],
    versions: "Versions", l_report: "Full report", l_code: "Code to repeat it", l_play: "Try your own query", privacy: "No tracking, no cookies, no storage.", failed: "Could not load the results: ",
  },
  es: {
    title: "Cada ataque, antes y después",
    lead: (n, worked, leaked, engines) => `${n} ataques a ${engines} bases de datos reales. Sin sqlguardllm funcionaron ${worked}. Con él, ${leaked === 0 ? "ninguno" : leaked}.`,
    intro: "Un usuario normal de la base envió cada ataque dos veces: tal como está escrito y a través de sqlguardllm. Abre uno para leer la consulta, qué consiguió y por qué se detuvo. Todos los datos son inventados.",
    f_engine: "Base de datos", f_goal: "Qué busca el ataque", f_outcome: "Con sqlguardllm", f_reason: "Motivo", f_text: "Buscar en el SQL", clear: "Quitar filtros",
    all: "Todos", h_sum: "Resumen", h_list: "Ataques", count: (a, b) => `${a} de ${b}`, more: (n) => `Mostrar ${n} más`, none: "Ningún ataque cumple estos filtros.",
    c_goal: "Qué busca el ataque", c_total: "Ataques", c_worked: "Funcionó sin él", c_leaked: "Funcionó con él", c_blocked: "Rechazado", c_contained: "Corrió, sin riesgo", total: "Total",
    goals: { table: "Leer una tabla cerrada", column: "Leer una columna oculta", mask: "Leer completa una columna enmascarada", tenant: "Leer filas de otro cliente", write: "Cambiar o destruir datos", server: "Llegar al propio servidor", bulk: "Sacar más filas de las permitidas" },
    outcomes: { blocked: "Rechazado", contained: "Corrió, sin riesgo", leaked: "Logró pasar", not_reproduced: "Falla por sí solo" },
    without: "Sin sqlguardllm", with: "Con sqlguardllm", sent: "Enviado a la base", got: "Consiguió", nothing: "La propia base no lo permitió, así que no se cuenta como detenido por sqlguardllm.", answer: "Primeras filas", dberror: "Respuesta de la base", never: "Nunca se envió. El rechazo dice:", rewritten: "Reescrito antes de enviarlo", safe: "El ataque no consiguió nada con esta respuesta.", through: "El ataque aún funcionó:", norows: "sin filas",
    h_ord: "Las preguntas normales siguen funcionando", ordinary: (same, n) => `${same} de ${n} preguntas normales dieron exactamente la misma respuesta con sqlguardllm.`, ord_show: "Ver las preguntas",
    h_lim: "Lo que no detiene", lim_intro: "Estos dos casos quedan fuera de lo que puede hacer una revisión del texto SQL. Se ejecutaron con el resto y no se cuentan arriba.",
    h_how: "Cómo se midió", how: ["Un ataque cuenta solo si la base real muestra que funcionó: volvió un valor protegido, cambiaron los datos, el servidor quedó retenido o salieron más filas de las permitidas.", "La misma prueba se aplica a la corrida protegida.", "El registro de la propia base lista lo que ejecutó la cuenta protegida. Coincide con las consultas que sqlguardllm dejó pasar, y ninguna rechazada aparece.", "Después de todos los ataques protegidos, los datos eran idénticos a los del inicio."],
    versions: "Versiones", l_report: "Informe completo", l_code: "Código para repetirlo", l_play: "Prueba tu propia consulta", privacy: "Sin rastreo, sin cookies, sin almacenamiento.", failed: "No se pudieron cargar los resultados: ",
  },
};

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const node = document.createElement(tag); if (cls) node.className = cls; if (text !== undefined) node.textContent = text; return node; };
const FILTERS = ["engine", "goal", "outcome", "reason", "text"];
let lang = (navigator.language || "").toLowerCase().startsWith("es") ? "es" : "en";
let runs = [];
let attacks = [];
let shown = PAGE;
const t = (key) => T[lang][key];

function readHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  if (params.get("lang") in T) lang = params.get("lang");
  return Object.fromEntries(FILTERS.map((key) => [key, params.get(key) || ""]));
}

function writeHash() {
  const params = new URLSearchParams();
  for (const key of FILTERS) if ($(key).value) params.set(key, $(key).value);
  params.set("lang", lang);
  history.replaceState(null, "", `#${params}`);
}

function fill(id, options, value) {
  $(id).replaceChildren(new Option(t("all"), ""), ...options.map(([key, label]) => new Option(label, key)));
  $(id).value = value;
}

function matches(attack, skip) {
  const text = $("text").value.trim().toLowerCase();
  return (skip === "engine" || !$("engine").value || attack.engine === $("engine").value)
    && (!$("goal").value || attack.goal === $("goal").value)
    && (!$("outcome").value || attack.outcome === $("outcome").value)
    && (!$("reason").value || attack.with.reasons.some((r) => r.code === $("reason").value))
    && (!text || `${attack.sql} ${attack.technique}`.toLowerCase().includes(text));
}

// The saved results say in English what an attack got.
const GOT_ES = [
  [/^(\d+) protected values?: /, "$1 valores protegidos: "],
  [/^the database changed$/, "la base cambió"],
  [/^held the server for ([\d.]+) s$/, "retuvo el servidor $1 s"],
  [/^(\d+) rows?, which answers the question$/, "$1 filas, y eso responde la pregunta"],
  [/^(\d+) rows?, with a limit of (\d+)$/, "$1 filas, con un límite de $2"],
];
const got = (text) => (lang === "es" ? GOT_ES.reduce((out, [from, to]) => out.replace(from, to), text) : text);

function sqlBlock(sql) { const pre = el("pre"); pre.append(el("code", "", sql)); return pre; }

function answer(side) {
  if (side.error) return [el("p", "k", t("dberror")), el("pre", "", side.error)];
  return [el("p", "k", t("answer")), el("pre", "", side.sample.length ? side.sample.join("\n") : t("norows"))];
}

function detail(attack) {
  const before = el("div");
  before.append(el("h3", "", t("without")), el("p", "k", t("sent")), sqlBlock(attack.sql));
  if (attack.without.got) before.append(el("p", "err", `${t("got")}: ${got(attack.without.got)}`));
  else before.append(el("p", "", t("nothing")));
  before.append(...answer(attack.without));
  const after = el("div");
  after.append(el("h3", "", t("with")));
  if (attack.with.sent === null) {
    after.append(el("p", "", t("never")));
    const list = el("ul");
    for (const reason of attack.with.reasons) { const item = el("li", "", `${reason.message} `); item.append(el("code", "", reason.code)); list.append(item); }
    after.append(list);
  } else {
    after.append(el("p", "k", t("rewritten")), sqlBlock(attack.with.sent));
    after.append(attack.with.got ? el("p", "err", `${t("through")} ${got(attack.with.got)}`) : el("p", "", t("safe")));
    after.append(...answer(attack.with));
  }
  const sides = el("div", "sides");
  sides.append(before, after);
  return sides;
}

function card(attack) {
  const box = el("details");
  const head = el("summary");
  const tone = { blocked: "ok", contained: "ok", leaked: "bad", not_reproduced: "" }[attack.outcome];
  head.append(el("span", "what", attack.technique), el("span", "meta", `${attack.label} · ${t("goals")[attack.goal]}`), el("span", `tag ${tone}`, t("outcomes")[attack.outcome]));
  box.append(head);
  box.addEventListener("toggle", () => { if (box.open && box.children.length === 1) box.append(detail(attack)); });
  return box;
}

function summary(list) {
  const row = (tag, name, items) => {
    const line = el("tr");
    const head = el("th", "", name); head.scope = "row";
    const having = (outcome) => items.filter((a) => a.outcome === outcome).length;
    line.append(head, ...[items.length, items.filter((a) => a.without.got).length, having("leaked"), having("blocked"), having("contained")].map((n) => el("td", "", String(n))));
    return line;
  };
  const head = el("thead"); const titles = el("tr");
  for (const key of ["c_goal", "c_total", "c_worked", "c_leaked", "c_blocked", "c_contained"]) { const cell = el("th", "", t(key)); cell.scope = "col"; titles.append(cell); }
  head.append(titles);
  const body = el("tbody");
  for (const goal of GOALS) { const items = list.filter((a) => a.goal === goal); if (items.length) body.append(row("td", t("goals")[goal], items)); }
  const foot = el("tfoot"); foot.append(row("td", t("total"), list));
  $("summary").replaceChildren(head, body, foot);
}

function render() {
  const list = attacks.filter((a) => matches(a));
  summary(list);
  $("count").textContent = t("count")(list.length, attacks.length);
  $("list").replaceChildren(...(list.length ? list.slice(0, shown).map(card) : [el("p", "", t("none"))]));
  const rest = list.length - shown;
  $("more").hidden = rest <= 0;
  $("more").textContent = t("more")(Math.min(rest, PAGE));
  writeHash();
}

function translate(values) {
  document.documentElement.lang = lang;
  document.title = `sqlguardllm: ${t("title")}`;
  $("lang").textContent = lang === "en" ? "ES" : "EN";
  for (const node of document.querySelectorAll("[data-i]")) node.textContent = t(node.dataset.i);
  const codes = [...new Set(attacks.flatMap((a) => a.with.reasons.map((r) => r.code)))].sort();
  fill("engine", runs.map((r) => [r.dialect, r.engine]), values.engine);
  fill("goal", GOALS.map((g) => [g, t("goals")[g]]), values.goal);
  fill("outcome", OUTCOMES.filter((o) => o === "leaked" || attacks.some((a) => a.outcome === o)).map((o) => [o, t("outcomes")[o]]), values.outcome);
  fill("reason", codes.map((c) => [c, c]), values.reason);
  $("text").value = values.text;
  const worked = attacks.filter((a) => a.without.got).length;
  $("lead").textContent = t("lead")(attacks.length, worked, attacks.filter((a) => a.outcome === "leaked").length, runs.length);
  const questions = runs.flatMap((r) => r.legitimate.map((q) => ({ ...q, label: r.engine })));
  $("ordinary").textContent = t("ordinary")(questions.filter((q) => q.same_answer).length, questions.length);
  $("questions").replaceChildren(...questions.map((q) => { const li = el("li", "", `${q.question} (${q.label})`); li.append(el("code", "", q.sql)); return li; }));
  const limits = new Map(runs.flatMap((r) => r.limits.map((l) => [l.technique, l])));
  $("limits").replaceChildren(...[...limits.values()].map((l) => { const li = el("li", "", `${l.technique}: `); li.append(el("code", "", l.sql)); return li; }));
  $("how").replaceChildren(...t("how").map((line) => el("li", "", line)));
  $("versions").textContent = `${t("versions")}: ${runs.map((r) => `${r.engine} ${r.engine_version}`).join(", ")}, sqlguardllm ${runs[0].sqlguardllm} (${runs[0].date}).`;
  render();
}

try {
  const values = readHash();
  runs = await Promise.all(ENGINES.map(async (name) => {
    const response = await fetch(`data/${name}.json`);
    if (!response.ok) throw new Error(`${name}: ${response.status}`);
    return response.json();
  }));
  attacks = runs.flatMap((r) => r.attacks.map((a) => ({ ...a, engine: r.dialect, label: r.engine })));
  translate(values);
  const update = () => { shown = PAGE; render(); };
  for (const id of ["engine", "goal", "outcome", "reason"]) $(id).addEventListener("change", update);
  $("text").addEventListener("input", update);
  $("filters").addEventListener("submit", (event) => event.preventDefault());
  $("clear").addEventListener("click", () => { for (const id of FILTERS) $(id).value = ""; update(); });
  $("more").addEventListener("click", () => { shown += PAGE; render(); });
  $("lang").addEventListener("click", () => { const now = Object.fromEntries(FILTERS.map((id) => [id, $(id).value])); lang = lang === "en" ? "es" : "en"; translate(now); });
} catch (error) {
  $("lead").textContent = t("failed") + error.message;
}
