from datetime import datetime, timezone

from threading import Lock

from time import monotonic


class PrintWorkerMonitor:

    """
    Estado operativo del trabajador de impresión.

    Puede actualizarse desde el hilo de PrintWorker
    y consultarse desde el event loop de FastAPI.

    No realiza operaciones de entrada/salida.
    """

    STALE_AFTER_SECONDS = 45.0

    def __init__(self, worker_id: str) -> None:

        self.worker_id = worker_id

        self._lock = Lock()

        self._phase = "starting"

        self._heartbeat_at = datetime.now(timezone.utc)

        self._heartbeat_monotonic = monotonic()

        self._started_at: datetime | None = None

        self._current_job_id: int | None = None

        self._pending_result = False

        self._last_error_at: datetime | None = None

        self._last_error_type: str | None = None

        self._consecutive_errors = 0

        self._completed_cycles = 0

    # -------------------------------------------------------
    # Registrar actividad interna
    # -------------------------------------------------------

    def _touch(self) -> None:

        self._heartbeat_at = datetime.now(timezone.utc)

        self._heartbeat_monotonic = monotonic()

    # -------------------------------------------------------
    # Trabajador iniciado
    # -------------------------------------------------------

    def started(self) -> None:

        with self._lock:

            self._started_at = datetime.now(timezone.utc)

            self._phase = "idle"

            self._touch()

    # -------------------------------------------------------
    # Actualizar fase de procesamiento
    # -------------------------------------------------------

    def progress(
        self,
        phase: str,
        job_id: int | None = None,
        pending_result: bool = False,
    ) -> None:

        with self._lock:

            self._phase = phase

            self._current_job_id = job_id

            self._pending_result = pending_result

            self._touch()

    # -------------------------------------------------------
    # Registrar ciclo exitoso
    # -------------------------------------------------------

    def cycle_completed(self) -> None:

        with self._lock:

            self._completed_cycles += 1

            self._consecutive_errors = 0

            self._phase = "idle"

            self._current_job_id = None

            self._pending_result = False

            self._touch()

    # -------------------------------------------------------
    # Registrar fallo operativo
    # -------------------------------------------------------

    def record_error(
        self,
        error: Exception,
        job_id: int | None = None,
        pending_result: bool = False,
    ) -> None:

        with self._lock:

            self._consecutive_errors += 1

            self._last_error_at = datetime.now(
                timezone.utc
            )

            self._last_error_type = type(error).__name__

            self._phase = "error_wait"

            self._current_job_id = job_id

            self._pending_result = pending_result

            self._touch()

    # -------------------------------------------------------
    # Trabajador detenido
    # -------------------------------------------------------

    def stopped(
        self,
        pending_result: bool = False,
    ) -> None:

        with self._lock:

            self._phase = "stopped"

            self._pending_result = pending_result

            if not pending_result:

                self._current_job_id = None

            self._touch()

    # -------------------------------------------------------
    # Obtener instantánea thread-safe
    # -------------------------------------------------------

    def snapshot(
        self,
        thread_alive: bool,
    ) -> dict:

        with self._lock:

            heartbeat_age = max(
                0.0,
                monotonic() - self._heartbeat_monotonic,
            )

            if not thread_alive:

                status = "error"

            elif self._phase == "stopped":

                status = "error"

            elif heartbeat_age > self.STALE_AFTER_SECONDS:

                status = "stalled"

            elif self._consecutive_errors > 0:

                status = "degraded"

            elif self._phase == "starting":

                status = "starting"

            else:

                status = "ok"

            return {

                "enabled": True,

                "status": status,

                "worker_id": self.worker_id,

                "thread_alive": thread_alive,

                "phase": self._phase,

                "current_job_id": self._current_job_id,

                "pending_result": self._pending_result,

                "started_at": (
                    self._started_at.isoformat()
                    if self._started_at is not None
                    else None
                ),

                "last_heartbeat_at": (
                    self._heartbeat_at.isoformat()
                ),

                "heartbeat_age_seconds": round(
                    heartbeat_age,
                    2,
                ),

                "completed_cycles": (
                    self._completed_cycles
                ),

                "consecutive_errors": (
                    self._consecutive_errors
                ),

                "last_error_type": (
                    self._last_error_type
                ),

                "last_error_at": (
                    self._last_error_at.isoformat()
                    if self._last_error_at is not None
                    else None
                ),
            }