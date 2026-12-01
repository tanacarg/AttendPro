
import os
import logging

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from models import Worker
from attendance import record_attendance


logger = logging.getLogger("attendpro.attendance_api")

router = APIRouter(
    prefix="/attendance",
    tags=["Attendance"],
)

BOT_SECRET = os.getenv("ATTENDPRO_BOT_SECRET", "")


# =========================================================
# REQUEST SCHEMA
# =========================================================

class AttendanceRequest(BaseModel):
    telegram_user_id: str = Field(
        min_length=1,
        max_length=100
    )

    session_name: str = Field(
        pattern="^(morning|afternoon)$"
    )

    latitude: float = Field(
        ge=-90,
        le=90
    )

    longitude: float = Field(
        ge=-180,
        le=180
    )

    project_id: int = Field(
        gt=0
    )

    signature_data: str = Field(
        min_length=20,
        max_length=500_000
    )

    gps_accuracy: float | None = Field(
        default=None,
        ge=0
    )


# =========================================================
# BOT AUTHENTICATION
# =========================================================

def verify_bot_secret(
    x_attendpro_bot_secret: str | None = Header(
        default=None,
        alias="X-AttendPro-Bot-Secret"
    )
):
    """
    Verify requests coming from the authorized AttendPro bot.
    """

    if not BOT_SECRET:
        logger.error(
            "ATTENDPRO_BOT_SECRET is missing from environment"
        )

        raise HTTPException(
            status_code=503,
            detail="Attendance service authentication is not configured."
        )

    if not x_attendpro_bot_secret:
        raise HTTPException(
            status_code=401,
            detail="Missing bot authentication header."
        )

    if x_attendpro_bot_secret != BOT_SECRET:
        raise HTTPException(
            status_code=403,
            detail="Invalid bot authentication."
        )

    return True


# =========================================================
# SUBMIT ATTENDANCE
# =========================================================

@router.post("/submit")
def submit_attendance(
    data: AttendanceRequest,
    db: Session = Depends(get_db),
    _: bool = Depends(verify_bot_secret)
):
    """
    Submit worker attendance through the Telegram bot.

    Required:
    - Approved and active worker
    - Valid project
    - GPS coordinates
    - Morning or afternoon session
    - Signature
    - Bot authentication
    """

    # -----------------------------------------------------
    # 1. Find the worker by Telegram ID
    # -----------------------------------------------------

    worker = (
        db.query(Worker)
        .filter(
            Worker.telegram_user_id == data.telegram_user_id,
            Worker.is_active.is_(True),
            Worker.is_approved.is_(True)
        )
        .first()
    )

    if not worker:
        raise HTTPException(
            status_code=403,
            detail="Worker is not registered, approved, or active."
        )

    # -----------------------------------------------------
    # 2. Submit attendance to attendance.py
    # -----------------------------------------------------

    try:

        result = record_attendance(
            db=db,
            worker_id=worker.id,
            session_name=data.session_name,
            latitude=data.latitude,
            longitude=data.longitude,
            project_id=data.project_id,
            signature_data=data.signature_data,
            gps_accuracy=data.gps_accuracy,
            biometric_verified=False
        )

        return {
            "success": True,
            "message": "Attendance recorded successfully.",
            "worker_id": worker.id,
            "employee_id": getattr(worker, "employee_id", None),
            "attendance": result
        }

    except ValueError as exc:

        error_message = str(exc)

        logger.warning(
            "Attendance validation failed for worker %s: %s",
            worker.id,
            error_message
        )

        if "already recorded" in error_message.lower():
            raise HTTPException(
                status_code=409,
                detail=error_message
            )

        raise HTTPException(
            status_code=400,
            detail=error_message
        )

    except HTTPException:
        raise

    except Exception:

        logger.exception(
            "Unexpected attendance submission error for worker %s",
            worker.id
        )

        raise HTTPException(
            status_code=500,
            detail="Attendance submission failed. Please try again later."
        )
