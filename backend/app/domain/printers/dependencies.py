from fastapi import Depends
from sqlalchemy.orm import Session

from app.db.session import get_db

from app.domain.printers.printer_service import PrinterService


def get_printer_service(
    db: Session = Depends(get_db)
) -> PrinterService:

    return PrinterService(db)