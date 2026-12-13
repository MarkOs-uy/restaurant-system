import os
import sys

from pathlib import Path
from ipaddress import IPv4Address

from contextlib import contextmanager
from collections.abc import Iterator

from filelock import FileLock, Timeout, SoftFileLock

from app.infrastructure.printing.exceptions import (
    PrinterBusyError,
    PrinterLockError,
)


class PrinterLock:

    """
    Coordinación entre procesos de impresión
    ejecutados en un mismo servidor.

    Tipos de bloqueo:

    - Destino físico TCP.
    - Configuración de un registro Printer.
    """

    def __init__(
        self,
        lock_dir: str | Path,
    ) -> None:

        self.lock_dir = Path(lock_dir).resolve()

        if (
            sys.platform != "win32"
            and not sys.platform.startswith("linux")
        ):

            raise PrinterLockError(
                "Unsupported printer locking platform"
            )

        if FileLock is SoftFileLock:

            raise PrinterLockError(
                "Native file locking is required"
            )

        try:

            self.lock_dir.mkdir(
                parents=True,
                exist_ok=True,
            )

        except OSError as exc:

            raise PrinterLockError(
                "Could not create printer lock directory"
            ) from exc

    # ---------------------------------------------------
    # Construir desde configuración
    # ---------------------------------------------------

    @classmethod
    def from_env(cls) -> "PrinterLock":

        directory = os.getenv(
            "PRINTER_LOCK_DIR",
            "",
        ).strip()

        if not directory:

            raise PrinterLockError(
                "PRINTER_LOCK_DIR is not configured"
            )

        if not Path(directory).is_absolute():

            raise PrinterLockError(
                "PRINTER_LOCK_DIR must be an absolute path"
            )

        return cls(directory)

    # ---------------------------------------------------
    # Identificar destino físico
    # ---------------------------------------------------

    @staticmethod
    def endpoint_key(
        host: str,
        port: int,
    ) -> str:

        try:

            address = IPv4Address(host)

        except ValueError as exc:

            raise PrinterLockError(
                "Invalid printer lock address"
            ) from exc

        if not 1 <= port <= 65535:

            raise PrinterLockError(
                "Invalid printer lock port"
            )

        return f"tcp-{address}-{port}"

    # ---------------------------------------------------
    # Identificar configuración
    # ---------------------------------------------------

    @staticmethod
    def configuration_key(
        printer_id: int,
    ) -> str:

        if (
            type(printer_id) is not int
            or printer_id <= 0
        ):

            raise PrinterLockError(
                "Invalid printer configuration lock ID"
            )

        return f"config-printer-{printer_id}"

    # ---------------------------------------------------
    # Mecanismo interno de adquisición
    # ---------------------------------------------------

    @contextmanager
    def _acquire_key(
        self,
        key: str,
        timeout: float = 0,
        busy_message: str = "Printer is busy",
    ) -> Iterator[None]:

        if timeout < 0:

            raise ValueError(
                "Lock timeout cannot be negative"
            )

        lock_path = (
            self.lock_dir / f"{key}.lock"
        )

        try:

            lock = FileLock(
                str(lock_path),
                timeout=timeout,
                preserve_lock_file=True,
                fallback_to_soft=False,
            )

            lock.acquire()

        except Timeout as exc:

            raise PrinterBusyError(
                busy_message
            ) from exc

        except Exception as exc:

            raise PrinterLockError(
                "Could not acquire printer lock"
            ) from exc

        try:

            yield

        finally:

            lock.release()

    # ---------------------------------------------------
    # Bloqueo del dispositivo físico
    # ---------------------------------------------------

    @contextmanager
    def acquire(
        self,
        host: str,
        port: int,
        timeout: float = 0,
    ) -> Iterator[None]:

        key = self.endpoint_key(
            host,
            port,
        )

        with self._acquire_key(
            key=key,
            timeout=timeout,
            busy_message=(
                f"Printer is busy: {host}:{port}"
            ),
        ):

            yield

    # ---------------------------------------------------
    # Bloqueo de configuración
    # ---------------------------------------------------

    @contextmanager
    def acquire_configuration(
        self,
        printer_id: int,
        timeout: float = 0,
    ) -> Iterator[None]:

        key = self.configuration_key(
            printer_id
        )

        with self._acquire_key(
            key=key,
            timeout=timeout,
            busy_message=(
                "Printer configuration is busy: "
                f"{printer_id}"
            ),
        ):

            yield