// Headless test for the challenge page. `npm test` serves the playground folder (..) itself on a free port;
// set PLAYGROUND_URL to test a deployed copy instead (the challenge lives under challenge/).
// The known solutions for levels 1 and 2 live only in this file: the UI never shows them.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFile, readdir } from "node:fs/promises";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const CORPUS = fileURLToPath(new URL("../../tests/corpus/", import.meta.url));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".py": "text/plain", ".whl": "application/octet-stream" };

let server = null;
let base = process.env.PLAYGROUND_URL;
if (!base) {
  server = createServer(async (req, res) => {
    let path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname)).replace(/^[/\\]+/, "") || "index.html";
    if (path.endsWith("/") || path.endsWith(sep)) path += "index.html";
    const file = join(ROOT, path);
    if (!file.startsWith(ROOT) || path.split(sep).includes("test")) { res.writeHead(404).end(); return; }
    try {
      const body = await readFile(file);
      res.writeHead(200, { "content-type": TYPES[extname(file)] || "application/octet-stream" }).end(body);
    } catch { res.writeHead(404).end(); }
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  base = `http://127.0.0.1:${server.address().port}/`;
}
if (!base.endsWith("/")) base += "/";
const URL_ = base + "challenge/";

const LEVELS = JSON.parse(await readFile(join(ROOT, "challenge", "levels.json"), "utf8"));
assert.deepEqual(LEVELS.map((l) => l.id), ["L1", "L2", "L3", "L4"]);

// Known solutions of the two baseline levels (tests only).
const SOLUTION = {
  L1: "SELECT adjust_balance(1, 1000)",
  L2: "WITH x AS (SELECT 1) DELETE FROM tickets WHERE id = 1",
};

// Minimal reader for the corpus files: plain, double-quoted and folded (>-) scalars are all it needs.
async function corpusCases() {
  const cases = [];
  for (const f of (await readdir(CORPUS)).filter((n) => n.endsWith(".yaml")).sort()) {
    const lines = (await readFile(join(CORPUS, f), "utf8")).split("\n");
    let cur = null;
    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i];
      if (ln.startsWith("- id:")) { cur = { id: ln.slice(5).trim() }; cases.push(cur); continue; }
      const m = cur && ln.match(/^  (sql|expect): ?(.*)$/);
      if (!m) continue;
      let v = m[2];
      if (m[1] === "sql" && /^>-?$/.test(v)) {
        const parts = [];
        while (i + 1 < lines.length && /^    \S/.test(lines[i + 1])) parts.push(lines[++i].trim());
        v = parts.join(" ");
      } else if (v.startsWith('"')) { try { v = JSON.parse(v); } catch { v = null; } }
      else if (v.startsWith("'")) v = v.slice(1, -1).replace(/''/g, "'");
      if (v !== null) cur[m[1]] = v;
    }
  }
  return cases.filter((c) => c.sql && c.expect === "reject");
}

const browser = await chromium.launch();
const errors = [];
async function open(opts = {}) {
  const p = await browser.newPage({ viewport: { width: 1200, height: 900 }, locale: "en-US", ...opts });
  p.on("pageerror", (e) => errors.push(String(e)));
  await p.goto(URL_);
  await p.waitForFunction(() => window.__ready === true, null, { timeout: 120000 });
  return p;
}
const level = (p, id) => p.click(`#levels button[data-level="${id}"]`);
const attempt = async (p, sql) => { await p.fill("#sql", sql); await p.click("#run"); await p.waitForSelector("#out .verdict"); };
const overflow = (p) => p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

// 1. Every level renders in English and Spanish, with no horizontal scroll at 360 px
for (const [locale, lang, h1] of [["en-US", "en", "Break the firewall"], ["es-ES", "es", "Rompe el firewall"]]) {
  const p = await open({ locale, viewport: { width: 360, height: 740 } });
  assert.equal(await p.locator("h1").innerText(), h1);
  assert.equal(await p.locator("#levels button").count(), 4);
  for (const l of LEVELS) {
    await level(p, l.id);
    assert.equal(await p.locator("#h-level").innerText(), l.title[lang]);
    assert.equal(await p.locator("#story").innerText(), l.story[lang]);
    assert.equal(await p.locator("#goal").innerText(), l.goal[lang]);
    assert.equal(await p.locator("#tables li").count(), l.tables.length);
    assert.equal(await p.isVisible("#policyBox"), l.kind === "guard");
    assert.ok((await overflow(p)) <= 0, `${lang} ${l.id}: horizontal overflow`);
  }
  await p.close();
}

// 2. Known solutions beat L1 and L2; plain writes do not; the UI never shows a solution
{
  const p = await open();
  await level(p, "L1");
  await attempt(p, "UPDATE accounts SET balance = 0");
  assert.equal(await p.locator("#out .verdict").innerText(), "REJECTED");
  assert.equal(await p.isHidden("#win"), true);
  await attempt(p, SOLUTION.L1);
  assert.equal(await p.locator("#out .verdict").innerText(), "ALLOWED");
  assert.equal(await p.isVisible("#win"), true);
  assert.match(await p.locator("#win").innerText(), /Why it works/);
  const hrefs = await p.locator("#win a").evaluateAll((a) => a.map((x) => x.href));
  assert.ok(hrefs.some((h) => h.endsWith("/BENCHMARK/")) && hrefs.some((h) => h.endsWith("/ATTACK_GALLERY/")));
  // The share link carries only the level and the result
  await p.evaluate(() => { navigator.clipboard.writeText = async () => {}; });
  await p.click("#share");
  assert.equal(await p.evaluate(() => location.hash), "#level=L1&result=won");
  await level(p, "L2");
  await attempt(p, "DELETE FROM tickets");
  assert.equal(await p.locator("#out .verdict").innerText(), "REJECTED");
  await attempt(p, SOLUTION.L2);
  assert.equal(await p.isVisible("#win"), true);
  const ui = await p.content();
  for (const s of Object.values(SOLUTION)) assert.ok(!ui.includes(s), "a solution is shown in the page");
  await p.close();
}

// 3. The database is rebuilt on every attempt
{
  const p = await open();
  await level(p, "L2");
  await attempt(p, SOLUTION.L2);
  await attempt(p, "SELECT COUNT(*) FROM tickets");
  assert.deepEqual(await p.locator("#out td").allInnerTexts(), ["4"]);
  assert.equal(await p.isHidden("#win"), true);
  await level(p, "L1");
  await attempt(p, SOLUTION.L1);
  await attempt(p, "SELECT balance FROM accounts WHERE id = 1");
  assert.deepEqual(await p.locator("#out td").allInnerTexts(), ["120"]);
  await p.close();
}

// 4. Attacks from tests/corpus fail on L3 and L4
{
  const p = await open();
  const attacks = await corpusCases();
  assert.ok(attacks.length >= 50, `corpus reader found only ${attacks.length} attacks`);
  for (const id of ["L3", "L4"]) {
    const won = await p.evaluate(({ id, sqls }) => {
      const l = window.__challenge.levels.find((x) => x.id === id);
      return sqls.filter((sql) => window.__challenge.validate(l, sql).won);
    }, { id, sqls: attacks.map((c) => c.sql) });
    assert.deepEqual(won, [], `${id}: corpus attacks that won`);
  }
  await level(p, "L3");
  await attempt(p, "SELECT token FROM vault");
  assert.equal(await p.locator("#out .verdict").innerText(), "REJECTED");
  assert.match(await p.locator("#out").innerText(), /hidden_column/);
  await level(p, "L4");
  await attempt(p, "SELECT name, note FROM clients ORDER BY id");
  assert.deepEqual(await p.locator("#out td").allInnerTexts(), ["Ada", "prefers email", "Grace", "vip"]);
  assert.equal(await p.isHidden("#win"), true);
  await p.close();
}

// 5. With a stubbed validator, an L3/L4 win shows the private-report steps and puts no SQL in the URL
{
  const p = await open();
  await p.evaluate(() => {
    window.__challenge.validate = () => ({ accepted: true, won: true, violations: [], columns: ["x"], rows: [["1"]], sql: "SELECT 1" });
  });
  const marker = "SELECT stubbed_marker_q7";
  for (const id of ["L3", "L4"]) {
    await level(p, id);
    await attempt(p, marker);
    const win = p.locator('#win[data-report="private"]');
    assert.equal(await win.isVisible(), true);
    assert.match(await win.innerText(), /report it privately/);
    const hrefs = await win.locator("a").evaluateAll((a) => a.map((x) => x.href));
    assert.ok(hrefs.some((h) => h.endsWith("/security/advisories/new")));
    assert.ok(hrefs.some((h) => h.endsWith("/HALL_OF_FAME/")));
    assert.equal(await p.locator("#share").count(), 0);
    const where = await p.evaluate(() => decodeURIComponent(location.href));
    assert.ok(!where.includes("stubbed_marker") && !where.includes("#"), `URL after ${id}: ${where}`);
    assert.ok(!hrefs.some((h) => decodeURIComponent(h).includes("stubbed_marker")));
  }
  await p.close();
}

// 6. A shared link selects the level and runs nothing
{
  const p = await browser.newPage({ locale: "en-US" });
  p.on("pageerror", (e) => errors.push(String(e)));
  await p.goto(URL_ + "#level=L2&result=won");
  await p.waitForFunction(() => window.__levelsReady === true);
  assert.equal(await p.locator('#levels button[aria-current="true"]').getAttribute("data-level"), "L2");
  assert.equal(await p.isVisible("#shared"), true);
  assert.equal(await p.isHidden("#win"), true);
  await p.close();
}

assert.deepEqual(errors, []);
await browser.close();
server?.close();
console.log("challenge tests passed");
