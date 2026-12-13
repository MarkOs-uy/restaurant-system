from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import DATABASE_URL

# --------------------------------------------------------------------------------------
# Motor principal de SQLAlchemy
# --------------------------------------------------------------------------------------
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True
)

# --------------------------------------------------------------------------------------
# Fábrica de sesiones de base de datos
# --------------------------------------------------------------------------------------
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

# --------------------------------------------------------------------------------------
# Motor específico del trabajador de impresión.
# --------------------------------------------------------------------------------------
print_engine = create_engine(
    DATABASE_URL,

    pool_pre_ping=True,

    pool_size=2,

    max_overflow=0,

    pool_timeout=5,

    connect_args={

        "connect_timeout": 5,

        "application_name": "marcha-print-worker",

        "options": (
            "-c statement_timeout=10000 "
            "-c lock_timeout=3000 "
            "-c idle_in_transaction_session_timeout=15000"
        ),

        "keepalives": 1,

        "keepalives_idle": 10,

        "keepalives_interval": 5,

        "keepalives_count": 3,
    },
)

# --------------------------------------------------------------------------------------
# Fábrica de sesiones del trabajador de impresión.
# --------------------------------------------------------------------------------------
PrintSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=print_engine,
)

# --------------------------------------------------------------------------------------
# Dependency de FastAPI que proporciona una sesión de base de datos.
# La sesión se cierra automáticamente al finalizar la petición.
# --------------------------------------------------------------------------------------
def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()