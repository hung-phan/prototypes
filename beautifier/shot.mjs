// Renders index.html against a still face and saves the canvas, so makeup
// placement can be eyeballed without a camera.  node shot.mjs [style...]
import { chromium } from "playwright";
import { writeFileSync } from "fs";

const BASE = "http://127.0.0.1:8777";
const styles = process.argv.slice(2).length ? process.argv.slice(2) : ["natural"];
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });

const errors = [];
page.on("pageerror", e => errors.push(`pageerror: ${e.message}`));
// MediaPipe logs its own INFO lines through console.error; those are not failures
page.on("console", m => m.type() === "error" && !m.text().startsWith("INFO:")
  && errors.push(`console: ${m.text()}`));

// anything fetched off loopback; with EXPECT_LOCAL=1 one such request fails the run
const offbox = [];
page.on("request", r => { if (!r.url().startsWith(BASE) && !r.url().startsWith("data:"))
  offbox.push(r.url()); });

const FACE = process.env.FACE || "face1";
const CDN = process.env.CDN ? "&cdn" : "";
await page.goto(`${BASE}/index.html?photo=/fixtures/${FACE}.jpg${CDN}`);
await page.waitForFunction(
  () => /\d+ face/.test(document.getElementById("msg").textContent), null, { timeout: 60000 });
console.log("status:", await page.textContent("#msg"));

for (const s of styles) {
  await page.getByRole("button", { name: s, exact: true }).click();
  // every style's skin uses the 16MB hair segmenter now; wait it out once, so each
  // render below is the masked one a user sees rather than the first unmasked frame
  if (s === styles[0]) await page.waitForTimeout(15000);
  await page.waitForTimeout(1500);               // let the landmark smoothing settle
  const png = await page.evaluate(() => {
    const c = document.getElementById("c");
    return c.toDataURL("image/png").slice("data:image/png;base64,".length);
  });
  writeFileSync(`out-${FACE}-${s}.png`, Buffer.from(png, "base64"));
  console.log(`out-${FACE}-${s}.png`, await page.textContent("#msg"));
}

await browser.close();
console.log(`requests off loopback: ${offbox.length}`);
if (process.env.EXPECT_LOCAL && offbox.length)
  errors.push(`expected no requests off loopback, got:\n  ${offbox.join("\n  ")}`);
if (errors.length) { console.error("\nERRORS:\n" + errors.join("\n")); process.exit(1); }
console.log("no page errors");
