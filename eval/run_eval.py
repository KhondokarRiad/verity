#!/usr/bin/env python
"""Run the labelled dataset through the real Verity API and score the results.

    python eval/run_eval.py run --data eval/data --name main           # accuracy + timing
    python eval/run_eval.py run --data eval/bench --name benchmark     # 1000-page scalability run
    python eval/run_eval.py report                                     # writes docs/EVALUATION.md

Every document is uploaded through POST /api/v1/documents, processed by the background worker
exactly as in production (queue, OCR pool, extraction, validation, indexing) and read back through
the public endpoints. Nothing in the pipeline knows about the labels.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
RESULTS = ROOT / "eval" / "results"

FIELDS = ("invoice_number", "invoice_date", "due_date", "supplier_name", "customer_name",
          "subtotal", "tax", "total", "currency")
REQUIRED = ("invoice_number", "invoice_date", "supplier_name", "total")
AMOUNTS = {"subtotal", "tax", "total"}
DATES = {"invoice_date", "due_date"}
NAMES = {"supplier_name", "customer_name"}
TERMINAL = {"completed", "needs_review", "failed"}
MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xls": "application/vnd.ms-excel", ".csv": "text/csv"}


# ---------------------------------------------------------------------- comparison helpers
def alnum(s: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def norm_text(s: Any) -> str:
    s = re.sub(r"[^\w\s&]", " ", str(s or "").casefold())
    return re.sub(r"\s+", " ", s).strip()


def dec(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        return None


def same(field: str, label: Any, pred: Any) -> tuple[bool, bool]:
    """(strict, lenient) equality of one field value."""
    from rapidfuzz import fuzz

    if label is None or pred is None:
        ok = label is None and pred is None
        return ok, ok
    if field in AMOUNTS:
        ok = dec(label) is not None and dec(label) == dec(pred)
        return ok, ok
    if field == "invoice_number":
        ok = alnum(label) == alnum(pred) and alnum(label) != ""
        return ok, ok
    if field in DATES:
        ok = str(label)[:10] == str(pred)[:10]
        return ok, ok
    if field == "currency":
        ok = str(label).upper() == str(pred).upper()
        return ok, ok
    a, b = norm_text(label), norm_text(pred)
    strict = a == b
    return strict, strict or fuzz.ratio(a, b) >= 90


def outcome(field: str, label: Any, pred: Any) -> tuple[str, bool]:
    if label is None:
        return ("null_ok" if pred is None else "hallucinated"), pred is None
    if pred is None:
        return "missed", False
    strict, lenient = same(field, label, pred)
    return ("correct" if strict else "wrong"), lenient


def match_records(labels: list[dict], preds: list[dict]) -> list[tuple[int, int]]:
    from rapidfuzz import fuzz

    pairs: list[tuple[int, int]] = []
    used_l, used_p = set(), set()
    for li, lab in enumerate(labels):  # 1) exact invoice number (+ record type)
        for pi, p in enumerate(preds):
            if pi in used_p or p["record_type"] != lab["record_type"]:
                continue
            if alnum(lab["invoice_number"]) and alnum(lab["invoice_number"]) == alnum(p.get("invoice_number")):
                pairs.append((li, pi))
                used_l.add(li)
                used_p.add(pi)
                break
    for li, lab in enumerate(labels):  # 2) best partial evidence
        if li in used_l:
            continue
        best = (0, -1)
        for pi, p in enumerate(preds):
            if pi in used_p:
                continue
            score = 0
            if same("total", lab["total"], p.get("total"))[0]:
                score += 2
            if lab["invoice_date"] and same("invoice_date", lab["invoice_date"], p.get("invoice_date"))[0]:
                score += 1
            if alnum(lab["invoice_number"]) and fuzz.ratio(alnum(lab["invoice_number"]), alnum(p.get("invoice_number"))) >= 75:
                score += 2
            if len(labels) == 1 and len(preds) == 1:
                score += 2
            best = max(best, (score, pi))
        if best[0] >= 2:
            pairs.append((li, best[1]))
            used_l.add(li)
            used_p.add(best[1])
    return pairs


def line_item_scores(lab_items: list[dict], pred_items: list[dict]) -> tuple[int, int, int, int]:
    """(matched, labelled, predicted, descriptions_matching) with amount-based matching."""
    from rapidfuzz import fuzz

    used: set[int] = set()
    matched = desc_ok = 0
    for li in lab_items:
        la = dec(li.get("amount"))
        for j, pi in enumerate(pred_items):
            if j in used or la is None or dec(pi.get("amount")) != la:
                continue
            used.add(j)
            matched += 1
            if fuzz.token_set_ratio(norm_text(li.get("description")), norm_text(pi.get("description"))) >= 85:
                desc_ok += 1
            break
    return matched, len(lab_items), len(pred_items), desc_ok


def pct(a: float, b: float) -> float | None:
    return round(100.0 * a / b, 2) if b else None


def quantiles(xs: list[float]) -> dict[str, float | None]:
    if not xs:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "max": None}
    xs = sorted(xs)
    p95 = xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]
    return {"n": len(xs), "mean": round(statistics.fmean(xs), 1), "p50": round(statistics.median(xs), 1),
            "p95": round(p95, 1), "max": round(xs[-1], 1)}


# ---------------------------------------------------------------------- run
def run(args: argparse.Namespace) -> None:
    data = Path(args.data).resolve()
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    docs = manifest["documents"]
    work = Path(tempfile.mkdtemp(prefix="verity-eval-"))
    os.environ.update({
        "DATA_DIR": str(work), "DATABASE_URL": "", "EXTRACTION_MODE": args.mode, "EMBEDDED_WORKER": "true",
        "WORKER_CONCURRENCY": str(args.concurrency), "LOG_LEVEL": "WARNING", "LOG_JSON": "false",
        "RATE_LIMIT_PER_MINUTE": "1000000", "UPLOAD_RATE_LIMIT_PER_MINUTE": "1000000", "AUTO_MIGRATE": "true",
        "WORKER_POLL_INTERVAL_S": "0.2",
    })
    sys.path.insert(0, str(BACKEND))
    from fastapi.testclient import TestClient

    from app.main import create_app

    print(f"[eval] {len(docs)} documents, mode={args.mode}, concurrency={args.concurrency}, workdir={work}")
    app = create_app()
    with TestClient(app) as c:
        tok = c.post("/api/v1/auth/login", json={"email": "admin@verity.local", "password": "ChangeMe!2024"}).json()
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        meta = c.get("/api/v1/meta", headers=h).json()
        print(f"[eval] effective extraction mode: {meta.get('extraction_mode')}")

        by_file: dict[str, dict] = {}
        rejected: dict[str, dict] = {}
        t_start = time.perf_counter()
        batch: list[dict] = []

        def flush() -> None:
            if not batch:
                return
            files = [("files", (Path(d["file"]).name, (data / d["file"]).read_bytes(),
                                MIME.get(Path(d["file"]).suffix.lower(), "application/octet-stream"))) for d in batch]
            r = c.post("/api/v1/documents", files=files, headers=h)
            body = r.json()
            if r.status_code == 422 and body.get("error", {}).get("code") == "VALIDATION_FAILED":
                rej = body["error"]["details"]["rejected"]
                accepted = []
            else:
                assert r.status_code == 202, (r.status_code, body)
                rej, accepted = body["rejected"], body["documents"]
            for d in accepted:
                by_file[d["filename"]] = d
            for x in rej:
                rejected[x["filename"]] = x
            batch.clear()

        for d in docs:
            batch.append(d)
            if len(batch) >= args.batch:
                flush()
        flush()
        t_uploaded = time.perf_counter()
        ids = [d["id"] for d in by_file.values()]
        status: dict[str, dict] = {}
        last_print = 0.0
        while True:
            for i in range(0, len(ids), 200):
                for s in c.get("/api/v1/documents/status", params={"ids": ",".join(ids[i:i + 200])}, headers=h).json():
                    status[s["id"]] = s
            done = sum(1 for s in status.values() if s["status"] in TERMINAL)
            if time.perf_counter() - last_print > 10:
                print(f"[eval] {done}/{len(ids)} documents finished ({time.perf_counter() - t_start:.0f}s)")
                last_print = time.perf_counter()
            if done == len(ids):
                break
            if time.perf_counter() - t_start > args.timeout:
                print("[eval] timeout waiting for documents")
                break
            time.sleep(0.5)
        wall = time.perf_counter() - t_start
        # long documents finish their semantic index in the background; wait for it so throughput is honest
        while time.perf_counter() - t_start < args.timeout:
            pending = sum(c.get("/api/v1/jobs", params={"status": st, "kind": "embed_chunks", "page_size": 1},
                                headers=h).json()["total"] for st in ("queued", "running"))
            if not pending:
                break
            time.sleep(0.5)
        wall_indexed = time.perf_counter() - t_start

        results: dict[str, dict] = {}
        for name, d in by_file.items():
            detail = c.get(f"/api/v1/documents/{d['id']}", headers=h).json()
            recs = c.get(f"/api/v1/documents/{d['id']}/invoices", headers=h).json() if detail["status"] != "failed" else []
            results[name] = {"detail": detail, "records": recs}
        stats = c.get("/api/v1/stats", headers=h).json()

    metrics, rows, errors = score(manifest, results, rejected)
    metrics["run"] = {
        "name": args.name, "mode_requested": args.mode, "mode_effective": meta.get("extraction_mode"),
        "llm": meta.get("llm"), "concurrency": args.concurrency, "upload_batch": args.batch,
        "wall_clock_s": round(wall, 2), "wall_clock_incl_background_index_s": round(wall_indexed, 2),
        "upload_s": round(t_uploaded - t_start, 2),
        "throughput_docs_per_min": round(60 * len(by_file) / wall, 1) if wall else None,
        "throughput_pages_per_min": round(60 * sum((r["detail"].get("page_count") or 0) for r in results.values()) / wall, 1) if wall else None,
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "machine": machine_info(), "dataset": manifest.get("name"),
        "server_stats": {k: stats.get(k) for k in ("processing", "documents") if k in stats},
    }
    out = RESULTS / args.name
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str), encoding="utf-8")
    with (out / "documents.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    with (out / "field_errors.jsonl").open("w", encoding="utf-8") as f:
        for e in errors:
            f.write(json.dumps(e, default=str) + "\n")
    summary(metrics)
    print(f"[eval] results written to {out}")
    if args.keep_workdir:
        print(f"[eval] uploaded files and database kept in {work}")
    else:  # the copies of the dataset and the SQLite database are only needed while the run lasts
        from app.db.session import reset_engine

        reset_engine()  # close the pooled SQLite connections, or Windows keeps the database file locked
        shutil.rmtree(work, ignore_errors=True)
        if work.exists():
            print(f"[eval] could not remove {work}; delete it by hand")


def machine_info() -> dict[str, Any]:
    info = {"os": platform.platform(), "python": platform.python_version(), "cpus": os.cpu_count()}
    try:
        import psutil  # type: ignore

        info["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except Exception:  # noqa: BLE001 - optional dependency
        info["ram_gb"] = None
    try:
        from app.pipeline import ocr

        info["tesseract"] = ocr.tesseract_version()
    except Exception:  # noqa: BLE001
        try:
            v = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, timeout=10)  # noqa: S607
            info["tesseract"] = (v.stdout or v.stderr).splitlines()[0]
        except Exception:  # noqa: BLE001
            info["tesseract"] = None
    return info


# ---------------------------------------------------------------------- scoring
def score(manifest: dict, results: dict[str, dict], rejected: dict[str, dict]):
    docs = manifest["documents"]
    field_out: dict[str, Counter] = defaultdict(Counter)
    lenient_ok: Counter = Counter()
    group_out: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    rec_counts = Counter()
    li_tot = Counter()
    li_group: dict[str, Counter] = defaultdict(Counter)
    errors: list[dict] = []
    rows: list[dict] = []
    times: dict[str, list[float]] = defaultdict(list)
    per_page: dict[str, list[float]] = defaultdict(list)
    proc = Counter()
    unexpected: list[dict] = []
    checks: dict[str, Counter] = defaultdict(Counter)
    clean = Counter()
    clean_reasons: Counter = Counter()
    pred_index: dict[tuple[str, str], dict] = {}  # (file, label number) -> predicted record

    problem_numbers = set()
    for d in docs:
        for e in d["expected_issues"]:
            if e.get("invoice_number"):
                problem_numbers.add(alnum(e["invoice_number"]))
        if d.get("duplicate_of"):
            for r in d["records"]:
                problem_numbers.add(alnum(r["invoice_number"]))

    for d in docs:
        name = Path(d["file"]).name
        res = results.get(name)
        exp = d["expect"]
        row = {"file": name, "kind": d["kind"], "split": d["split"], "quality": d["quality"], "template": d["template"],
               "expected": exp["status"], "status": None, "error_code": None, "pages": d.get("pages"),
               "ocr_pages": None, "processing_ms": None, "records_labelled": len(d["records"]), "records_found": 0,
               "records_matched": 0, "fields_correct": 0, "fields_labelled": 0}
        if name in rejected:
            row["status"], row["error_code"] = "rejected", rejected[name]["code"]
        elif res:
            det = res["detail"]
            row.update(status=det["status"], error_code=det.get("error_code"), ocr_pages=det.get("ocr_page_count"),
                       processing_ms=det.get("processing_ms"), pages=det.get("page_count") or d.get("pages"),
                       records_found=len(res["records"]))
        # ---- processing outcome
        ok_codes = exp.get("error_code") or []
        doc_codes = {i["code"] for i in (res["detail"].get("document_issues", []) if res else [])}
        if exp["status"] == "processed":
            proc["expected_ok"] += 1
            if row["status"] in ("completed", "needs_review"):
                proc["ok"] += 1
            else:
                unexpected.append({"file": name, "status": row["status"], "error_code": row["error_code"]})
        else:
            proc["expected_fail"] += 1
            handled = (row["status"] == exp["status"] and row["error_code"] in ok_codes) or (
                row["status"] in ("completed", "needs_review") and bool(doc_codes & set(ok_codes)))
            proc["handled"] += int(handled)
            if not handled:
                unexpected.append({"file": name, "status": row["status"], "error_code": row["error_code"],
                                   "expected": exp})
        if row["status"] == "failed":
            proc["failed"] += 1
        if row["status"] == "rejected":
            proc["rejected"] += 1
        if row["status"] in ("completed", "needs_review", "failed"):
            proc["accepted"] += 1
        if row["processing_ms"] is not None and row["status"] in ("completed", "needs_review"):
            times[d["kind"]].append(row["processing_ms"])
            times["_all"].append(row["processing_ms"])
            if row["pages"]:
                per_page[d["kind"]].append(row["processing_ms"] / row["pages"])
                per_page["_all"].append(row["processing_ms"] / row["pages"])

        # ---- extraction accuracy
        preds = res["records"] if res else []
        labels = d["records"]
        pairs = match_records(labels, preds) if labels else []
        rec_counts["labelled"] += len(labels)
        rec_counts["predicted"] += len(preds)
        rec_counts["matched"] += len(pairs)
        row["records_matched"] = len(pairs)
        matched = dict(pairs)
        groups = [f"kind:{d['kind']}", f"split:{d['split']}", f"quality:{d['quality']}"]
        for li, lab in enumerate(labels):
            p = preds[matched[li]] if li in matched else {}
            if p:
                pred_index[(name, alnum(lab["invoice_number"]))] = p
            all_ok = req_ok = True
            for f in FIELDS:
                o, len_ok = outcome(f, lab.get(f), p.get(f))
                field_out[f][o] += 1
                if lab.get(f) is not None:
                    row["fields_labelled"] += 1
                    lenient_ok[f] += int(len_ok)
                    if o == "correct":
                        row["fields_correct"] += 1
                for g in groups:
                    group_out[g][f][o] += 1
                good = o in ("correct", "null_ok")
                all_ok &= good
                if f in REQUIRED:
                    req_ok &= good
                if not good and len(errors) < 4000:
                    errors.append({"file": name, "kind": d["kind"], "quality": d["quality"], "field": f, "outcome": o,
                                   "label": lab.get(f), "predicted": p.get(f), "record_found": bool(p)})
            rec_counts["all_fields_ok"] += int(all_ok)
            rec_counts["required_ok"] += int(req_ok)
            for g in groups:
                group_out[g]["_records"]["n"] += 1
                group_out[g]["_records"]["required_ok"] += int(req_ok)
                group_out[g]["_records"]["all_ok"] += int(all_ok)
            if lab["line_items"]:
                m, nl, npred, dsc = line_item_scores(lab["line_items"], p.get("line_items", []) if p else [])
                for cnt in (li_tot, li_group[d["kind"]]):
                    cnt["matched"] += m
                    cnt["labelled"] += nl
                    cnt["predicted"] += npred
                    cnt["desc_ok"] += dsc
                    cnt["records"] += 1
                    cnt["exact_records"] += int(m == nl == npred)
            # ---- clean-record review behaviour
            if (p and d["kind"] not in ("corrupted",) and not d["expected_issues"] and not d.get("duplicate_of")
                    and alnum(lab["invoice_number"]) not in problem_numbers):
                bucket = "clean_digital" if d["quality"] == "digital" else "clean_image"
                clean[f"{bucket}:n"] += 1
                clean[f"{bucket}:{p['status']}"] += 1
                errs = [i for i in p.get("issues", []) if i["severity"] == "error"]
                clean[f"{bucket}:with_error"] += int(bool(errs))
                for i in p.get("issues", []):
                    if i["severity"] in ("error", "warning"):
                        clean_reasons[f"{bucket}:{i['code']}"] += 1
        rows.append(row)

    # ---- validation detection (second pass: needs every prediction indexed)
    by_file = {Path(d["file"]).name: d for d in docs}
    path_to_name = {d["file"]: Path(d["file"]).name for d in docs}
    number_to_preds: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for (fname, num), p in pred_index.items():
        number_to_preds[num].append((fname, p))
    for d in docs:
        name = Path(d["file"]).name
        res = results.get(name)
        doc_codes = {i["code"] for i in (res["detail"].get("document_issues", []) if res else [])}
        for e in d["expected_issues"]:
            code = e["code"]
            checks[code]["expected"] += 1
            if not e.get("invoice_number"):
                checks[code]["detected"] += int(code in doc_codes)
                continue
            num = alnum(e["invoice_number"])
            mine = pred_index.get((name, num))
            hit = bool(mine and code in {i["code"] for i in mine.get("issues", [])})
            if not hit and code in ("DUPLICATE_INVOICE", "CROSS_DOC_MISMATCH"):
                # the flag may legitimately sit on the counterpart record (original / other document)
                for other_name, p in number_to_preds.get(num, []):
                    if other_name != name and code in {i["code"] for i in p.get("issues", [])}:
                        hit = True
            checks[code]["detected"] += int(hit)
            if mine:
                checks[code]["routed_to_review"] += int(mine["status"] == "needs_review")
    del by_file, path_to_name

    fields = {}
    tot = Counter()
    for f in FIELDS:
        c = field_out[f]
        lab_n = c["correct"] + c["wrong"] + c["missed"]
        tot.update(c)
        fields[f] = {"labelled": lab_n, "correct": c["correct"], "wrong": c["wrong"], "missed": c["missed"],
                     "hallucinated": c["hallucinated"], "null_labels": c["null_ok"] + c["hallucinated"],
                     "accuracy": pct(c["correct"], lab_n), "lenient_accuracy": pct(lenient_ok[f], lab_n),
                     "precision": pct(c["correct"], c["correct"] + c["wrong"] + c["hallucinated"])}
    lab_total = tot["correct"] + tot["wrong"] + tot["missed"]

    def group_summary(prefix: str) -> dict:
        out = {}
        for g, per_f in group_out.items():
            if not g.startswith(prefix):
                continue
            agg = Counter()
            for f in FIELDS:
                agg.update(per_f[f])
            n_lab = agg["correct"] + agg["wrong"] + agg["missed"]
            r = per_f["_records"]
            out[g.split(":", 1)[1]] = {
                "records": r["n"], "field_accuracy": pct(agg["correct"], n_lab),
                "required_fields_all_correct": pct(r["required_ok"], r["n"]), "all_fields_correct": pct(r["all_ok"], r["n"]),
                "hallucinated": agg["hallucinated"],
                "fields": {f: pct(per_f[f]["correct"], per_f[f]["correct"] + per_f[f]["wrong"] + per_f[f]["missed"]) for f in FIELDS},
            }
        return out

    def clean_summary(bucket: str) -> dict:
        n = clean[f"{bucket}:n"]
        return {"records": n, "valid": clean[f"{bucket}:valid"], "needs_review": clean[f"{bucket}:needs_review"],
                "straight_through_rate": pct(clean[f"{bucket}:valid"], n),
                "with_error_issue": clean[f"{bucket}:with_error"], "false_error_rate": pct(clean[f"{bucket}:with_error"], n),
                "review_reasons": dict(Counter({k.split(":", 1)[1]: v for k, v in clean_reasons.items() if k.startswith(bucket)}).most_common())}

    metrics = {
        "dataset": {"documents": len(docs), "records": sum(len(d["records"]) for d in docs),
                    "by_kind": dict(Counter(d["kind"] for d in docs)), "by_split": dict(Counter(d["split"] for d in docs)),
                    "pages": sum(d.get("pages") or 0 for d in docs)},
        "processing": {
            "uploaded": len(docs), "accepted": proc["accepted"], "rejected_at_upload": proc["rejected"],
            "expected_processable": proc["expected_ok"], "processed_ok": proc["ok"],
            "success_rate": pct(proc["ok"], proc["expected_ok"]),
            "failed": proc["failed"], "failure_rate": pct(proc["failed"], proc["accepted"]),
            "unexpected_failure_rate": pct(proc["expected_ok"] - proc["ok"], proc["expected_ok"]),
            "expected_failures": proc["expected_fail"], "expected_failures_handled": proc["handled"],
            "graceful_failure_rate": pct(proc["handled"], proc["expected_fail"]),
            "unexpected": unexpected,
            "time_ms_by_kind": {k: quantiles(v) for k, v in sorted(times.items())},
            "ms_per_page_by_kind": {k: quantiles(v) for k, v in sorted(per_page.items())},
        },
        "extraction": {
            "records": {"labelled": rec_counts["labelled"], "predicted": rec_counts["predicted"],
                        "matched": rec_counts["matched"], "recall": pct(rec_counts["matched"], rec_counts["labelled"]),
                        "precision": pct(rec_counts["matched"], rec_counts["predicted"]),
                        "all_fields_correct": pct(rec_counts["all_fields_ok"], rec_counts["labelled"]),
                        "required_fields_all_correct": pct(rec_counts["required_ok"], rec_counts["labelled"])},
            "field_accuracy": pct(tot["correct"], lab_total),
            "field_lenient_accuracy": pct(sum(lenient_ok.values()), lab_total),
            "hallucinated_values": tot["hallucinated"], "null_labels": tot["null_ok"] + tot["hallucinated"],
            "hallucination_rate": pct(tot["hallucinated"], tot["null_ok"] + tot["hallucinated"]),
            "fields": fields,
            "by_kind": group_summary("kind:"), "by_split": group_summary("split:"), "by_quality": group_summary("quality:"),
            "line_items": {
                "records": li_tot["records"], "labelled": li_tot["labelled"], "predicted": li_tot["predicted"],
                "matched": li_tot["matched"], "recall": pct(li_tot["matched"], li_tot["labelled"]),
                "precision": pct(li_tot["matched"], li_tot["predicted"]),
                "f1": (round(2 * li_tot["matched"] / (li_tot["labelled"] + li_tot["predicted"]) * 100, 2)
                       if li_tot["labelled"] + li_tot["predicted"] else None),
                "description_match": pct(li_tot["desc_ok"], li_tot["matched"]),
                "records_all_lines_exact": pct(li_tot["exact_records"], li_tot["records"]),
                "by_kind": {k: {"recall": pct(v["matched"], v["labelled"]), "precision": pct(v["matched"], v["predicted"]),
                                "records_all_lines_exact": pct(v["exact_records"], v["records"])}
                            for k, v in sorted(li_group.items())},
            },
        },
        "validation": {
            "detection": {k: {"expected": v["expected"], "detected": v["detected"], "rate": pct(v["detected"], v["expected"]),
                              "routed_to_review": v["routed_to_review"]} for k, v in sorted(checks.items())},
            "clean_digital": clean_summary("clean_digital"),
            "clean_image": clean_summary("clean_image"),
        },
    }
    return metrics, rows, errors


def summary(m: dict) -> None:
    p, e = m["processing"], m["extraction"]
    print("\n================ RESULTS ================")
    print(f"documents: {m['dataset']['documents']}  success rate {p['success_rate']}%  failure rate {p['failure_rate']}%  "
          f"graceful failures {p['expected_failures_handled']}/{p['expected_failures']}")
    print(f"records: recall {e['records']['recall']}%  precision {e['records']['precision']}%  "
          f"required-fields-all-correct {e['records']['required_fields_all_correct']}%  all-fields {e['records']['all_fields_correct']}%")
    print(f"field accuracy {e['field_accuracy']}% (lenient {e['field_lenient_accuracy']}%), hallucinated {e['hallucinated_values']}"
          f"/{e['null_labels']} empty fields")
    for f, v in e["fields"].items():
        print(f"   {f:15s} {v['accuracy']}%  (n={v['labelled']}, wrong {v['wrong']}, missed {v['missed']}, halluc {v['hallucinated']})")
    print("by kind:")
    for k, v in e["by_kind"].items():
        print(f"   {k:18s} records {v['records']:4d}  fields {v['field_accuracy']}%  required-all {v['required_fields_all_correct']}%")
    print(f"line items: P {e['line_items']['precision']}%  R {e['line_items']['recall']}%  F1 {e['line_items']['f1']}%")
    print("validation:", {k: f"{v['detected']}/{v['expected']}" for k, v in m["validation"]["detection"].items()})
    print("clean digital:", {k: m['validation']['clean_digital'][k] for k in ('records', 'straight_through_rate', 'false_error_rate')})
    print("clean images:", {k: m['validation']['clean_image'][k] for k in ('records', 'straight_through_rate', 'false_error_rate')})
    t = p["time_ms_by_kind"]
    for k, v in t.items():
        print(f"   time {k:18s} n={v['n']:4d} mean {v['mean']} ms  p50 {v['p50']}  p95 {v['p95']}")
    if p["unexpected"]:
        print("unexpected outcomes:", p["unexpected"][:10])
    print(f"wall clock {m.get('run', {}).get('wall_clock_s')}s")


# ---------------------------------------------------------------------- report
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data", default=str(ROOT / "eval" / "data"))
    r.add_argument("--name", default="main")
    r.add_argument("--mode", default="auto", choices=["auto", "heuristic", "llm", "hybrid"])
    r.add_argument("--concurrency", type=int, default=2)
    r.add_argument("--batch", type=int, default=20, help="files per upload request")
    r.add_argument("--timeout", type=float, default=3600)
    r.add_argument("--keep-workdir", action="store_true", help="keep the run's uploaded files and database")
    sub.add_parser("report")
    args = ap.parse_args()
    if args.cmd == "run":
        run(args)
    else:
        from report import write_report  # eval/report.py

        print(write_report(RESULTS, ROOT / "docs" / "EVALUATION.md"))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
