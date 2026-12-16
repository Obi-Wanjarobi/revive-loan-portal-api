"""
Revive Capital Client Portal — backend API.

Three doors into the same filing cabinet:
  /auth/*      — borrower self-registration + login
  /me/*        — a logged-in borrower reading their OWN loan folder
  /internal/*  — Pulse CRM pushing loan updates in (staff-only, API-key locked)
"""
import os
from datetime import datetime
from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Form
from fastapi.responses import Response, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import or_

import models, schemas, auth, approval_sync, campaign, portal_docs, admin_dashboard
import invite  # automatic client-portal invite when Pulse starts an application
import broker_portal  # Pulse Broker Portal: registers its tables before create_all
from database import engine, get_db, Base

Base.metadata.create_all(bind=engine)  # MVP: auto-create tables. Move to Alembic migrations once this is live.

app = FastAPI(title="Revive Capital Client Portal API")
app.include_router(broker_portal.router)

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15MB per file — plenty for a scanned PDF, keeps Postgres storage sane

cors_origins = os.environ.get("CORS_ORIGINS", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in cors_origins.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


# ============================================================
# AUTH — borrower self-registration & login
# ============================================================

@app.post("/auth/register", response_model=schemas.TokenResponse)
def register(payload: schemas.RegisterRequest, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == payload.loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="We couldn't find that loan number. Double-check it and try again.")

    if loan.borrower_email.lower() != payload.email.lower():
        raise HTTPException(status_code=400, detail="That email doesn't match the one on file for this loan.")

    existing = db.query(models.Borrower).filter(models.Borrower.loan_id == loan.id).first()
    if existing:
        raise HTTPException(status_code=400, detail="An account already exists for this loan. Try logging in instead.")

    borrower = models.Borrower(
        loan_id=loan.id,
        email=payload.email.lower(),
        password_hash=auth.hash_password(payload.password),
    )
    db.add(borrower)
    db.commit()
    db.refresh(borrower)

    token = auth.create_access_token(borrower.id)
    return schemas.TokenResponse(access_token=token)


@app.post("/auth/login", response_model=schemas.TokenResponse)
def login(payload: schemas.LoginRequest, db: Session = Depends(get_db)):
    borrower = db.query(models.Borrower).filter(models.Borrower.email == payload.email.lower()).first()
    if not borrower or not auth.verify_password(payload.password, borrower.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    token = auth.create_access_token(borrower.id)
    return schemas.TokenResponse(access_token=token)


# ============================================================
# ME — a logged-in borrower viewing their own loan
# ============================================================

@app.get("/me/loan", response_model=schemas.LoanOut)
def my_loan(current_borrower: models.Borrower = Depends(auth.get_current_borrower), db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.id == current_borrower.loan_id).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Loan not found.")
    return loan


@app.post("/me/documents", response_model=schemas.DocumentOut)
async def upload_my_document(
    file: UploadFile = File(...),
    doc_type: str = Form(None),
    current_borrower: models.Borrower = Depends(auth.get_current_borrower),
    db: Session = Depends(get_db),
):
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That file is too large — please keep uploads under 15MB.")
    doc = models.Document(
        loan_id=current_borrower.loan_id,
        filename=file.filename,
        content_type=file.content_type,
        data=content,
        uploaded_by_role="borrower",
        uploaded_by_name=None,
        doc_type=doc_type,
        status="pending",
    )
    db.add(doc)
    db.add(models.ActivityEvent(loan_id=current_borrower.loan_id, text=f"You uploaded {file.filename}"))
    db.commit()
    db.refresh(doc)
    portal_docs.export_now(doc.id)          # copy to the borrower's OneDrive folder + alert Jay
    return doc


@app.get("/me/documents", response_model=list[schemas.DocumentOut])
def list_my_documents(current_borrower: models.Borrower = Depends(auth.get_current_borrower), db: Session = Depends(get_db)):
    return (
        db.query(models.Document)
        .filter(models.Document.loan_id == current_borrower.loan_id)
        .order_by(models.Document.created_at.desc())
        .all()
    )


@app.post("/me/form1003", response_model=schemas.Form1003Out)
def save_my_1003(payload: schemas.Form1003In, current_borrower: models.Borrower = Depends(auth.get_current_borrower), db: Session = Depends(get_db)):
    form = db.query(models.Form1003).filter(models.Form1003.loan_id == current_borrower.loan_id).first()
    if not form:
        form = models.Form1003(loan_id=current_borrower.loan_id, data={})
        db.add(form)
    form.data = payload.data
    if payload.submit:
        form.status = "submitted"
        form.submitted_at = datetime.utcnow()
        db.add(models.ActivityEvent(loan_id=current_borrower.loan_id, text="You submitted your loan application (1003)"))
    db.commit()
    db.refresh(form)
    return form


@app.get("/me/form1003", response_model=schemas.Form1003Out)
def get_my_1003(current_borrower: models.Borrower = Depends(auth.get_current_borrower), db: Session = Depends(get_db)):
    form = db.query(models.Form1003).filter(models.Form1003.loan_id == current_borrower.loan_id).first()
    if not form:
        return schemas.Form1003Out(data={}, status="draft", submitted_at=None, updated_at=None)
    return form


# ============================================================
# ADMIN — you (the owner), can log in and view ANY loan by number
# ============================================================

@app.post("/admin/login", response_model=schemas.TokenResponse)
def admin_login(payload: schemas.AdminLoginRequest):
    if not auth.ADMIN_EMAIL or not auth.ADMIN_PASSWORD_HASH:
        raise HTTPException(status_code=503, detail="Admin login isn't configured yet.")
    if payload.email.lower() != auth.ADMIN_EMAIL.lower():
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if not auth.verify_password(payload.password, auth.ADMIN_PASSWORD_HASH):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    token = auth.create_admin_token()
    return schemas.TokenResponse(access_token=token)


@app.get("/admin/loans", dependencies=[Depends(auth.get_current_admin)])
def admin_list_loans(db: Session = Depends(get_db)):
    loans = db.query(models.Loan).all()
    return [{"loan_number": l.loan_number, "borrower_name": l.borrower_name, "borrower_email": l.borrower_email, "stage": l.stage} for l in loans]


@app.get("/admin/loans/{loan_number}", response_model=schemas.AdminLoanOut, dependencies=[Depends(auth.get_current_admin)])
def admin_get_loan(loan_number: str, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="No loan found with that number.")
    return loan


# ============================================================
# INTERNAL — Pulse CRM pushes updates here (API-key locked, never exposed to borrowers)
# ============================================================

@app.post("/internal/loans/upsert", response_model=schemas.LoanOut, dependencies=[Depends(auth.verify_internal_key)])
def upsert_loan(payload: schemas.LoanUpsert, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == payload.loan_number).first()
    is_new = loan is None
    if not loan:
        loan = models.Loan(loan_number=payload.loan_number)
        db.add(loan)

    for field, value in payload.dict(exclude_unset=True).items():
        setattr(loan, field, value)

    db.commit()
    db.refresh(loan)
    if is_new:   # Pulse just started this application -> the borrower gets their portal invite, once (invite.py)
        try:
            invite.on_new_loan(db, loan)
        except Exception:
            pass   # an invite problem must never fail the loan push
        db.refresh(loan)
    return loan


@app.post("/internal/loans/{loan_number}/renumber", dependencies=[Depends(auth.verify_internal_key)])
def renumber_loan(loan_number: str, payload: dict, db: Session = Depends(get_db)):
    """Pulse gives a file its RC number (Boss 2026-12-15: every loan carries an RC number). The SAME portal loan keeps its
    borrower account, documents, conditions and invite record - only the number changes. Never emails anyone."""
    new = str((payload or {}).get("new_number") or "").strip()
    import re as _re
    if not _re.match(r"^RC-\d{4,8}$", new):
        raise HTTPException(status_code=400, detail="new_number must look like RC-100123.")
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    if new == loan_number:
        return {"status": "unchanged", "loan_number": new}
    if db.query(models.Loan).filter(models.Loan.loan_number == new).first():
        raise HTTPException(status_code=409, detail="That RC number is already on another loan.")
    loan.loan_number = new
    for model in (models.PortalInvite, models.CampaignSend):
        for row in db.query(model).filter(model.loan_number == loan_number).all():
            row.loan_number = new
    db.commit()
    return {"status": "renumbered", "from": loan_number, "loan_number": new}


@app.get("/internal/loans/{loan_number}/invite", dependencies=[Depends(auth.verify_internal_key)])
def invite_status(loan_number: str, db: Session = Depends(get_db)):
    return invite.status(db, loan_number)


@app.post("/internal/loans/{loan_number}/invite", dependencies=[Depends(auth.verify_internal_key)])
def invite_resend(loan_number: str, db: Session = Depends(get_db)):
    """Staff ask for the invite to go out (again). Same safety rules; a borrower who already has an account is not emailed."""
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    return invite.invite(db, loan, force=True)


@app.post("/internal/loans/{loan_number}/conditions", dependencies=[Depends(auth.verify_internal_key)])
def sync_conditions(loan_number: str, conditions: list[schemas.ConditionUpsert], db: Session = Depends(get_db)):
    """Replaces the full condition list for a loan — simplest way for Pulse to stay authoritative."""
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")

    # Guard: an empty push must not wipe conditions that came from the lender approval.
    if not conditions and db.query(models.Condition).filter(models.Condition.loan_id == loan.id).count():
        return {"status": "skipped_empty", "count": 0}

    db.query(models.Condition).filter(models.Condition.loan_id == loan.id).delete()
    for c in conditions:
        db.add(models.Condition(loan_id=loan.id, title=c.title, detail=c.detail, done=c.done))
    db.commit()
    return {"status": "ok", "count": len(conditions)}


# ---------- Branded client email campaign (Microsoft 365 / Graph) ----------
@app.get("/u", response_class=HTMLResponse)
def unsubscribe(e: str = "", t: str = "", db: Session = Depends(get_db)):
    """Public one-click unsubscribe (link in every campaign email)."""
    email = (e or "").strip().lower()
    ok = bool(email) and campaign.hmac.compare_digest(t or "", campaign.unsub_token(email))
    if ok and not db.query(models.EmailSuppression).filter(models.EmailSuppression.email == email).first():
        db.add(models.EmailSuppression(email=email, reason="unsubscribe link")); db.commit()
    msg = "You've been unsubscribed from Revive Capital marketing emails." if ok else "This unsubscribe link is invalid or expired."
    return HTMLResponse(f"<html><body style='font-family:Arial;padding:40px;color:#1B2A4A'><h2>Revive Capital</h2><p>{msg}</p>"
                        "<p>Questions about your loan? Call 949-735-0829.</p></body></html>")


@app.get("/admin/campaign/recipients", dependencies=[Depends(auth.get_current_admin)])
def campaign_recipients(db: Session = Depends(get_db)):
    recips, skipped = campaign.recipients(db)
    return {"campaign": campaign.CAMPAIGN_ID, "approved": campaign.approved(), "count": len(recips),
            "recipients": recips, "skipped": skipped}


@app.get("/admin/campaign/preview", response_class=HTMLResponse, dependencies=[Depends(auth.get_current_admin)])
def campaign_preview(loan: str, db: Session = Depends(get_db)):
    recips, _ = campaign.recipients(db)
    r = next((x for x in recips if x["loan"] == loan), None)
    if not r:
        raise HTTPException(status_code=404, detail="Loan not in this campaign's recipient list.")
    return HTMLResponse(campaign.render(r))


@app.post("/admin/campaign/test", dependencies=[Depends(auth.get_current_admin)])
def campaign_test(to: str, loan: str = ""):
    try:
        return campaign.send_test(to, loan or None)
    except Exception as ex:
        raise HTTPException(status_code=400, detail=str(ex)[:300])


@app.post("/admin/campaign/send", dependencies=[Depends(auth.get_current_admin)])
def campaign_send(dry_run: bool = True, limit: int = 0, loans: str = ""):
    if not dry_run and not campaign.approved():
        raise HTTPException(status_code=403, detail="Blocked: set CAMPAIGN_APPROVED=yes in Railway once consent and the license line are cleared.")
    import threading
    threading.Thread(target=campaign.run, kwargs={"dry_run": dry_run, "limit": limit or None,
                     "only_loans": [x for x in loans.split(",") if x] or None}, daemon=True).start()
    return {"status": "started", "dry_run": dry_run, "check": "/admin/campaign/status"}


@app.get("/admin/campaign/status", dependencies=[Depends(auth.get_current_admin)])
def campaign_status():
    return {**campaign.STATUS, "approved": campaign.approved()}


# ---------- Automatic approval-conditions sync (OneDrive -> portal) ----------
@app.on_event("startup")
def _start_approval_sync():
    approval_sync.start_scheduler()
    portal_docs.start_scheduler()


# ---------- Owner dashboard ----------
@app.get("/admin/overview", dependencies=[Depends(auth.get_current_admin)])
def admin_overview(db: Session = Depends(get_db)):
    return admin_dashboard.overview(db)


@app.get("/admin/settings/comp", dependencies=[Depends(auth.get_current_admin)])
def admin_get_comp(db: Session = Depends(get_db)):
    return admin_dashboard.get_settings(db)


@app.put("/admin/settings/comp", dependencies=[Depends(auth.get_current_admin)])
def admin_put_comp(value: dict, db: Session = Depends(get_db)):
    return admin_dashboard.save_settings(db, value)


@app.delete("/admin/loans/{loan_number}", dependencies=[Depends(auth.get_current_admin)])
def admin_delete_loan(loan_number: str, confirm: str = "", db: Session = Depends(get_db)):
    code, msg = admin_dashboard.delete_loan(db, loan_number, confirm)
    if code != 200:
        raise HTTPException(status_code=code, detail=msg)
    return {"status": "deleted", "detail": msg}


@app.get("/admin/deleted", dependencies=[Depends(auth.get_current_admin)])
def admin_deleted(db: Session = Depends(get_db)):
    return [{"loan_number": d.loan_number, "borrower": (d.data or {}).get("borrower_name"), "deleted_at": d.deleted_at}
            for d in db.query(models.DeletedLoan).order_by(models.DeletedLoan.deleted_at.desc()).all()]


@app.post("/admin/deleted/{loan_number}/restore", dependencies=[Depends(auth.get_current_admin)])
def admin_restore(loan_number: str, db: Session = Depends(get_db)):
    code, msg = admin_dashboard.restore_loan(db, loan_number)
    if code != 200:
        raise HTTPException(status_code=code, detail=msg)
    return {"status": "restored"}


# ---------- Portal uploads: admin view + OneDrive export ----------
@app.get("/admin/loans/{loan_number}/documents", dependencies=[Depends(auth.get_current_admin)])
def admin_list_documents(loan_number: str, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    docs = db.query(models.Document).filter(models.Document.loan_id == loan.id).order_by(models.Document.created_at.desc()).all()
    ex = {e.document_id: e for e in db.query(models.DocumentExport).filter(models.DocumentExport.document_id.in_([d.id for d in docs])).all()} if docs else {}
    return [{"id": d.id, "filename": d.filename, "doc_type": d.doc_type, "uploaded_by_role": d.uploaded_by_role,
             "created_at": d.created_at, "size": len(d.data or b""),
             "onedrive_path": ex[d.id].onedrive_path if d.id in ex else None,
             "onedrive_url": ex[d.id].web_url if d.id in ex else None} for d in docs]


@app.get("/admin/documents/{document_id}/download", dependencies=[Depends(auth.get_current_admin)])
def admin_download_document(document_id: str, db: Session = Depends(get_db)):
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return Response(content=doc.data, media_type=doc.content_type or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{doc.filename}"'})


@app.post("/admin/portal-docs/sweep", dependencies=[Depends(auth.get_current_admin)])
def admin_portal_docs_sweep():
    if not portal_docs.enabled():
        raise HTTPException(status_code=400, detail="OneDrive export is off or not configured.")
    import threading
    threading.Thread(target=portal_docs.sweep, daemon=True).start()
    return {"status": "started", "check": "/admin/portal-docs/status"}


@app.get("/admin/portal-docs/status", dependencies=[Depends(auth.get_current_admin)])
def admin_portal_docs_status():
    return {**portal_docs.STATUS, "enabled": portal_docs.enabled()}


@app.get("/admin/approval-sync/status", dependencies=[Depends(auth.get_current_admin)])
def approval_sync_status():
    return {**approval_sync.STATUS, "enabled": approval_sync.enabled()}


@app.post("/admin/approval-sync/run", dependencies=[Depends(auth.get_current_admin)])
def approval_sync_run(dry_run: bool = True):
    """Run now. dry_run=true (default) shows what would change without writing."""
    if not approval_sync.enabled():
        raise HTTPException(status_code=400, detail="Approval sync is not configured (MS_TENANT_ID / MS_CLIENT_ID / MS_CLIENT_SECRET).")
    import threading
    threading.Thread(target=approval_sync.run_once, kwargs={"dry_run": dry_run}, daemon=True).start()
    return {"status": "started", "dry_run": dry_run, "check": "/admin/approval-sync/status"}


@app.get("/internal/loans", dependencies=[Depends(auth.verify_internal_key)])
def internal_list_loans(db: Session = Depends(get_db)):
    """Lightweight list so the approval-sync script can match OneDrive folders to loans."""
    loans = db.query(models.Loan).all()
    return [{"loan_number": l.loan_number, "borrower_name": l.borrower_name,
             "property_address": l.property_address, "stage": l.stage} for l in loans]


@app.post("/internal/loans/{loan_number}/conditions/approval", dependencies=[Depends(auth.verify_internal_key)])
def sync_conditions_from_approval(loan_number: str, payload: schemas.ApprovalConditionsIn, db: Session = Depends(get_db)):
    """Merge conditions from the latest lender approval PDF.
    - On the new approval and not on file  -> added as open
    - On file, missing from the new approval -> marked cleared (borrower sees the checkmark)
    - Previously cleared but back on the approval -> reopened
    """
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    if not payload.conditions:
        raise HTTPException(status_code=400, detail="No conditions in payload; nothing changed.")

    result = approval_sync.merge_approval(db, loan, [{"title": c.title, "detail": c.detail} for c in payload.conditions],
                                          payload.approval_date)
    return {"status": "ok", **result}


@app.post("/internal/loans/{loan_number}/activity", dependencies=[Depends(auth.verify_internal_key)])
def add_activity(loan_number: str, payload: schemas.ActivityCreate, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    db.add(models.ActivityEvent(loan_id=loan.id, text=payload.text))
    db.commit()
    return {"status": "ok"}


@app.post("/internal/loans/{loan_number}/documents", response_model=schemas.DocumentOut, dependencies=[Depends(auth.verify_internal_key)])
async def internal_upload_document(
    loan_number: str,
    file: UploadFile = File(...),
    uploaded_by_role: str = Form(...),   # "lo" | "processor" | "admin"
    uploaded_by_name: str = Form(None),
    doc_type: str = Form(None),
    db: Session = Depends(get_db),
):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="That file is too large — please keep uploads under 15MB.")
    doc = models.Document(
        loan_id=loan.id,
        filename=file.filename,
        content_type=file.content_type,
        data=content,
        uploaded_by_role=uploaded_by_role,
        uploaded_by_name=uploaded_by_name,
        doc_type=doc_type,
        status="pending",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


@app.get("/internal/loans/{loan_number}/documents", response_model=list[schemas.DocumentOut], dependencies=[Depends(auth.verify_internal_key)])
def internal_list_documents(loan_number: str, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    return (
        db.query(models.Document)
        .filter(models.Document.loan_id == loan.id)
        .order_by(models.Document.created_at.desc())
        .all()
    )


@app.get("/internal/documents/{document_id}/download", dependencies=[Depends(auth.verify_internal_key)])
def internal_download_document(document_id: str, db: Session = Depends(get_db)):
    """Pulse fetches the raw file bytes here to feed into Doc Intelligence for AI review."""
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    return Response(content=doc.data, media_type=doc.content_type or "application/octet-stream",
                     headers={"Content-Disposition": f'inline; filename="{doc.filename}"'})


@app.patch("/internal/documents/{document_id}/status", dependencies=[Depends(auth.verify_internal_key)])
def internal_mark_document_status(document_id: str, status_value: str = Form(...), db: Session = Depends(get_db)):
    """Pulse calls this after running a document through Doc Intelligence, so the portal/CRM both know it's been reviewed."""
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    doc.status = status_value
    db.commit()
    return {"status": "ok"}


@app.get("/internal/loans/{loan_number}/form1003", response_model=schemas.Form1003Out, dependencies=[Depends(auth.verify_internal_key)])
def internal_get_1003(loan_number: str, db: Session = Depends(get_db)):
    loan = db.query(models.Loan).filter(models.Loan.loan_number == loan_number).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Unknown loan number.")
    form = db.query(models.Form1003).filter(models.Form1003.loan_id == loan.id).first()
    if not form:
        return schemas.Form1003Out(data={}, status="draft", submitted_at=None, updated_at=None)
    return form


# ============================================================
# PULSE PIPELINE SNAPSHOT — durable server-side backup of Pulse's
# entire in-browser LOANS + CONTACTS object. Pulse's own UI previously
# had NO server-side copy of this data at all — only localStorage.
# This makes every autosave durable, regardless of what happens to any
# one browser/device. Guarded by the same INTERNAL_API_KEY Pulse
# already uses for portal sync — no new credential to manage.
# ============================================================

@app.post("/internal/pulse/snapshot", dependencies=[Depends(auth.verify_internal_key)])
def save_pulse_snapshot(payload: dict, db: Session = Depends(get_db)):
    key = payload.get("key", "pipeline")
    data = payload.get("data")
    if data is None:
        raise HTTPException(status_code=422, detail="Missing 'data' field.")
    snap = db.query(models.PulseSnapshot).filter(models.PulseSnapshot.key == key).first()
    if not snap:
        snap = models.PulseSnapshot(key=key, data=data)
        db.add(snap)
    else:
        snap.data = data
    db.commit()
    db.refresh(snap)
    return {"status": "ok", "key": key, "updated_at": snap.updated_at}


@app.get("/internal/pulse/snapshot", dependencies=[Depends(auth.verify_internal_key)])
def get_pulse_snapshot(key: str = "pipeline", db: Session = Depends(get_db)):
    snap = db.query(models.PulseSnapshot).filter(models.PulseSnapshot.key == key).first()
    if not snap:
        return {"key": key, "data": None, "updated_at": None}
    return {"key": key, "data": snap.data, "updated_at": snap.updated_at}
