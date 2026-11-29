
import os
import secrets

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Header,
)
from pydantic import BaseModel, Field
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


router = APIRouter(
    prefix="/employees",
    tags=["Employees"],
)


# =========================================================
# BOT REGISTRATION REQUEST SCHEMA
# =========================================================

class BotWorkerRegistrationRequest(BaseModel):
    company_name_or_code: str = Field(
        min_length=1,
        max_length=200,
    )

    workflow_name: str = Field(
        min_length=1,
        max_length=150,
    )

    employee_id: str = Field(
        min_length=1,
        max_length=80,
    )

    full_name: str = Field(
        min_length=2,
        max_length=150,
    )

    phone: str = Field(
        min_length=7,
        max_length=30,
    )

    telegram_user_id: str = Field(
        min_length=1,
        max_length=30,
    )


# =========================================================
# BOT SECURITY
# =========================================================

def verify_attendpro_bot_secret(
    x_attendpro_bot_secret: str = Header(
        default="",
        alias="X-AttendPro-Bot-Secret",
    ),
):
    """
    Verify that the request comes from the authorized AttendPro bot.

    ATTENDPRO_BOT_SECRET must be configured on the backend.
    """

    expected_secret = os.getenv("ATTENDPRO_BOT_SECRET")

    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="Bot registration security is not configured.",
        )

    if not secrets.compare_digest(
        str(x_attendpro_bot_secret),
        str(expected_secret),
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized Bot request.",
        )

    return True


# =========================================================
# WORKFLOW ADMIN VALIDATION
# =========================================================

def _check_workflow_admin(
    db: Session,
    admin: User,
):
    if (
        admin.workflow_id is None
        or admin.company_id is None
    ):
        raise HTTPException(
            status_code=403,
            detail=(
                "Workflow Admin account is not "
                "assigned to a workflow."
            ),
        )

    workflow = (
        db.query(Workflow)
        .filter(
            Workflow.id == admin.workflow_id,
            Workflow.company_id == admin.company_id,
            Workflow.is_active.is_(True),
        )
        .first()
    )

    if workflow is None:
        raise HTTPException(
            status_code=403,
            detail="Your workflow is inactive or unavailable.",
        )

    company = (
        db.query(Company)
        .filter(
            Company.id == admin.company_id,
            Company.is_active.is_(True),
            Company.is_approved.is_(True),
        )
        .first()
    )

    if company is None:
        raise HTTPException(
            status_code=403,
            detail=(
                "Your company is inactive "
                "or not approved."
            ),
        )


# =========================================================
# BOT WORKER REGISTRATION ENDPOINT
# =========================================================

@router.post("/register-from-bot")
def register_worker_from_bot(
    payload: BotWorkerRegistrationRequest,
    db: Session = Depends(get_db),
    bot_verified: bool = Depends(
        verify_attendpro_bot_secret
    ),
):
    """
    Register a worker through the AttendPro Telegram bot.

    The Bot must obtain telegram_user_id from the actual
    Telegram update and send it through the protected API.

    New workers remain pending until Workflow Admin approval.
    """

    try:
        result = register_worker(
            db,

            company_name_or_code=(
                payload.company_name_or_code
            ),

            workflow_name=(
                payload.workflow_name
            ),

            employee_id=(
                payload.employee_id
            ),

            full_name=(
                payload.full_name
            ),

            phone=(
                payload.phone
            ),

            telegram_user_id=(
                payload.telegram_user_id
            ),

            photo_url=None,
        )

        return result

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except Exception:
        db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Worker registration failed.",
        )


# =========================================================
# GET PENDING EMPLOYEES
# =========================================================

@router.get("/pending")
def get_pending_employees(
    db: Session = Depends(get_db),
    admin: User = Depends(
        require_roles("WORKFLOW_ADMIN")
    ),
):
    _check_workflow_admin(
        db,
        admin,
    )

    workers = (
        db.query(Worker)
        .filter(
            Worker.company_id == admin.company_id,
            Worker.workflow_id == admin.workflow_id,
            Worker.is_approved.is_(False),
            Worker.is_active.is_(True),
        )
        .order_by(
            Worker.created_at.desc()
        )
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


# =========================================================
# APPROVE EMPLOYEE REGISTRATION
# =========================================================

@router.post("/{worker_id}/approve")
def approve_employee(
    worker_id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(
        require_roles("WORKFLOW_ADMIN")
    ),
):
    _check_workflow_admin(
        db,
        admin,
    )

    try:
        result = approve_worker_registration(
            db,
            worker_id=worker_id,
            admin_user=admin,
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


# =========================================================
# REJECT EMPLOYEE REGISTRATION
# =========================================================

@router.post("/{worker_id}/reject")
def reject_employee(
    worker_id: int,
    rejection_reason: str,
    db: Session = Depends(get_db),
    admin: User = Depends(
        require_roles("WORKFLOW_ADMIN")
    ),
):
    _check_workflow_admin(
        db,
        admin,
    )

    try:
        result = reject_worker_registration(
            db,
            worker_id=worker_id,
            admin_user=admin,
            rejection_reason=rejection_reason,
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
