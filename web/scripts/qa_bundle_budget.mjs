#!/usr/bin/env node
// P5.18 performance budget guard. Run after `npm run build`:
//   node scripts/qa_bundle_budget.mjs
import { gzipSync } from "node:zlib";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const dist = new URL("../dist/", import.meta.url).pathname;
const assetsDir = join(dist, "assets");
const assets = readdirSync(assetsDir);
let totalJsGzip = 0;
let totalCssGzip = 0;
let largestJs = { name: "", gzip: 0 };
const failures = [];

for (const name of assets) {
  const file = join(assetsDir, name);
  if (!statSync(file).isFile()) continue;
  const gzip = gzipSync(readFileSync(file)).length;
  if (name.endsWith(".js")) {
    totalJsGzip += gzip;
    if (gzip > largestJs.gzip) largestJs = { name, gzip };
  } else if (name.endsWith(".css")) {
    totalCssGzip += gzip;
  }
}

const BUDGET = {
  jsGzipTotal: 250 * 1024,
  cssGzipTotal: 50 * 1024,
  largestJsGzip: 160 * 1024,
  entryHtmlBytes: 8 * 1024,
};

if (totalJsGzip > BUDGET.jsGzipTotal) {
  failures.push(`JS gzip total ${totalJsGzip} exceeds ${BUDGET.jsGzipTotal}`);
}
if (totalCssGzip > BUDGET.cssGzipTotal) {
  failures.push(`CSS gzip total ${totalCssGzip} exceeds ${BUDGET.cssGzipTotal}`);
}
if (largestJs.gzip > BUDGET.largestJsGzip) {
  failures.push(`${largestJs.name} gzip ${largestJs.gzip} exceeds ${BUDGET.largestJsGzip}`);
}
for (const entry of ["enterprise-app.html", "enterprise-review.html"]) {
  const size = statSync(join(dist, entry)).size;
  if (size > BUDGET.entryHtmlBytes) {
    failures.push(`${entry} ${size} bytes exceeds ${BUDGET.entryHtmlBytes}`);
  }
}

console.log(
  JSON.stringify(
    {
      jsGzipTotalBytes: totalJsGzip,
      cssGzipTotalBytes: totalCssGzip,
      largestJs,
      budgets: BUDGET,
      status: failures.length === 0 ? "ok" : "failed",
      failures,
    },
    null,
    2,
  ),
);
if (failures.length > 0) process.exit(1);
