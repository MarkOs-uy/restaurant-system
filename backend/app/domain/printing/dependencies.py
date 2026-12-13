from fastapi import Depends

from sqlalchemy.orm import Session

from app.db.session import get_db

from .print_job_service import PrintJobService

from .print_job_admin_service import PrintJobAdminService


# -------------------------------------------------------
# Servicio de consultas y creación de trabajos
# -------------------------------------------------------

def get_print_job_service(
    db: Session = Depends(get_db),
) -> PrintJobService:

    return PrintJobService(db)


# -------------------------------------------------------
# Servicio de resolución administrativa
# -------------------------------------------------------

def get_print_job_admin_service(
    db: Session = Depends(get_db),
) -> PrintJobAdminService:

    return PrintJobAdminService(db)