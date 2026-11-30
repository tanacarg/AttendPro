
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from models import Company, Project, ProjectLocation, OfficeLocation
from dependencies import get_current_user
from audit import write_audit_log


router = APIRouter(
    prefix="/projects",
    tags=["Projects and GPS Locations"],
)


class ProjectInput(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = None


class ProjectGPSInput(BaseModel):
    label: str = Field(min_length=1, max_length=150)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class OfficeInput(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    address: str | None = Field(default=None, max_length=300)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


def require_company_admin(user):
    if user.role != "company_admin":
        raise HTTPException(
            status_code=403,
            detail="Company Admin permission required",
        )


def get_active_company(db, company_id):
    company = db.query(Company).filter(
        Company.id == company_id,
        Company.is_active.is_(True),
        Company.is_approved.is_(True),
    ).first()

    if not company:
        raise HTTPException(
            status_code=403,
            detail="Company is not active or approved",
        )

    return company


@router.post("/", status_code=201)
def create_project(
    data: ProjectInput,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    require_company_admin(user)
    get_active_company(db, user.company_id)

    project = Project(
        company_id=user.company_id,
        name=data.name.strip(),
        description=data.description,
        is_active=True,
    )

    try:
        db.add(project)
        db.flush()

        write_audit_log(
            db,
            action="PROJECT_CREATED",
            actor_id=user.id,
            actor_role=user.role,
            company_id=user.company_id,
            target_type="Project",
            target_id=project.id,
            description=f"Project created: {project.name}",
        )

        db.commit()
        db.refresh(project)

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Project created successfully",
        "project_id": project.id,
        "name": project.name,
        "company_id": project.company_id,
    }


@router.get("/")
def list_projects(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    if user.role not in ("company_admin", "workflow_admin"):
        raise HTTPException(
            status_code=403,
            detail="Permission denied",
        )

    query = db.query(Project).filter(
        Project.company_id == user.company_id,
        Project.is_active.is_(True),
    )

    projects = query.order_by(Project.id.desc()).all()

    return [
        {
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "is_active": project.is_active,
            "gps_locations": [
                {
                    "id": point.id,
                    "label": point.label,
                    "latitude": point.latitude,
                    "longitude": point.longitude,
                }
                for point in project.locations
            ],
        }
        for project in projects
    ]


@router.post("/{project_id}/locations", status_code=201)
def add_project_location(
    project_id: int,
    data: ProjectGPSInput,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    require_company_admin(user)

    project = db.query(Project).filter(
        Project.id == project_id,
        Project.company_id == user.company_id,
        Project.is_active.is_(True),
    ).first()

    if not project:
        raise HTTPException(
            status_code=404,
            detail="Project not found",
        )

    point = ProjectLocation(
        project_id=project.id,
        label=data.label.strip(),
        latitude=data.latitude,
        longitude=data.longitude,
    )

    try:
        db.add(point)
        db.flush()

        write_audit_log(
            db,
            action="PROJECT_GPS_ADDED",
            actor_id=user.id,
            actor_role=user.role,
            company_id=user.company_id,
            target_type="ProjectLocation",
            target_id=point.id,
            description=f"GPS point added to {project.name}",
        )

        db.commit()
        db.refresh(point)

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Project GPS location added",
        "location_id": point.id,
        "project_id": project.id,
        "label": point.label,
        "latitude": point.latitude,
        "longitude": point.longitude,
    }


@router.post("/offices", status_code=201)
def create_office_location(
    data: OfficeInput,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    require_company_admin(user)
    get_active_company(db, user.company_id)

    existing = db.query(OfficeLocation).filter(
        OfficeLocation.company_id == user.company_id,
        OfficeLocation.name == data.name.strip(),
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="An office with this name already exists",
        )

    office = OfficeLocation(
        company_id=user.company_id,
        name=data.name.strip(),
        address=data.address,
        latitude=data.latitude,
        longitude=data.longitude,
        is_active=True,
    )

    try:
        db.add(office)
        db.flush()

        write_audit_log(
            db,
            action="OFFICE_GPS_CREATED",
            actor_id=user.id,
            actor_role=user.role,
            company_id=user.company_id,
            target_type="OfficeLocation",
            target_id=office.id,
            description=f"Office GPS created: {office.name}",
        )

        db.commit()
        db.refresh(office)

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Office location created successfully",
        "office_id": office.id,
        "name": office.name,
        "latitude": office.latitude,
        "longitude": office.longitude,
    }


@router.get("/offices")
def list_office_locations(
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    if user.role not in ("company_admin", "workflow_admin"):
        raise HTTPException(
            status_code=403,
            detail="Permission denied",
        )

    offices = db.query(OfficeLocation).filter(
        OfficeLocation.company_id == user.company_id,
        OfficeLocation.is_active.is_(True),
    ).order_by(OfficeLocation.id.desc()).all()

    return [
        {
            "id": office.id,
            "name": office.name,
            "address": office.address,
            "latitude": office.latitude,
            "longitude": office.longitude,
            "is_active": office.is_active,
        }
        for office in offices
    ]
