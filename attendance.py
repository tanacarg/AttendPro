
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from models import Attendance, Worker, Project
from gps import check_project_distance


ETHIOPIA_TZ = ZoneInfo("Africa/Addis_Ababa")


def record_attendance(
    db: Session,
    worker_id: int,
    session_name: str,
    latitude: float,
    longitude: float,
    project_id: int,
    signature_data: str,
    gps_accuracy: float | None = None,
    biometric_verified: bool = False,
):
    # Validate session
    if session_name not in ("morning", "afternoon"):
        raise ValueError("Invalid attendance session")

    # Validate signature
    if not signature_data or not isinstance(signature_data, str):
        raise ValueError("Digital signature is required")

    if len(signature_data) > 500_000:
        raise ValueError("Signature data is too large")

    # Validate GPS accuracy
    if gps_accuracy is not None and gps_accuracy < 0:
        raise ValueError("Invalid GPS accuracy")

    # Validate coordinates
    if not (-90 <= latitude <= 90):
        raise ValueError("Invalid latitude")

    if not (-180 <= longitude <= 180):
        raise ValueError("Invalid longitude")

    # Get approved and active worker
    worker = db.query(Worker).filter(
        Worker.id == worker_id,
        Worker.is_active.is_(True),
        Worker.is_approved.is_(True),
    ).first()

    if not worker:
        raise ValueError("Approved active worker not found")

    # Verify project belongs to the worker's company
    project = db.query(Project).filter(
        Project.id == project_id,
        Project.company_id == worker.company_id,
        Project.is_active.is_(True),
    ).first()

    if not project:
        raise ValueError("Project not found for this company")

    # Ethiopian local date
    now_utc = datetime.now(timezone.utc)
    today_ethiopia = now_utc.astimezone(ETHIOPIA_TZ).date()

    # Prevent duplicate attendance for the same session and date
    existing = db.query(Attendance).filter(
        Attendance.worker_id == worker.id,
        Attendance.attendance_date == today_ethiopia,
        Attendance.session == session_name,
    ).first()

    if existing:
        raise ValueError(
            "Attendance already recorded for this session"
        )

    # Project GPS locations
    locations = [
        {
            "latitude": point.latitude,
            "longitude": point.longitude,
            "label": point.label,
        }
        for point in project.locations
    ]

    if not locations:
        raise ValueError("Project GPS locations are not configured")

    # Calculate GPS distance
    distance_result = check_project_distance(
        latitude,
        longitude,
        locations,
    )

    # Create attendance record
    record = Attendance(
        worker_id=worker.id,
        attendance_type="site",
        project_id=project.id,
        office_location_id=None,
        session=session_name,
        attendance_date=today_ethiopia,
        recorded_at=now_utc,
        latitude=latitude,
        longitude=longitude,
        gps_accuracy=gps_accuracy,
        distance_meters=distance_result["distance_meters"],
        gps_alert=distance_result["gps_alert"],
        signature_data=signature_data,
        signature_timestamp=now_utc,
        biometric_verified=biometric_verified,
        status="present",
    )

    try:
        db.add(record)
        db.commit()
        db.refresh(record)

    except Exception:
        db.rollback()
        raise

    return {
        "attendance_id": record.id,
        "worker_id": worker.attendpro_id,
        "worker_name": worker.full_name,
        "company": worker.company.name,
        "project": project.name,
        "session": session_name,
        "attendance_date": today_ethiopia.isoformat(),
        "recorded_at": record.recorded_at.isoformat(),
        "gps_accuracy": gps_accuracy,
        "distance_meters": distance_result["distance_meters"],
        "distance_km": distance_result["distance_km"],
        "gps_alert": distance_result["gps_alert"],
        "attendance_status": "present",
        "attendance_allowed": True,
        "signature_saved": True,
        "biometric_verified": biometric_verified,
    }
