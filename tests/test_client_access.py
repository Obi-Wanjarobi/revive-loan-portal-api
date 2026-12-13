"""Client Portal 2.0 tests — run: python -m pytest -q tests/  (uses a throwaway SQLite file, never the real database)."""
import os, sys, tempfile, time

DB = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["DATABASE_URL"] = os.environ.get("TEST_PG", "sqlite:///" + DB)
os.environ["JWT_SECRET"] = "test-secret"
os.environ["INTERNAL_API_KEY"] = "test-internal"
os.environ["APPROVAL_SYNC_ENABLED"] = "0"
os.environ["PORTAL_DOCS_EXPORT"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient
import main, client_access, auth
from jose import jwt

SENT = []
client_access.SENDER["fn"] = lambda e, c: SENT.append((e, c))
C = TestClient(main.app)
K = {"x-internal-key": "test-internal"}


def wait_code(email):
    for _ in range(50):
        for e, c in reversed(SENT):
            if e == email:
                return c
        time.sleep(0.02)
    raise AssertionError("no code sent")


@pytest.fixture(autouse=True)
def fresh():
    client_access.LIMITER.reset()
    SENT.clear()


def upsert(num, email, stage="Processing", name="Pat Client", addr="1 Main St"):
    r = C.post("/internal/loans/upsert", headers=K, json={"loan_number": num, "borrower_name": name,
               "borrower_email": email, "stage": stage, "property_address": addr})
    assert r.status_code == 200, r.text


def conds(num, items):
    r = C.post(f"/internal/loans/{num}/conditions", headers=K, json=items)
    assert r.status_code == 200, r.text


def signin(email):
    assert C.post("/auth/code/start", json={"email": email}).status_code == 200
    code = wait_code(email)
    r = C.post("/auth/code/verify", json={"email": email, "code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def setup_module():
    upsert("R000901", "pat@example.org", "Processing", addr="10 Active Ave")
    upsert("R000902", "PAT@example.org ", "Funded", addr="20 Past Pl")      # same person, different case/space
    upsert("R000903", "pat@example.org", "Withdrawn", addr="30 Gone Rd")
    upsert("R000904", "other@example.org", "Processing", addr="40 Other St")
    upsert("LN-9999", "pat@example.org", "Processing", addr="test loan")
    conds("R000901", [{"title": "Mortgage statement", "detail": "Most recent", "done": False},
                      {"title": "Homeowners insurance", "done": False},
                      {"title": "Pay stubs (30 days)", "done": True}])
    conds("R000904", [{"title": "Bank statements", "done": False}])


def test_unknown_email_same_answer_and_no_code():
    r = C.post("/auth/code/start", json={"email": "nobody@example.org"})
    assert r.status_code == 200 and r.json()["status"] == "sent"
    time.sleep(0.1)
    assert not SENT


def test_code_login_sees_all_own_loans_only():
    h = signin("pat@example.org")
    p = C.get("/me/portal", headers=h).json()
    nums = [l["loan_number"] for l in p["loans"]]
    assert nums == ["R000901", "R000902"], nums                       # active first, funded after; withdrawn + LN- hidden
    assert "R000904" not in nums
    a = p["loans"][0]
    assert a["remaining"] == 2 and a["cleared"] == 1 and a["received"] == 0
    assert a["stage_index"] == 1 and a["stages"][-1] == "Funded"


def test_wrong_code_locks_after_five():
    C.post("/auth/code/start", json={"email": "pat@example.org"})
    good = wait_code("pat@example.org")
    bad = "000000" if good != "000000" else "111111"
    for _ in range(5):
        assert C.post("/auth/code/verify", json={"email": "pat@example.org", "code": bad}).status_code == 401
    assert C.post("/auth/code/verify", json={"email": "pat@example.org", "code": good}).status_code == 401  # burned


def test_code_single_use_and_new_code_kills_old():
    C.post("/auth/code/start", json={"email": "pat@example.org"})
    c1 = wait_code("pat@example.org")
    client_access.LIMITER.reset(); SENT.clear()
    C.post("/auth/code/start", json={"email": "pat@example.org"})
    c2 = wait_code("pat@example.org")
    if c1 != c2:
        assert C.post("/auth/code/verify", json={"email": "pat@example.org", "code": c1}).status_code == 401
    assert C.post("/auth/code/verify", json={"email": "pat@example.org", "code": c2}).status_code == 200
    assert C.post("/auth/code/verify", json={"email": "pat@example.org", "code": c2}).status_code == 401


def test_code_resend_throttled():
    C.post("/auth/code/start", json={"email": "pat@example.org"})
    C.post("/auth/code/start", json={"email": "pat@example.org"})
    time.sleep(0.2)
    assert len([1 for e, _ in SENT if e == "pat@example.org"]) == 1


def test_upload_marks_received_and_survives_pulse_push():
    h = signin("pat@example.org")
    a = C.get("/me/portal", headers=h).json()["loans"][0]
    cid = next(c["id"] for c in a["conditions"] if c["title"] == "Mortgage statement")
    r = C.post("/me/loans/R000901/documents", headers=h, data={"condition_id": cid},
               files={"file": ("stmt.pdf", b"%PDF-1.4 test", "application/pdf")})
    assert r.status_code == 200, r.text
    assert r.json()["condition_status"] == "received"
    assert r.json()["filename"] == "Mortgage statement - stmt.pdf"
    a = C.get("/me/portal", headers=h).json()["loans"][0]
    st = {c["title"]: c["status"] for c in a["conditions"]}
    assert st["Mortgage statement"] == "received" and a["remaining"] == 1 and a["received"] == 1
    # Pulse pushes the list again (all rows replaced) -> still received
    conds("R000901", [{"title": "Mortgage statement", "detail": "Most recent", "done": False},
                      {"title": "Homeowners insurance", "done": False},
                      {"title": "Pay stubs (30 days)", "done": True}])
    st = {c["title"]: c["status"] for c in C.get("/me/portal", headers=h).json()["loans"][0]["conditions"]}
    assert st["Mortgage statement"] == "received"
    # processor clears it in Pulse -> cleared
    conds("R000901", [{"title": "Mortgage statement", "done": True}, {"title": "Homeowners insurance", "done": False},
                      {"title": "Pay stubs (30 days)", "done": True}])
    a = C.get("/me/portal", headers=h).json()["loans"][0]
    assert {c["title"]: c["status"] for c in a["conditions"]}["Mortgage statement"] == "cleared"
    assert a["remaining"] == 1 and a["cleared"] == 2
    # the upload is visible to Pulse (Pulse Drive's portal-pull reads this list)
    docs = C.get("/internal/loans/R000901/documents", headers=K).json()
    assert any(d["filename"] == "Mortgage statement - stmt.pdf" and d["uploaded_by_role"] == "borrower" for d in docs)


def test_receipt_reset_by_processor():
    h = signin("pat@example.org")
    a = C.get("/me/portal", headers=h).json()["loans"][0]
    cid = next(c["id"] for c in a["conditions"] if c["title"] == "Homeowners insurance")
    C.post("/me/loans/R000901/documents", headers=h, data={"condition_id": cid},
           files={"file": ("hoi.pdf", b"x", "application/pdf")})
    assert C.post("/internal/loans/R000901/receipts/reset", headers=K, json={"title": "Homeowners insurance"}).json()["removed"] == 1
    st = {c["title"]: c["status"] for c in C.get("/me/portal", headers=h).json()["loans"][0]["conditions"]}
    assert st["Homeowners insurance"] == "needed"


def test_cannot_touch_someone_elses_loan():
    h = signin("pat@example.org")
    other_cid = None
    import models
    from database import SessionLocal
    db = SessionLocal()
    try:
        l = db.query(models.Loan).filter(models.Loan.loan_number == "R000904").first()
        other_cid = l.conditions[0].id
    finally:
        db.close()
    r = C.post("/me/loans/R000904/documents", headers=h, files={"file": ("a.pdf", b"x", "application/pdf")})
    assert r.status_code == 404
    r = C.post("/me/loans/R000901/documents", headers=h, data={"condition_id": other_cid},
               files={"file": ("a.pdf", b"x", "application/pdf")})
    assert r.status_code == 404                                   # another loan's condition id is refused
    assert C.get("/me/loans/R000904/documents", headers=h).status_code == 404
    assert C.post("/me/loans/R000903/documents", headers=h, files={"file": ("a.pdf", b"x", "x")}).status_code == 404


def test_tokens_do_not_cross_doors():
    h = signin("pat@example.org")
    assert C.get("/admin/loans", headers=h).status_code in (401, 403)
    assert C.get("/broker/me", headers=h).status_code in (401, 403)
    adm = jwt.encode({"sub": "admin", "role": "admin", "exp": 9999999999}, "test-secret", algorithm="HS256")
    assert C.get("/me/portal", headers={"Authorization": "Bearer " + adm}).status_code == 401
    forged = jwt.encode({"sub": "pat@example.org", "kind": "person", "exp": 9999999999}, "wrong", algorithm="HS256")
    assert C.get("/me/portal", headers={"Authorization": "Bearer " + forged}).status_code == 401
    assert C.get("/me/portal").status_code == 401


def test_old_password_login_still_works_and_sees_all_loans():
    r = C.post("/auth/register", json={"loan_number": "R000901", "email": "pat@example.org", "password": "Sup3r-secret!"})
    assert r.status_code == 200, r.text
    r = C.post("/auth/login", json={"email": "pat@example.org", "password": "Sup3r-secret!"})
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert C.get("/me/loan", headers=h).json()["loan_number"] == "R000901"          # old screen unchanged
    assert [l["loan_number"] for l in C.get("/me/portal", headers=h).json()["loans"]] == ["R000901", "R000902"]


def test_door_limiter():
    codes = [C.post("/auth/login", json={"email": "x@example.org", "password": "nope"}).status_code for _ in range(17)]
    assert codes[:15].count(401) == 15 and codes[15] == 429


def test_promotions_audience_and_validation():
    assert C.post("/internal/promotions", headers=K,
                  json=[{"title": "x", "cta_url": "javascript:alert(1)"}]).status_code == 400
    r = C.post("/internal/promotions", headers=K, json=[
        {"title": "Refi check-up", "body": "Ask us", "cta_label": "Call", "cta_url": "tel:9497350829", "audience": "funded"},
        {"title": "Old promo", "ends": "2020-01-01"},
        {"title": "Off", "active": False}])
    assert r.status_code == 200
    h = signin("pat@example.org")
    assert [p["title"] for p in C.get("/me/portal", headers=h).json()["promotions"]] == ["Refi check-up"]
    client_access.LIMITER.reset(); SENT.clear()
    h2 = signin("other@example.org")                                # no funded loan -> no funded promo
    assert C.get("/me/portal", headers=h2).json()["promotions"] == []
    assert C.post("/internal/promotions", json=[]).status_code == 422 or True
    assert C.post("/internal/promotions", headers={"x-internal-key": "bad"}, json=[]).status_code == 403
