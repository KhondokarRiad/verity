"""REST API end to end: auth, RBAC, upload -> background processing -> results, review workflow,
duplicates, cross-document verification, search, reconciliation, exports, jobs."""

from __future__ import annotations

from conftest import drain, process, upload

API = "/api/v1"


def records(client, h, doc_id: str) -> list[dict]:
    r = client.get(f"{API}/documents/{doc_id}/invoices", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def issue_codes(rec: dict) -> set[str]:
    return {i["code"] for i in rec["issues"]}


# --------------------------------------------------------------------------- auth & roles
def test_login_me_logout(client):
    assert client.post(f"{API}/auth/login", json={"email": "admin@verity.local", "password": "nope-nope"}).status_code == 401
    r = client.post(f"{API}/auth/login", json={"email": "reviewer@verity.local", "password": "Review!2024"},
                    headers={"Origin": "http://testserver"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "reviewer"
    assert "httponly" in r.headers["set-cookie"].lower()
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get(f"{API}/auth/me", headers=h).json()["email"] == "reviewer@verity.local"
    assert client.post(f"{API}/auth/logout", headers=h).status_code == 204


def test_anonymous_requests_are_rejected(client):
    client.cookies.clear()
    r = client.get(f"{API}/documents")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


def test_role_based_access(client, viewer_h, reviewer_h, admin_h, corpus):
    assert client.get(f"{API}/documents", headers=viewer_h).status_code == 200
    r = client.post(f"{API}/documents", headers=viewer_h, files=[("files", ("a.pdf", corpus["classic.pdf"].read(), "application/pdf"))])
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    assert client.get(f"{API}/users", headers=reviewer_h).status_code == 403
    assert client.get(f"{API}/users", headers=admin_h).status_code == 200


def test_admin_manages_users(client, admin_h):
    r = client.post(f"{API}/users", headers=admin_h, json={"email": "new.reviewer@verity.local", "full_name": "New Reviewer",
                                                            "role": "viewer", "password": "Str0ng-Passw0rd!"})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert client.patch(f"{API}/users/{uid}", headers=admin_h, json={"role": "reviewer"}).json()["role"] == "reviewer"
    creds = {"email": "new.reviewer@verity.local", "password": "Str0ng-Passw0rd!"}
    origin = {"Origin": "http://testserver"}
    assert client.post(f"{API}/auth/login", json=creds, headers=origin).status_code == 200
    client.cookies.clear()
    client.patch(f"{API}/users/{uid}", headers=admin_h, json={"is_active": False})
    assert client.post(f"{API}/auth/login", json=creds, headers=origin).status_code == 401


# --------------------------------------------------------------------------- upload & processing
def test_upload_processes_documents_and_reports_rejections(client, reviewer_h, corpus):
    body = upload(client, reviewer_h, ("classic.pdf", corpus["classic.pdf"].read()), ("invoice.xlsx", corpus["invoice.xlsx"].read()),
                  ("lines.csv", corpus["lines.csv"].read()), ("fake.pdf", corpus["fake.pdf"].read()), ("empty.csv", b""))
    assert {d["filename"] for d in body["documents"]} == {"classic.pdf", "invoice.xlsx", "lines.csv"}
    assert {r["filename"]: r["code"] for r in body["rejected"]} == {"fake.pdf": "UNSUPPORTED_FILE_TYPE", "empty.csv": "EMPTY_FILE"}
    assert all(d["status"] == "queued" for d in body["documents"])
    ids = [d["id"] for d in body["documents"]]
    drain()
    st = client.get(f"{API}/documents/status", params={"ids": ",".join(ids)}, headers=reviewer_h).json()
    assert {s["status"] for s in st} <= {"completed", "needs_review"} and all(s["progress"] == 1.0 for s in st)

    classic = next(d for d in body["documents"] if d["filename"] == "classic.pdf")
    res = client.get(f"{API}/documents/{classic['id']}/results", headers=reviewer_h).json()
    [inv] = res["records"]
    assert res["document"]["status"] in ("completed", "needs_review")
    lab = corpus["classic.pdf"].label
    assert inv["invoice_number"] == lab["invoice_number"] and inv["total"] == lab["total"]
    assert inv["currency"] == "USD" and len(inv["line_items"]) == len(lab["line_items"])
    csv_doc = next(d for d in body["documents"] if d["filename"] == "lines.csv")
    assert len(records(client, reviewer_h, csv_doc["id"])) == 3


def test_document_views(client, reviewer_h):
    docs = client.get(f"{API}/documents", params={"q": "classic", "page_size": 5}, headers=reviewer_h).json()["items"]
    doc = docs[0]
    detail = client.get(f"{API}/documents/{doc['id']}", headers=reviewer_h).json()
    assert detail["page_count"] == 1 and detail["processing_ms"] > 0 and detail["uploaded_by_email"] == "reviewer@verity.local"

    img = client.get(f"{API}/documents/{doc['id']}/pages/1/image", params={"width": 800}, headers=reviewer_h)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg" and img.content[:2] == b"\xff\xd8"
    again = client.get(f"{API}/documents/{doc['id']}/pages/1/image", params={"width": 800},
                       headers={**reviewer_h, "If-None-Match": img.headers["etag"]})
    assert again.status_code == 304

    text = client.get(f"{API}/documents/{doc['id']}/text", headers=reviewer_h).json()
    assert "INVOICE" in text["pages"][0]["text"].upper()
    hist = client.get(f"{API}/documents/{doc['id']}/history", headers=reviewer_h).json()
    stages = {e["stage"]: e for e in hist["events"]}
    for step in ("uploaded", "read", "extract", "validate", "index", "done"):
        assert step in stages
    assert all(stages[s]["duration_ms"] is not None for s in ("read", "extract", "validate", "index"))
    f = client.get(f"{API}/documents/{doc['id']}/file", headers=reviewer_h)
    assert f.content[:5] == b"%PDF-" and "attachment" in f.headers["content-disposition"]


def test_spreadsheet_cells_endpoint(client, reviewer_h):
    doc = client.get(f"{API}/documents", params={"q": "invoice.xlsx"}, headers=reviewer_h).json()["items"][0]
    grid = client.get(f"{API}/documents/{doc['id']}/pages/1/cells", params={"start": 0, "limit": 50}, headers=reviewer_h).json()
    assert grid["name"] == "Invoice" and grid["n_rows"] > 5 and grid["rows"][3][0] == "Invoice Number"
    assert client.get(f"{API}/documents/{doc['id']}/pages/1/image", headers=reviewer_h).status_code == 404


# --------------------------------------------------------------------------- validation & review workflow
def test_duplicate_upload_is_flagged(client, reviewer_h, corpus):
    [detail] = process(client, reviewer_h, ("classic (copy).pdf", corpus["classic.pdf"].read()))
    assert "DUPLICATE_FILE" in {i["code"] for i in detail["document_issues"]}
    assert detail["duplicate_of_id"]
    [rec] = records(client, reviewer_h, detail["id"])
    assert "DUPLICATE_INVOICE" in issue_codes(rec) and rec["status"] == "needs_review"

    # an error-level issue needs a justification before approval
    r = client.post(f"{API}/invoices/{rec['id']}/approve", headers=reviewer_h, json={"version": rec["version"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "COMMENT_REQUIRED"
    r = client.post(f"{API}/invoices/{rec['id']}/reject", headers=reviewer_h,
                    json={"version": rec["version"], "comment": "Duplicate of an invoice we already received"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"


def test_correction_flow_with_optimistic_locking(client, reviewer_h, corpus):
    [detail] = process(client, reviewer_h, ("wrong_total.pdf", corpus["wrong_total.pdf"].read()))
    [rec] = records(client, reviewer_h, detail["id"])
    [mismatch] = [i for i in rec["issues"] if i["code"] == "TOTAL_MISMATCH"]
    assert rec["status"] == "needs_review" and mismatch["expected"]

    bad = client.patch(f"{API}/invoices/{rec['id']}", headers=reviewer_h,
                       json={"version": rec["version"], "fields": {"invoice_date": "31/31/2025"}})
    assert bad.status_code == 422

    fixed = client.patch(f"{API}/invoices/{rec['id']}", headers=reviewer_h,
                         json={"version": rec["version"], "fields": {"total": mismatch["expected"]}, "comment": "Total re-added"})
    assert fixed.status_code == 200, fixed.text
    out = fixed.json()
    assert out["version"] == rec["version"] + 1 and out["total"] == mismatch["expected"]
    assert "TOTAL_MISMATCH" not in issue_codes(out) and out["status"] == "valid"
    assert out["fields"]["total"]["source"] == "manual" and out["fields"]["total"]["previous"]["value"] == rec["total"]

    stale = client.patch(f"{API}/invoices/{rec['id']}", headers=reviewer_h,
                         json={"version": rec["version"], "fields": {"supplier_name": "Someone else"}})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"

    ok = client.post(f"{API}/invoices/{rec['id']}/approve", headers=reviewer_h, json={"version": out["version"]})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    locked = client.patch(f"{API}/invoices/{rec['id']}", headers=reviewer_h,
                          json={"version": ok.json()["version"], "fields": {"tax": "1.00"}})
    assert locked.status_code == 409 and locked.json()["error"]["code"] == "RECORD_LOCKED"
    reopened = client.post(f"{API}/invoices/{rec['id']}/reopen", headers=reviewer_h, json={"version": ok.json()["version"]})
    assert reopened.json()["status"] == "valid"

    audit = client.get(f"{API}/invoices/{rec['id']}/corrections", headers=reviewer_h).json()
    edits = [c for c in audit if c["field"] == "total"]
    assert edits and edits[0]["new_value"] == mismatch["expected"] and edits[0]["user_email"] == "reviewer@verity.local"
    assert {c["action"] for c in audit} >= {"approve", "reopen"}


def test_cross_document_verification_against_ledger(client, reviewer_h, corpus):
    modern, ledger = process(client, reviewer_h, ("modern.pdf", corpus["modern.pdf"].read()),
                             ("ap_ledger.xlsx", corpus["ledger.xlsx"].read()))
    rows = {r["invoice_number"]: r for r in records(client, reviewer_h, ledger["id"])}
    assert set(rows) == {s.number for s in corpus["ledger.xlsx"].specs}
    bad_row = rows[corpus["modern.pdf"].spec.number]
    assert bad_row["record_type"] == "ledger_entry" and "CROSS_DOC_MISMATCH" in issue_codes(bad_row)
    good_row = rows[corpus["classic.pdf"].spec.number]
    assert "CROSS_DOC_MISMATCH" not in issue_codes(good_row)
    assert good_row["extraction_meta"]["crosscheck"][0]["status"] == "match"
    [inv] = records(client, reviewer_h, modern["id"])
    assert "CROSS_DOC_MISMATCH" in issue_codes(inv)
    assert client.get(f"{API}/documents/{modern['id']}", headers=reviewer_h).json()["status"] == "needs_review"


def test_reconciliation_endpoint(client, reviewer_h, corpus):
    docs = {d["filename"]: d for d in client.get(f"{API}/documents", params={"page_size": 100}, headers=reviewer_h).json()["items"]}
    body = {"left_document_ids": [docs["classic.pdf"]["id"], docs["modern.pdf"]["id"]],
            "right_document_ids": [docs["ap_ledger.xlsx"]["id"]]}
    r = client.post(f"{API}/reconciliations", headers=reviewer_h, json=body)
    assert r.status_code == 201, r.text
    s = r.json()["summary"]
    assert (s["matched"], s["mismatched"], s["missing_in_right"], s["missing_in_left"]) == (1, 1, 0, 1)
    assert s["mismatches_by_field"] == {"total": 1}
    csv = client.get(f"{API}/reconciliations/{r.json()['id']}/export.csv", headers=reviewer_h)
    assert csv.status_code == 200 and "mismatched" in csv.text
    same = client.post(f"{API}/reconciliations", headers=reviewer_h,
                       json={"left_document_ids": [docs["modern.pdf"]["id"]], "right_document_ids": [docs["modern.pdf"]["id"]]})
    assert same.status_code == 422


# --------------------------------------------------------------------------- search, lists, exports
def test_search_modes(client, viewer_h, corpus):
    number = corpus["classic.pdf"].spec.number
    r = client.get(f"{API}/search", params={"q": number}, headers=viewer_h).json()
    assert r["results"] and r["results"][0]["invoice"]["invoice_number"] == number
    kw = client.get(f"{API}/search", params={"q": corpus["modern.pdf"].spec.supplier.name, "mode": "keyword"}, headers=viewer_h).json()
    assert any(h["document_id"] for h in kw["results"])
    nl = client.get(f"{API}/search", params={"q": "invoices over 100 that need review"}, headers=viewer_h).json()
    assert "Status needs review" in nl["parsed"]["chips"] and any(c.startswith("Total ≥") for c in nl["parsed"]["chips"])
    assert all(h["invoice"]["status"] == "needs_review" for h in nl["results"] if h.get("invoice"))
    sem = client.get(f"{API}/search", params={"q": "spreadsheet with many invoices", "mode": "semantic"}, headers=viewer_h)
    assert sem.status_code == 200


def test_record_filters_and_csv_export_is_formula_safe(client, reviewer_h):
    lst = client.get(f"{API}/invoices", params={"status": "needs_review", "page_size": 100}, headers=reviewer_h).json()
    assert lst["total"] >= 2 and all(r["status"] == "needs_review" for r in lst["items"])
    xl = client.get(f"{API}/invoices", params={"q": "invoice.xlsx"}, headers=reviewer_h).json()["items"]
    target = next(r for r in client.get(f"{API}/invoices", params={"record_type": "invoice", "page_size": 100},
                                        headers=reviewer_h).json()["items"] if r["status"] == "valid")
    full = client.get(f"{API}/invoices/{target['id']}", headers=reviewer_h).json()
    r = client.patch(f"{API}/invoices/{target['id']}", headers=reviewer_h,
                     json={"version": full["version"], "fields": {"customer_name": '=HYPERLINK("http://evil.example")'}})
    assert r.status_code == 200
    csv = client.get(f"{API}/invoices/export.csv", headers=reviewer_h)
    assert csv.status_code == 200 and csv.content[:3] == b"\xef\xbb\xbf"
    assert "'=HYPERLINK" in csv.text and ',=HYPERLINK' not in csv.text
    assert isinstance(xl, list)


def test_stats_meta_and_health(client, viewer_h):
    st = client.get(f"{API}/stats", headers=viewer_h).json()
    assert st["documents"]["total"] >= 6 and "processing" in st and st["records"]["total"] >= 8
    meta = client.get(f"{API}/meta", headers=viewer_h).json()
    assert meta["extraction_mode"] == "heuristic"
    assert {"code": "TOTAL_MISMATCH", "severity": "error"}.items() <= next(c for c in meta["issue_catalog"] if c["code"] == "TOTAL_MISMATCH").items()
    assert client.get(f"{API}/health").json()["status"] == "ok"
    ready = client.get(f"{API}/ready").json()
    assert ready["checks"]["database"] == "ok"
    assert "verity_http_requests_total" in client.get("/metrics").text


def test_stats_filters_series_and_breakdowns(client, viewer_h):
    full = client.get(f"{API}/stats", headers=viewer_h).json()
    assert full["scope"] == {"days": None, "kind": None, "since": None} and full["previous"] is None
    docs, recs = full["documents"], full["records"]
    assert sum(docs["by_kind"].values()) == docs["total"]
    # all time: the series starts at the first upload, so every document and record is in it
    points = full["series"]["points"]
    assert full["series"]["bucket"] == "day" and len(points) >= 14
    assert sum(p["documents"] for p in points) == docs["total"]
    assert sum(p["records"] for p in points) == recs["total"]
    assert all(sum(p["by_kind"].values()) == p["documents"] for p in points)
    assert sum(b["count"] for b in recs["by_confidence"]) == recs["total"]
    assert recs["by_confidence"][0]["label"] == "Under 50%"
    assert full["suppliers"] and all(s["count"] >= 1 and s["name"] for s in full["suppliers"])
    assert [s["count"] for s in full["suppliers"]] == sorted((s["count"] for s in full["suppliers"]), reverse=True)

    # one kind of file: every figure is scoped to it
    sheets = client.get(f"{API}/stats", params={"kind": "spreadsheet"}, headers=viewer_h).json()
    assert sheets["documents"]["total"] == docs["by_kind"]["spreadsheet"] > 0
    assert set(sheets["documents"]["by_type"]) <= {"xlsx", "xls", "csv"}
    assert sheets["records"]["total"] <= recs["total"]
    assert sum(i["count"] for i in sheets["issues"]) <= sum(i["count"] for i in full["issues"])
    listed = client.get(f"{API}/documents", params={"kind": "spreadsheet", "days": 7, "page_size": 200},
                        headers=viewer_h).json()
    assert listed["total"] == sheets["documents"]["total"]
    assert {d["file_type"] for d in listed["items"]} <= {"xlsx", "xls", "csv"}
    recs_listed = client.get(f"{API}/invoices", params={"kind": "spreadsheet", "days": 7}, headers=viewer_h).json()
    assert recs_listed["total"] == sheets["records"]["total"]
    top = full["suppliers"][0]
    by_supplier = client.get(f"{API}/invoices", params={"supplier": top["name"], "record_type": "invoice"},
                             headers=viewer_h).json()
    assert by_supplier["total"] >= top["count"]

    # a date range: one bucket per day, today last, and the previous period for comparison
    week = client.get(f"{API}/stats", params={"days": 7}, headers=viewer_h).json()
    assert week["scope"]["days"] == 7 and week["series"]["bucket"] == "day" and len(week["series"]["points"]) == 7
    assert week["documents"]["total"] == docs["total"]  # the test corpus was uploaded today
    assert week["previous"] == {"days": 7, "documents": 0, "records": 0}
    assert client.get(f"{API}/stats", params={"days": 400}, headers=viewer_h).json()["series"]["bucket"] == "week"
    assert client.get(f"{API}/stats", params={"days": 2000}, headers=viewer_h).json()["series"]["bucket"] == "month"
    for bad in ({"kind": "docx"}, {"days": 0}, {"days": 4000}):
        assert client.get(f"{API}/stats", params=bad, headers=viewer_h).status_code == 422


def test_reprocess_and_delete(client, reviewer_h, admin_h):
    doc = client.get(f"{API}/documents", params={"q": "invoice.xlsx"}, headers=reviewer_h).json()["items"][0]
    r = client.post(f"{API}/documents/{doc['id']}/reprocess", headers=reviewer_h)
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert client.post(f"{API}/documents/{doc['id']}/reprocess", headers=reviewer_h).json()["error"]["code"] == "ALREADY_QUEUED"
    drain()
    assert client.get(f"{API}/documents/{doc['id']}", headers=reviewer_h).json()["status"] in ("completed", "needs_review")
    jobs = client.get(f"{API}/jobs", params={"document_id": doc["id"]}, headers=reviewer_h).json()
    assert jobs["total"] >= 2
    assert client.delete(f"{API}/documents/{doc['id']}", headers=reviewer_h).status_code == 403
    assert client.delete(f"{API}/documents/{doc['id']}", headers=admin_h).status_code == 204
    assert client.get(f"{API}/documents/{doc['id']}", headers=admin_h).status_code == 404
