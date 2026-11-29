import os
import secrets

from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from models import Worker, Company, Workflow
from users import User
from dependencies import require_roles

from worker_registration import (
    register_worker,
    approve_worker_registration,
    reject_worker_registration,
)

router = APIRouter(prefix="/employees", tags=["Employees"])


# ============================
# BOT REGISTRATION SECURITY
# ============================

class BotWorkerRegistration(BaseModel):
    company_name_or_code: str
    workflow_name: str
    employee_id: str
    full_name: str
    phone: str
    telegram_user_id: str


def verify_bot_secret(
    x_attendpro_bot_secret: str = Header(default=""),
):
    expected = os.getenv("ATTENDPRO_BOT_SECRET")

    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Bot registration secret is not configured",
        )

    if not secrets.compare_digest(
        x_attendpro_bot_secret,
        expected,
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized bot request",
        )


# ============================
# TELEGRAM WORKER REGISTRATION
# ============================

@router.post("/register-from-bot")
def register_employee_from_bot(
    data: BotWorkerRegistration,
    db: Session = Depends(get_db),
    _: None = Depends(verify_bot_secret),
):
    try:
        result = register_worker(
            db,
            company_name_or_code=data.company_name_or_code,
            workflow_name=data.workflow_name,
            employee_id=data.employee_id,
            full_name=data.full_name,
            phone=data.phone,
            telegram_user_id=data.telegram_user_id,
        )

        return result

    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )


# ============================
# WORKFLOW ADMIN CHECK
# ============================

def _check_workflow_admin(db: Session, admin: User):

    if admin.workflow_id is None or admin.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Workflow Admin account is not assigned to a workflow",
        )

    workflow = db.query(Workflow).filter(
        Workflow.id == admin.workflow_id,
        Workflow.company_id == admin.company_id,
        Workflow.is_active.is_(True),
    ).first()

    if workflow is None:
        raise HTTPException(
            status_code=403,
            detail="Your workflow is inactive or unavailable",
        )

    company = db.query(Company).filter(
        Company.id == admin.company_id,
        Company.is_active.is_(True),
        Company.is_approved.is_(True),
    ).first()

    if company is None:
        raise HTTPException(
            status_code=403,
            detail="Your company is inactive or not approved",
        )


# ============================
# PENDING EMPLOYEES
# ============================

@router.get("/pending")
def get_pending_employees(
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("WORKFLOW_ADMIN")),
):

    _check_workflow_admin(db, admin)

    workers = (
        db.query(Worker)
        .filter(
            Worker.company_id == admin.company_id,
            Worker.workflow_id == admin.workflow_id,
            Worker.is_approved.is_(False),
            Worker.is_active.is_(True),
        )
        .order_by(Worker.created_at.desc())
        .all()
    )

    return {
        "success": True,
        "count": len(workers),
        "employees": [
            {
                "worker_id": worker.id,
                "attendpro_id": worker.attendpro_id,
                "employee_id": worker.employee_id,
                "full_name": worker.full_name,
                "phone": worker.phone,
                "workflow_id": worker.workflow_id,
                "created_at": worker.created_at,
            }
            for worker in workers
        ],
    }


# ============================
# APPROVE EMPLOYEE
# ============================

@router.post("/{worker_id}/approve")
def approve_employee(
    worker_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("WORKFLOW_ADMIN")),
):

    _check_workflow_admin(db, admin)

    try:
        return approve_worker_registration(
            db,
            worker_id=worker_id,
            admin_user=admin,
        )

    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )


# ============================
# REJECT EMPLOYEE
# ============================

@router.post("/{worker_id}/reject")
def reject_employee(
    worker_id: int,
    rejection_reason: str,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("WORKFLOW_ADMIN")),
):

    _check_workflow_admin(db, admin)

    try:
        return reject_worker_registration(
            db,
            worker_id=worker_id,
            admin_user=admin,
            rejection_reason=rejection_reason,
        )

    except PermissionError as exc:
        raise HTTPException(
            status_code=403,
            detail=str(exc),
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )
