// Measures how much each product actually changes the canvas, solo at full strength.
// A product near 0% is a no-op bug.   node diag.mjs
import { chromium } from "playwright";

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
page.on("pageerror", e => console.error("pageerror:", e.message));

await page.goto("http://127.0.0.1:8777/index.html?photo=/fixtures/face1.jpg");
await page.waitForFunction(
  () => /\d+ face/.test(document.getElementById("msg").textContent), null, { timeout: 60000 });
// the hair segmenter loads in the background; masked products look different once it lands
await page.waitForFunction(() => document.body.dataset.mask === "ready", null, { timeout: 60000 });

const names = await page.$$eval("#panel .p label", els => els.map(e => e.textContent));

// baseline = overall strength at 0 (bare face, grade still applied)
await page.fill("#amt", "0");
await page.waitForTimeout(800);
await page.evaluate(() => {
  const c = document.getElementById("c");
  window.__base = c.getContext("2d").getImageData(0, 0, c.width, c.height).data.slice();
});

const diff = () => page.evaluate(() => {
  const c = document.getElementById("c");
  const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
  let n = 0, worst = 0;
  for (let i = 0; i < d.length; i += 4) {
    const e = Math.abs(d[i] - window.__base[i]) + Math.abs(d[i+1] - window.__base[i+1])
            + Math.abs(d[i+2] - window.__base[i+2]);
    if (e > 8) n++;
    if (e > worst) worst = e;
  }
  return { pct: +(100 * n / (d.length / 4)).toFixed(2), worst };
});

await page.fill("#amt", "100");
const noops = [];
for (let i = 0; i < names.length; i++) {
  await page.$$eval("#panel .p input[type=checkbox]", (els, k) =>
    els.forEach((e, j) => { if (e.checked !== (j === k)) e.click(); }), i);
  await page.$$eval("#panel .p input[type=range]", (els, k) => {
    els[k].value = 100; els[k].dispatchEvent(new Event("input"));
  }, i);
  await page.waitForTimeout(700);
  const { pct, worst } = await diff();
  console.log(`${names[i].padEnd(12)} changed ${String(pct).padStart(6)}% of pixels, max Δ ${worst}`);
  if (pct === 0) noops.push(names[i]);
}

await browser.close();
if (noops.length) { console.error(`\nno-op products: ${noops.join(", ")}`); process.exit(1); }
