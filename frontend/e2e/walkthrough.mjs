// Records a captioned product walkthrough of a running Verity instance.
//
//   scripts\demo-api.cmd  +  scripts\demo-web.cmd   (empty system on :8000 / :3000)
//   node e2e/walkthrough.mjs <out-dir>               (frames + screenshots + timeline)
//   python ../scripts/encode_video.py <out-dir> public/walkthrough.webm
//
// Uses the installed Microsoft Edge (Playwright channel "msedge") and the DevTools screencast, so no extra
// browser or video tooling has to be downloaded. Everything happens through the real UI and API.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const here = path.dirname(fileURLToPath(import.meta.url));
const BASE = process.env.VERITY_WEB ?? "http://localhost:3000";
const OUT = path.resolve(process.argv[2] ?? "walkthrough-out");
const SHOTS = path.join(OUT, "shots");
const SAMPLES = path.resolve(here, "../../samples");
const W = 1440;
const H = 900;

fs.rmSync(OUT, { recursive: true, force: true });
fs.mkdirSync(path.join(OUT, "frames"), { recursive: true });
fs.mkdirSync(SHOTS, { recursive: true });

const browser = await chromium.launch({ channel: "msedge", headless: true });
const context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, colorScheme: "light" });
const page = await context.newPage();
page.setDefaultTimeout(30_000);

// ---- screencast -------------------------------------------------------------------------------------------------
const cdp = await context.newCDPSession(page);
const frames = [];
cdp.on("Page.screencastFrame", async (f) => {
  const file = `f${String(frames.length).padStart(5, "0")}.jpg`;
  fs.writeFileSync(path.join(OUT, "frames", file), Buffer.from(f.data, "base64"));
  frames.push({ file, t: f.metadata.timestamp });
  await cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }).catch(() => {});
});
await cdp.send("Page.startScreencast", { format: "jpeg", quality: 88, maxWidth: W, maxHeight: H, everyNthFrame: 1 });

const speeds = []; // [{t, speed}] - the encoder fast-forwards waiting periods
const now = () => Date.now() / 1000;
const speed = (s) => speeds.push({ t: now(), speed: s });
speed(1);

// ---- overlay helpers --------------------------------------------------------------------------------------------
let cursor = { x: W / 2, y: H / 2 };

async function caption(text, ms = 2600) {
  await page.evaluate((t) => {
    let el = document.getElementById("__wt_caption");
    if (!el) {
      el = document.createElement("div");
      el.id = "__wt_caption";
      Object.assign(el.style, {
        position: "fixed", left: "50%", bottom: "26px", transform: "translateX(-50%)", zIndex: "2147483647",
        background: "rgba(42, 38, 56, 0.93)", color: "#fff", font: "500 17px/1.45 'Segoe UI', system-ui, sans-serif",
        padding: "10px 20px", borderRadius: "10px", maxWidth: "78vw", textAlign: "center", pointerEvents: "none",
        boxShadow: "0 8px 28px rgba(42,38,56,.3)", transition: "opacity .25s",
      });
      document.body.appendChild(el);
    }
    el.style.opacity = t ? "1" : "0";
    if (t) el.textContent = t;
  }, text);
  if (ms) await page.waitForTimeout(ms);
}

async function point(loc) {
  await loc.scrollIntoViewIfNeeded().catch(() => {});
  const b = await loc.boundingBox();
  if (!b) return;
  const to = { x: b.x + Math.min(b.width / 2, 120), y: b.y + b.height / 2 };
  await page.evaluate(([from, to]) => {
    let c = document.getElementById("__wt_cursor");
    if (!c) {
      c = document.createElement("div");
      c.id = "__wt_cursor";
      Object.assign(c.style, {
        position: "fixed", width: "22px", height: "22px", marginLeft: "-11px", marginTop: "-11px", borderRadius: "50%",
        background: "rgba(222, 108, 77, 0.28)", border: "2px solid rgba(222, 108, 77, 0.95)", zIndex: "2147483646",
        pointerEvents: "none",
      });
      document.body.appendChild(c);
      c.style.left = `${from.x}px`;
      c.style.top = `${from.y}px`;
      void c.offsetWidth;
    }
    c.style.transition = "left .5s ease, top .5s ease";
    c.style.left = `${to.x}px`;
    c.style.top = `${to.y}px`;
  }, [cursor, to]);
  cursor = to;
  await page.waitForTimeout(600);
}

async function click(loc) {
  await point(loc);
  await loc.click();
}

async function type(loc, text) {
  await point(loc);
  await loc.click();
  await loc.pressSequentially(text, { delay: 45 });
}

async function shot(name) {
  await caption("", 0);
  await page.evaluate(() => document.getElementById("__wt_cursor")?.remove());
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
}

async function step(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    console.log(`ok    ${name} (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
  } catch (err) {
    console.log(`FAIL  ${name}: ${String(err).split("\n")[0]}`);
    await page.screenshot({ path: path.join(SHOTS, `fail-${name}.png`) }).catch(() => {});
  }
}

async function openDocument(name) {
  await page.goto(`${BASE}/documents`);
  await caption("", 0);
  const link = page.getByRole("link", { name, exact: false }).first();
  await click(link);
  await page.waitForURL(/\/documents\/[0-9a-f-]{36}/);
  await page.waitForLoadState("networkidle");
}

// ---- the walkthrough -------------------------------------------------------------------------------------------
await step("sign in", async () => {
  await page.goto(`${BASE}/login`);
  await caption("Verity: financial documents in, verified and searchable records out.", 3200);
  await type(page.locator('input[type="email"]'), "reviewer@verity.local");
  await type(page.locator('input[type="password"]'), "Review!2024");
  await click(page.getByRole("button", { name: "Sign in" }));
  await page.waitForURL((u) => !u.pathname.startsWith("/login"));
  await caption("Signed in as a reviewer. The system is empty; let's give it a realistic mixed batch.", 3000);
});

const files = fs.readdirSync(SAMPLES).filter((f) => !f.endsWith(".md")).map((f) => path.join(SAMPLES, f));

await step("upload", async () => {
  await page.goto(`${BASE}/upload`);
  await caption(`${files.length} files in one go: digital PDFs, scans, a phone photo, a fax, Excel, CSV, and some broken files.`, 1500);
  await page.locator('input[type="file"]').setInputFiles(files);
  await page.waitForTimeout(1800);
  await click(page.getByRole("button", { name: /^Upload \d+ files?/ }));
  await caption("Uploads return immediately. Each file is a job in a durable queue; workers do OCR, extraction, validation and indexing.", 3500);
  await shot("upload-processing");
  speed(5);
  await caption("Processing… (fast-forwarded 5×)", 0);
  await page.getByText(new RegExp(`${files.length} of ${files.length} finished`)).waitFor({ timeout: 240_000 });
  speed(1);
  await caption("Done. Every file has a status: completed, needs review, or failed with a reason.", 3200);
});

await step("documents", async () => {
  await page.goto(`${BASE}/documents`);
  await caption("Broken files don't stop the batch: the truncated and password-protected PDFs fail with a clear explanation.", 4200);
  await shot("documents");
});

await step("wrong total", async () => {
  await openDocument("100_classic_wrong_total.pdf");
  await caption("A planted arithmetic error. Every value is linked to the exact spot on the page it was read from.", 4200);
  await shot("review-wrong-total");
  const fix = page.getByRole("button", { name: /^Set total to/ }).first();
  await point(fix);
  await caption("Subtotal + tax ≠ total. Verity computes the expected value and offers it as a one-click fix.", 3200);
  await fix.click();
  await click(page.getByRole("button", { name: "Save", exact: true }));
  await caption("Saving re-runs every check: the record is valid now, and the change is in the audit trail.", 3600);
  await click(page.getByRole("button", { name: "Approve", exact: true }));
  await page.waitForTimeout(1200);
  await click(page.getByRole("tab", { name: /History/ }));
  await caption("History: every pipeline stage with its duration, and every correction with who, when, old → new.", 4200);
});

await step("ledger cross-check", async () => {
  await openDocument("116_ap_ledger.xlsx");
  await caption("An accounts-payable ledger in Excel (2 sheets). Every row becomes a record that points to its cell.", 3800);
  const row = page.getByText("INV77920").first();
  await click(row);
  await page.waitForTimeout(800);
  await caption("PDF vs Excel: this ledger row disagrees with the invoice PDF it refers to, and both sides are flagged.", 4500);
  await page.getByText(/issues? to review/).first().evaluate((el) => el.scrollIntoView({ block: "start" })).catch(() => {});
  await page.waitForTimeout(1200);
  await shot("ledger-crosscheck");
  const panel = page.getByText("Cross-checked against other documents").first();
  await panel.evaluate((el) => el.scrollIntoView({ block: "center", behavior: "smooth" })).catch(() => {});
  await caption("The cross-check panel links straight to the other document and lists every field that differs.", 3600);
});

await step("review queue", async () => {
  await page.goto(`${BASE}/review`);
  await caption("The review queue: only what needs a human, with the reasons. Clean documents pass straight through.", 4000);
  await shot("review-queue");
});

await step("search", async () => {
  await page.goto(`${BASE}/search`);
  const box = page.getByPlaceholder(/invoices from Acme/);
  await type(box, "invoices over 1000 that need review");
  await box.press("Enter");
  await page.waitForTimeout(1500);
  await caption("Search understands amounts, dates, statuses and issue types; the rest is matched by keyword and by meaning.", 4200);
  await shot("search");
  await box.fill("");
  await type(box, "consulting services");
  await box.press("Enter");
  await page.waitForTimeout(1500);
  await caption("Semantic search finds related records even when the exact words differ.", 3200);
});

await step("reconcile", async () => {
  await page.goto(`${BASE}/reconcile`);
  await caption("Cross-verification on demand: invoice PDFs on the left, the Excel ledger on the right.", 2600);
  const leftFilter = page.getByLabel("Filter Left side (e.g. invoices)");
  await type(leftFilter, "digital");
  const left = leftFilter.locator("xpath=ancestor::div[contains(@class,'rounded-lg')][1]");
  for (const name of ["003_classic", "007_modern", "016_receipt", "022_consulting", "023_consulting", "024_consulting"]) {
    await click(left.getByRole("checkbox", { name: new RegExp(name) }));
  }
  const rightFilter = page.getByLabel("Filter Right side (e.g. ledger)");
  await type(rightFilter, "ledger");
  const right = rightFilter.locator("xpath=ancestor::div[contains(@class,'rounded-lg')][1]");
  await click(right.getByRole("checkbox", { name: /116_ap_ledger/ }));
  await click(page.getByRole("button", { name: /^Compare/ }));
  await page.waitForURL(/\/reconcile\/[0-9a-f-]{36}/);
  await page.waitForLoadState("networkidle");
  await caption("Matched, mismatched and one-sided records, with the field that differs. Exportable to CSV.", 4500);
  await shot("reconciliation");
});

await step("jobs and dashboard", async () => {
  await page.goto(`${BASE}/jobs`);
  await caption("Jobs: attempts, retries with backoff, crash recovery and errors are all visible.", 3200);
  await page.goto(`${BASE}/`);
  await page.waitForLoadState("networkidle");
  await caption("The dashboard is a live report: volumes, outcomes, quality, suppliers and processing times.", 3800);
  await shot("dashboard");
  await click(page.getByRole("group", { name: "File type" }).getByRole("button", { name: "PDFs", exact: true }));
  await page.waitForLoadState("networkidle");
  await caption("Filters scope every visual at once, by upload date and file type.", 3200);
  await page.mouse.wheel(0, 760);
  await caption("Each bar and state opens the matching documents or records, with the same filters.", 3600);
  await page.mouse.wheel(0, -760);
  await click(page.getByRole("button", { name: "Reset" }));
  await page.waitForLoadState("networkidle");
  await caption("Verity: every number traceable to where it came from, and checked before it reaches the books.", 3800);
});

await cdp.send("Page.stopScreencast").catch(() => {});
speed(1);
fs.writeFileSync(path.join(OUT, "timeline.json"), JSON.stringify({ frames, speeds, end: now(), width: W, height: H }, null, 1));
console.log(`${frames.length} frames, ${((frames.at(-1)?.t ?? 0) - (frames[0]?.t ?? 0)).toFixed(0)} s recorded -> ${OUT}`);
await browser.close();
