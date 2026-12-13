from app.models.enums import PrintJobStatus


# -------------------------------------------------------
# Estados que permiten avanzar en la cola FIFO.
# -------------------------------------------------------

RESOLVED_JOB_STATUSES = (
    PrintJobStatus.SENT,
    PrintJobStatus.DISCARDED,
    PrintJobStatus.CONFIRMED,
)


# -------------------------------------------------------
# Estados que pueden ser reservados automáticamente.
# -------------------------------------------------------

CLAIMABLE_JOB_STATUSES = (
    PrintJobStatus.PENDING,
    PrintJobStatus.RETRY_WAIT,
)


# -------------------------------------------------------
# Estados que requieren intervención administrativa.
# -------------------------------------------------------

ADMIN_ATTENTION_JOB_STATUSES = (
    PrintJobStatus.BLOCKED,
    PrintJobStatus.FAILED,
    PrintJobStatus.UNCERTAIN,
)


# -------------------------------------------------------
# Estados que pueden descartarse administrativamente.
# -------------------------------------------------------

DISCARDABLE_JOB_STATUSES = (
    PrintJobStatus.PENDING,
    PrintJobStatus.RETRY_WAIT,
    PrintJobStatus.BLOCKED,
    PrintJobStatus.FAILED,
    PrintJobStatus.UNCERTAIN,
)


def is_resolved(
    status: PrintJobStatus,
) -> bool:

    return status in RESOLVED_JOB_STATUSES