// Headless test for the results explorer (playground/results). It reads the same saved results as the page.
// Set PLAYGROUND_URL to test a deployed copy; set SHOTS to a folder to save screenshots.
import { chromium } from "playwright";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readdir, readFile } from "node:fs/promises";
import { extname, join, normalize, sep } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json" };

let server = null;
let base = process.env.PLAYGROUND_URL;
if (!base) {
  server = createServer(async (req, res) => {
    let path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname)).replace(/^[/\\]+/, "");
    if (!path || path.endsWith(sep)) path += "index.html";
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
const PAGE = `${base}results/`;

const files = (await readdir(join(ROOT, "results", "data"))).filter((name) => name.endsWith(".json")); // every saved database has to be in the page
const runs = await Promise.all(files.map(async (name) => JSON.parse(await readFile(join(ROOT, "results", "data", name), "utf8"))));
const attacks = runs.flatMap((r) => r.attacks);
const worked = attacks.filter((a) => a.without.got).length;

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ locale: "en-US", viewport: { width: 1200, height: 900 } });
  const problems = [];
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => { if (message.type() === "error" && !message.text().includes("favicon")) problems.push(message.text()); });
  await page.goto(PAGE);
  await page.waitForSelector("#list details");
  const lead = await page.textContent("#lead");
  assert.ok(lead.includes(`${attacks.length} attacks`) && lead.includes(`${worked} worked`), lead);
  assert.deepEqual((await page.locator("#summary tfoot td").allTextContents()).slice(0, 2), [String(attacks.length), String(worked)]);
  assert.equal(await page.locator("#list details").count(), 40);
  await page.click("#more");
  assert.equal(await page.locator("#list details").count(), 80);

  // Filters narrow the list and the summary together, and the address keeps them.
  await page.selectOption("#engine", "mysql");
  await page.selectOption("#goal", "write");
  const writes = runs.find((r) => r.dialect === "mysql").attacks.filter((a) => a.goal === "write");
  assert.equal(await page.textContent("#count"), `${writes.length} of ${attacks.length}`);
  assert.equal(await page.locator("#summary tbody tr").count(), 1);
  assert.match(page.url(), /engine=mysql&goal=write/);

  // An open attack shows both sides; a refused one says it was never sent.
  const refused = writes.find((a) => a.outcome === "blocked");
  const card = page.locator("#list details", { hasText: refused.technique }).first();
  await card.locator("summary").click();
  await card.locator(".sides").waitFor();
  const text = await card.textContent();
  assert.ok(text.includes(refused.sql) && text.includes("Never sent") && text.includes(refused.with.reasons[0].code), text);
  if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, "filtered.png"), fullPage: true });

  // The address restores the filters, and the page works in Spanish.
  const copy = await browser.newPage({ viewport: { width: 390, height: 844 }, colorScheme: "dark" });
  await copy.goto(page.url().replace("lang=en", "lang=es"));
  await copy.waitForSelector("#list details");
  assert.equal(await copy.inputValue("#goal"), "write");
  assert.ok((await copy.textContent("#lead")).includes("bases de datos reales"));
  const wide = await copy.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `the page scrolls sideways by ${wide}px on a phone`);
  await copy.locator("#list summary").first().click();
  await copy.locator("#list .sides").waitFor();
  assert.ok((await copy.textContent("#list .sides")).includes("Consiguió: la base cambió"));
  if (process.env.SHOTS) await copy.screenshot({ path: join(process.env.SHOTS, "phone.png") });

  await page.click("#clear");
  assert.equal(await page.textContent("#count"), `${attacks.length} of ${attacks.length}`);
  await page.fill("#text", "no such text anywhere");
  assert.ok((await page.textContent("#list")).includes("No attack matches"));
  await page.fill("#text", "");
  if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, "top.png") });
  assert.deepEqual(problems, []);
  console.log(`results explorer: ok (${attacks.length} attacks)`);
} finally {
  await browser.close();
  server?.close();
}
