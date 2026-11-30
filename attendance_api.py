
import os

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from models import Worker
from attendance import record_attendance

router = APIRouter(
    prefix="/attendance",
    tags=["Attendance"],
)

ATTENDPRO_BOT_SECRET = os.getenv("ATTENDPRO_BOT_SECRET")


class AttendanceRequest(BaseModel):
    telegram_user_id: str
    session_name: str = Field(pattern="^(morning|afternoon)$")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    project_id: int
    signature_data: str
    gps_accuracy: float | None = None


def verify_bot_secret(
    x_attendpro_bot_secret: str = Header(default=None),
):
    if (
        not ATTENDPRO_BOT_SECRET
        or x_attendpro_bot_secret != ATTENDPRO_BOT_SECRET
    ):
        raise HTTPException(
            status_code=403,
            detail="Invalid bot authorization",
        )


@router.post("/submit")
def submit_attendance(
    data: AttendanceRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_bot_secret),
):
    worker = db.query(Worker).filter(
        Worker.telegram_user_id == data.telegram_user_id,
        Worker.is_active.is_(True),
        Worker.is_approved.is_(True),
    ).first()

    if not worker:
        raise HTTPException(
            status_code=403,
            detail="Approved worker not found",
        )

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
        )

        return {
            "success": True,
            "message": "Attendance recorded successfully",
            "data": result,
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Attendance recording failed",
        )
