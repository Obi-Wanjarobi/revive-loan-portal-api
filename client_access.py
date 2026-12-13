"""
Client Portal 2.0 — sign in with a one-time code, see every loan, upload against a condition.

Why this exists (live logs Nov–Dec 2026): clients kept failing at the door —
  * register 404 = loan number typed wrong / not synced yet
  * register 400 = an account already exists, or the email didn't match
  * login 401   = forgotten password (there was no reset at all)
  * a repeat client could never open their second loan (one account = one loan)
And nothing stopped someone trying hundreds of registrations a minute.

What this adds (purely additive — the old password login keeps working):
  POST /auth/code/start   {email}          -> emails a 6-digit code if that email is on any loan
                                              (always answers the same, so nobody can probe emails)
  POST /auth/code/verify  {email, code}    -> 14-day sign-in that opens EVERY loan with that email
  GET  /me/portal                          -> all loans (active + past) with conditions, promotions, contact
  POST /me/loans/{loan_number}/documents   -> upload; with condition_id it marks that condition RECEIVED
                                              (only a processor clearing it in Pulse makes it CLEARED)
  GET/POST /internal/promotions, /admin/promotions  -> promotions shown in the portal (empty by default)
  POST /internal/loans/{loan_number}/receipts/reset  -> processor rejects an upload: back to NEEDED
  + a per-IP limiter on every sign-in door (/auth/*, /admin/login, /broker/login)
"""
import hashlib, hmac, html, os, re, secrets, threading, time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form, status
from fastapi.responses import JSONResponse
from jose import jwt, JWTError
from pydantic import BaseModel, EmailStr
from sqlalchemy import Column, String, Integer, DateTime, Boolean, func
from sqlalchemy.orm import Session

import auth, models
from database import Base, get_db

router = APIRouter()

CODE_TTL_MIN = 10
CODE_MAX_TRIES = 5
TOKEN_DAYS = 14
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
HIDDEN_STAGES = {"withdrawn"}
STAGE_ORDER = ["Application", "Processing", "Underwriting", "Conditions", "Clear to Close", "Funded"]
_EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


# ---------------------------------------------------------------- tables (new, additive)
class LoginCode(Base):
    __tablename__ = "portal_login_codes"
    id = Column(String, primary_key=True, default=models.gen_uuid)
    email = Column(String, index=True, nullable=False)
    code_hash = Column(String, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    used = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ConditionReceipt(Base):
    """'Client sent something for this condition.' Keyed by the condition TITLE, so it survives
    Pulse replacing the whole condition list on every push."""
    __tablename__ = "portal_condition_receipts"
    id = Column(String, primary_key=True, default=models.gen_uuid)
    loan_id = Column(String, index=True, nullable=False)
    title_key = Column(String, index=True, nullable=False)
    document_id = Column(String, nullable=True)
    received_at = Column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- helpers
def _now():
    return datetime.now(timezone.utc)


def _aware(d):
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def _norm_email(e):
    return (e or "").strip().lower()


def title_key(t):
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))[:200]


def _hash_code(email, code):
    return hmac.new(auth.SECRET_KEY.encode(), f"{email}|{code}".encode(), hashlib.sha256).hexdigest()


def client_ip(request: Request):
    xff = request.headers.get("x-forwarded-for", "")
    return (xff.split(",")[0].strip() if xff else "") or request.headers.get("x-real-ip", "") or \
        (request.client.host if request.client else "?")


# ---------------------------------------------------------------- rate limiting (in-memory, one instance)
class _Limiter:
    def __init__(self):
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key, limit, window_s):
        t = time.time()
        with self.lock:
            q = self.hits[key]
            while q and q[0] <= t - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(t)
            return True

    def reset(self):
        with self.lock:
            self.hits.clear()


LIMITER = _Limiter()
DOORS = ("/auth/login", "/auth/register", "/auth/code/start", "/auth/code/verify", "/admin/login", "/broker/login")
DOOR_LIMIT = int(os.environ.get("PORTAL_DOOR_LIMIT", "15"))        # tries per IP per door
DOOR_WINDOW = int(os.environ.get("PORTAL_DOOR_WINDOW", "600"))     # seconds


async def door_limiter(request: Request, call_next):
    if request.method == "POST" and request.url.path in DOORS:
        if not LIMITER.allow(("door", client_ip(request), request.url.path), DOOR_LIMIT, DOOR_WINDOW):
            return JSONResponse({"detail": "Too many tries. Please wait 10 minutes and try again, or call 949-735-0829."},
                                status_code=429)
    return await call_next(request)


# ---------------------------------------------------------------- tokens
def make_person_token(email):
    exp = _now() + timedelta(days=TOKEN_DAYS)
    return jwt.encode({"sub": email, "kind": "person", "exp": exp}, auth.SECRET_KEY, algorithm=auth.ALGORITHM)


def current_email(token: str = Depends(auth.oauth2_scheme), db: Session = Depends(get_db)) -> str:
    """A code sign-in (kind=person) -> that email. An old password sign-in -> that account's email."""
    bad = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please sign in again.")
    try:
        p = jwt.decode(token, auth.SECRET_KEY, algorithms=[auth.ALGORITHM])
    except JWTError:
        raise bad
    if p.get("role"):                       # admin / broker tokens never open a client view
        raise bad
    if p.get("kind") == "person":
        e = _norm_email(p.get("sub"))
        if not e:
            raise bad
        return e
    b = db.query(models.Borrower).filter(models.Borrower.id == p.get("sub")).first()
    if not b:
        raise bad
    return _norm_email(b.email)


def loans_for(db, email):
    rows = db.query(models.Loan).filter(func.lower(func.trim(models.Loan.borrower_email)) == email).all()
    return [l for l in rows
            if (l.stage or "").strip().lower() not in HIDDEN_STAGES and not re.match(r"LN-", l.loan_number or "", re.I)]


def _owned_loan(db, email, loan_number):
    l = next((x for x in loans_for(db, email) if x.loan_number == loan_number), None)
    if not l:
        raise HTTPException(status_code=404, detail="We couldn't find that loan on your account.")
    return l


# ---------------------------------------------------------------- email
def _code_email(code):
    e = html.escape
    return (f"<div style='font-family:Arial,sans-serif;color:#1B2A4A;max-width:480px'>"
            f"<h2 style='margin:0 0 12px'>Revive Capital</h2>"
            f"<p>Your client portal sign-in code is:</p>"
            f"<p style='font-size:30px;letter-spacing:6px;font-weight:bold;margin:8px 0 16px'>{e(code)}</p>"
            f"<p>It works for {CODE_TTL_MIN} minutes. If you didn't ask for it, you can ignore this email.</p>"
            f"<p style='color:#8C95A0;font-size:12px'>Revive Capital, LLC · NMLS 2372330 · 949-735-0829<br>"
            f"We will never ask you for this code by phone.</p></div>")


def _send_code(email, code):
    import campaign  # Graph sender already used by the portal
    try:
        campaign.send_one(email, "Your Revive Capital sign-in code", _code_email(code),
                          sender=os.environ.get("PORTAL_CODE_FROM") or None, save=False)   # codes stay out of Sent Items
        print(f"[portal-code] sent to ***@{email.split('@')[-1]}")
    except Exception as ex:                     # never log the code or the full address
        print(f"[portal-code] send failed for ***@{email.split('@')[-1]}: {str(ex)[:200]}")


SENDER = {"fn": _send_code}                     # tests swap this


# ---------------------------------------------------------------- schemas
class CodeStart(BaseModel):
    email: EmailStr


class CodeVerify(BaseModel):
    email: EmailStr
    code: str


class Promotion(BaseModel):
    title: str
    body: Optional[str] = ""
    cta_label: Optional[str] = ""
    cta_url: Optional[str] = ""
    audience: str = "all"           # all | funded (has a funded loan) | active (has a loan in progress)
    active: bool = True
    ends: Optional[str] = None      # YYYY-MM-DD, hidden after this date


class ReceiptReset(BaseModel):
    title: str


# ---------------------------------------------------------------- sign in with a code
GENERIC_SENT = {"status": "sent", "detail": "If that email is on a Revive Capital loan, a 6-digit code is on its way."}


@router.post("/auth/code/start")
def code_start(payload: CodeStart, request: Request, db: Session = Depends(get_db)):
    email = _norm_email(payload.email)
    if not LIMITER.allow(("code-email-30s", email), 1, 30) or not LIMITER.allow(("code-email", email), 5, 3600):
        return GENERIC_SENT                     # same answer; just don't send another
    if not loans_for(db, email):
        return GENERIC_SENT
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.query(LoginCode).filter(LoginCode.email == email, LoginCode.used == False).update({"used": True})  # noqa: E712
    db.add(LoginCode(email=email, code_hash=_hash_code(email, code),
                     expires_at=_now() + timedelta(minutes=CODE_TTL_MIN)))
    db.commit()
    threading.Thread(target=SENDER["fn"], args=(email, code), daemon=True).start()
    return GENERIC_SENT


@router.post("/auth/code/verify")
def code_verify(payload: CodeVerify, db: Session = Depends(get_db)):
    email = _norm_email(payload.email)
    code = re.sub(r"\D", "", payload.code or "")
    bad = HTTPException(status_code=401, detail="That code didn't work or has expired. Ask for a new one.")
    row = (db.query(LoginCode).filter(LoginCode.email == email, LoginCode.used == False)  # noqa: E712
           .order_by(LoginCode.created_at.desc()).first())
    if not row or _aware(row.expires_at) < _now() or row.attempts >= CODE_MAX_TRIES or len(code) != 6:
        if row and len(code) == 6:
            row.attempts += 1
            db.commit()
        raise bad
    if not hmac.compare_digest(row.code_hash, _hash_code(email, code)):
        row.attempts += 1
        if row.attempts >= CODE_MAX_TRIES:
            row.used = True
        db.commit()
        raise bad
    row.used = True
    db.commit()
    if not loans_for(db, email):
        raise bad
    return {"access_token": make_person_token(email), "token_type": "bearer"}


# ---------------------------------------------------------------- the client's view
def _promotions(db):
    s = db.query(models.AppSetting).filter(models.AppSetting.key == "promotions").first()
    return list((s.value or []) if s else [])


def _promos_for(db, loans):
    today = _now().date().isoformat()
    has_funded = any((l.stage or "").lower() == "funded" for l in loans)
    has_active = any((l.stage or "").lower() != "funded" for l in loans)
    out = []
    for p in _promotions(db):
        if not p.get("active", True) or (p.get("ends") and p["ends"] < today):
            continue
        aud = p.get("audience", "all")
        if aud == "funded" and not has_funded or aud == "active" and not has_active:
            continue
        out.append({k: p.get(k, "") for k in ("title", "body", "cta_label", "cta_url")})
    return out


def _stage_index(stage):
    s = (stage or "").strip().lower()
    alias = {"conditional approval": "conditions", "ctc": "clear to close", "docs": "clear to close",
             "ctc/docs": "clear to close", "closing": "clear to close"}
    s = alias.get(s, s)
    for i, name in enumerate(STAGE_ORDER):
        if name.lower() == s:
            return i
    return 0


def loan_view(db, l):
    receipts = {}
    for r in db.query(ConditionReceipt).filter(ConditionReceipt.loan_id == l.id).all():
        if r.title_key not in receipts or _aware(r.received_at) > _aware(receipts[r.title_key].received_at):
            receipts[r.title_key] = r
    conds = []
    for c in sorted(l.conditions, key=lambda c: (bool(c.done), (c.created_at.isoformat() if c.created_at else ""))):
        r = receipts.get(title_key(c.title))
        st = "cleared" if c.done else ("received" if r else "needed")
        conds.append({"id": c.id, "title": c.title, "detail": c.detail, "status": st,
                      "received_at": r.received_at.isoformat() if (r and not c.done and r.received_at) else None,
                      "completed_at": c.completed_at.isoformat() if c.completed_at else None})
    funded = (l.stage or "").lower() == "funded"
    return {
        "loan_number": l.loan_number, "property_address": l.property_address, "loan_type": l.loan_type,
        "loan_amount": float(l.loan_amount) if l.loan_amount is not None else None,
        "rate": float(l.rate) if l.rate is not None else None,
        "stage": l.stage, "stage_index": _stage_index(l.stage), "stages": STAGE_ORDER, "funded": funded,
        "stage_date": l.stage_date.isoformat() if l.stage_date else None,
        "est_closing_date": l.est_closing_date,
        "loan_officer_name": l.loan_officer_name, "loan_officer_email": l.loan_officer_email,
        "loan_officer_phone": l.loan_officer_phone,
        "conditions": conds,
        "remaining": sum(1 for c in conds if c["status"] == "needed"),
        "received": sum(1 for c in conds if c["status"] == "received"),
        "cleared": sum(1 for c in conds if c["status"] == "cleared"),
        "activity": [{"text": a.text, "at": a.created_at.isoformat() if a.created_at else None}
                     for a in sorted(l.activity, key=lambda a: (a.created_at.isoformat() if a.created_at else ""), reverse=True)[:15]],
    }


@router.get("/me/portal")
def my_portal(email: str = Depends(current_email), db: Session = Depends(get_db)):
    loans = loans_for(db, email)
    views = [loan_view(db, l) for l in loans]
    views.sort(key=lambda v: (v["funded"], -(v["stage_index"])))       # active first, then past loans
    name = next((l.borrower_name for l in loans if l.borrower_name), "")
    return {"email": email, "name": name, "loans": views, "promotions": _promos_for(db, loans)}


@router.post("/me/loans/{loan_number}/documents")
async def upload_for_loan(loan_number: str, file: UploadFile = File(...), doc_type: str = Form(None),
                          condition_id: str = Form(None), email: str = Depends(current_email),
                          db: Session = Depends(get_db)):
    loan = _owned_loan(db, email, loan_number)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="That file is empty.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That file is too large — please keep uploads under 15MB.")
    cond = None
    if condition_id:
        cond = db.query(models.Condition).filter(models.Condition.id == condition_id,
                                                 models.Condition.loan_id == loan.id).first()
        if not cond:
            raise HTTPException(status_code=404, detail="That item isn't on this loan anymore. Refresh and try again.")
    original = re.sub(r'[\\/:*?"<>|]+', "-", file.filename or "upload")[:150]
    label = (cond.title if cond else (doc_type or "")).strip()
    filename = (re.sub(r'[\\/:*?"<>|#%]+', "-", label)[:80] + " - " + original) if label else original
    doc = models.Document(loan_id=loan.id, filename=filename, content_type=file.content_type, data=content,
                          uploaded_by_role="borrower", uploaded_by_name=None,
                          doc_type=(cond.title if cond else doc_type), status="pending")
    db.add(doc)
    db.flush()
    if cond and not cond.done:
        db.add(ConditionReceipt(loan_id=loan.id, title_key=title_key(cond.title), document_id=doc.id))
    db.add(models.ActivityEvent(loan_id=loan.id, text=f"You uploaded {original}" + (f" for {cond.title}" if cond else "")))
    db.commit()
    try:
        import portal_docs
        portal_docs.export_now(doc.id)
    except Exception:
        pass
    return {"id": doc.id, "filename": doc.filename, "condition_status": ("received" if cond and not cond.done
                                                                          else ("cleared" if cond else None))}


@router.get("/me/loans/{loan_number}/documents")
def list_for_loan(loan_number: str, email: str = Depends(current_email), db: Session = Depends(get_db)):
    loan = _owned_loan(db, email, loan_number)
    docs = (db.query(models.Document).filter(models.Document.loan_id == loan.id,
                                             models.Document.uploaded_by_role == "borrower")
            .order_by(models.Document.created_at.desc()).all())
    return [{"id": d.id, "filename": d.filename, "doc_type": d.doc_type,
             "created_at": d.created_at.isoformat() if d.created_at else None} for d in docs]


# ---------------------------------------------------------------- staff: promotions + receipt reset
def _save_promos(db, promos: List[Promotion]):
    if len(promos) > 6:
        raise HTTPException(status_code=400, detail="Keep it to 6 promotions or fewer.")
    clean = []
    for p in promos:
        d = p.model_dump()
        if d.get("cta_url") and not re.match(r"^(https://|tel:|mailto:)", d["cta_url"]):
            raise HTTPException(status_code=400, detail="Promotion links must start with https://, tel: or mailto:")
        for k in ("title", "body", "cta_label", "cta_url"):
            d[k] = (d.get(k) or "")[:600]
        clean.append(d)
    s = db.query(models.AppSetting).filter(models.AppSetting.key == "promotions").first()
    if not s:
        s = models.AppSetting(key="promotions", value=clean)
        db.add(s)
    else:
        s.value = clean
    db.commit()
    return {"status": "ok", "count": len(clean)}


@router.get("/internal/promotions", dependencies=[Depends(auth.verify_internal_key)])
def internal_get_promos(db: Session = Depends(get_db)):
    return _promotions(db)


@router.post("/internal/promotions", dependencies=[Depends(auth.verify_internal_key)])
def internal_set_promos(promos: List[Promotion], db: Session = Depends(get_db)):
    return _save_promos(db, promos)


@router.get("/admin/promotions", dependencies=[Depends(auth.get_current_admin)])
def admin_get_promos(db: Session = Depends(get_db)):
    return _promotions(db)


@router.post("/admin/promotions", dependencies=[Depends(auth.get_current_admin)])
def admin_set_promos(promos: List[Promotion], db: Session = Depends(get_db)):
    return _save_promos(db, promos)


@router.post("/internal/loans/{loan_number}/receipts/reset", dependencies=[Depends(auth.verify_internal_key)])
def internal_reset_receipt(loan_number: str, payload: ReceiptReset, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    n = db.query(ConditionReceipt).filter(ConditionReceipt.loan_id == loan.id,
                                          ConditionReceipt.title_key == title_key(payload.title)).delete()
    db.commit()
    return {"status": "ok", "removed": n}


@router.get("/internal/loans/{loan_number}/receipts", dependencies=[Depends(auth.verify_internal_key)])
def internal_list_receipts(loan_number: str, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    return [{"title_key": r.title_key, "document_id": r.document_id,
             "received_at": r.received_at.isoformat() if r.received_at else None}
            for r in db.query(ConditionReceipt).filter(ConditionReceipt.loan_id == loan.id).all()]
