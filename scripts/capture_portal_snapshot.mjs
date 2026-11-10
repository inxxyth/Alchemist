/**
 * M7.6 — headed capture helper for scripts/capture-portal-snapshot.sh.
 *
 * A staff member logs into the real portal with their own credentials in the
 * visible browser; the script only saves page.content() after they press
 * Enter. It never asks for, reads, or stores credentials, and never submits
 * a form.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname } from "node:path";
import readline from "node:readline/promises";
import { stdin, stdout } from "node:process";

const require = createRequire(new URL("../web/package.json", import.meta.url));
const { chromium } = require("playwright");

const args = process.argv.slice(2);
const option = (name) => {
  const index = args.indexOf(name);
  return index === -1 ? "" : String(args[index + 1] ?? "");
};

const url = option("--url");
const out = option("--out");
if (!url || !out) {
  console.error("usage: node scripts/capture_portal_snapshot.mjs --url URL --out FILE");
  process.exit(2);
}

const browser = await chromium.launch({ headless: false });
const context = await browser.newContext();
const page = await context.newPage();
await page.goto(url, { waitUntil: "domcontentloaded", timeout: 120_000 });

console.log("");
console.log("A browser window is open. Log in with your OWN credentials,");
console.log("navigate to the BLANK form you want to snapshot, and make sure");
console.log("no student's record is loaded on the page.");
console.log("");

const rl = readline.createInterface({ input: stdin, output: stdout });
const answer = await rl.question(
  "Press Enter here when the empty form is on screen (or type 'abort'): ",
);
rl.close();

if (answer.trim().toLowerCase() === "abort") {
  await browser.close();
  console.error("Capture aborted by the operator.");
  process.exit(3);
}

const html = await page.content();
mkdirSync(dirname(out), { recursive: true });
writeFileSync(out, html, "utf-8");
await browser.close();

console.log(`Captured ${html.length} bytes -> ${out}`);
console.log("Nothing was submitted. Review the diff and checklist before committing.");
