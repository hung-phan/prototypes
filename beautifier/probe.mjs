// Paints one product solo in vivid green so its covered region is obvious.
//   node probe.mjs [productIndex]   0 = skin/base
import { chromium } from "playwright";
import { writeFileSync } from "fs";

const idx = +(process.argv[2] ?? 0);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
page.on("pageerror", e => console.error("pageerror:", e.message));

await page.goto(`http://127.0.0.1:8777/index.html?photo=/fixtures/${process.env.FACE || "face1"}.jpg`);
await page.waitForFunction(
  () => /\d+ face/.test(document.getElementById("msg").textContent), null, { timeout: 60000 });
// the hair segmenter loads in the background; masked products look different once it lands
await page.waitForFunction(() => document.body.dataset.mask === "ready", null, { timeout: 60000 });

const name = await page.$$eval("#panel .p label", (e, i) => e[i].textContent, idx);
await page.$$eval("#panel .p input[type=checkbox]", (els, k) =>
  els.forEach((e, j) => { if (e.checked !== (j === k)) e.click(); }), idx);
await page.$$eval("#panel .p input[type=color]", (els, k) => {
  els[k].value = "#00ff00"; els[k].dispatchEvent(new Event("input"));
}, idx);
await page.$$eval("#panel .p input[type=range]", (els, k) => {
  els[k].value = 100; els[k].dispatchEvent(new Event("input"));
}, idx);
await page.waitForTimeout(1200);

const png = await page.evaluate(() => document.getElementById("c")
  .toDataURL("image/png").slice("data:image/png;base64,".length));
writeFileSync(`probe-${idx}.png`, Buffer.from(png, "base64"));
console.log(`probe-${idx}.png  (${name})`);
await browser.close();
