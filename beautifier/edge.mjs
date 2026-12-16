// How hard is the skin/base edge? Renders skin alone, diffs it against the bare face,
// and reports the largest jump in that difference between neighbouring pixels. A hard
// clip jumps by the full effect in one pixel; a feathered edge spreads it out.
//   node edge.mjs        (FACE=face2 for the 3/4 view, where the edge shows)
import { chromium } from "playwright";

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
page.on("pageerror", (e) => { console.error("pageerror:", e.message); process.exit(1); });

await page.goto(`http://127.0.0.1:8777/index.html?photo=/fixtures/${process.env.FACE || "face2"}.jpg`);
await page.waitForFunction(
  () => /\d+ face/.test(document.getElementById("msg").textContent), null, { timeout: 60000 });
// the hair segmenter loads in the background; masked products look different once it lands
await page.waitForFunction(() => document.body.dataset.mask === "ready", null, { timeout: 60000 });

const grab = () => page.evaluate(() => {
  const c = document.getElementById("c");
  return Array.from(c.getContext("2d").getImageData(0, 0, c.width, c.height).data);
});
const size = await page.evaluate(() => [document.getElementById("c").width,
  document.getElementById("c").height]);

// skin alone, at full strength
await page.$$eval("#panel .p input[type=checkbox]", (els) =>
  els.forEach((e, j) => { if (e.checked !== (j === 0)) e.click(); }));
await page.$$eval("#panel .p input[type=range]", (els) => {
  els[0].value = 100; els[0].dispatchEvent(new Event("input"));
});
await page.fill("#amt", "0");
await page.waitForTimeout(800);
const bare = await grab();
await page.fill("#amt", "100");
await page.waitForTimeout(800);
const made = await grab();
await browser.close();

const [w, h] = size;
const delta = new Float32Array(w * h);
for (let i = 0; i < w * h; i++) {
  delta[i] = Math.abs(made[i * 4] - bare[i * 4]) + Math.abs(made[i * 4 + 1] - bare[i * 4 + 1])
    + Math.abs(made[i * 4 + 2] - bare[i * 4 + 2]);
}

// 99.9th percentile of the neighbour-to-neighbour jump, so one noisy pixel cannot decide it
const jumps = [];
for (let y = 0; y < h; y++) {
  for (let x = 1; x < w; x++) jumps.push(Math.abs(delta[y * w + x] - delta[y * w + x - 1]));
}
jumps.sort((a, b) => a - b);
const p999 = jumps[Math.floor(jumps.length * 0.999)];
const peak = delta.reduce((m, v) => (v > m ? v : m), 0);
console.log(`skin edge: p99.9 neighbour jump ${p999.toFixed(1)} of peak effect ${peak.toFixed(0)}`);
