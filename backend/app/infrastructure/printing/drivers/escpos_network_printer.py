import socket
import codecs

from app.infrastructure.printing.exceptions import (
    PrinterConfigurationError,
    PrinterConnectionError,
    PrinterSendError,
)

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintTextSize,
)

class EscPosNetworkPrinter:

    """
    Driver para impresoras compatibles con ESC/POS
    conectadas mediante TCP/IP.
    """

    ESC_INIT = b"\x1b\x40"

    DISABLE_MULTIBYTE_MODE = b"\x1c\x2e"

    FEED_LINES = b"\x1b\x64\x05"

    CUT_FULL = b"\x1d\x56\x00"

    ALLOWED_ENCODINGS = frozenset({
        "cp437",
        "cp850",
        "cp858",
        "cp1252",
    })

    BOLD_ON = bytes([27, 69, 1])

    BOLD_OFF = bytes([27, 69, 0])

    SIZE_NORMAL = bytes([29, 33, 0])

    SIZE_DOUBLE = bytes([29, 33, 17])

    def __init__(
        self,
        host: str,
        port: int = 9100,
        timeout: float = 3.0,
        encoding: str = "cp850",
        escpos_code_page: int | None = None,
        supports_cut: bool = True,
        disable_multibyte_mode: bool = False,
    ) -> None:

        self.host = host
        self.port = port
        self.timeout = timeout
        self.encoding = encoding
        self.escpos_code_page = escpos_code_page
        self.supports_cut = supports_cut
        self.disable_multibyte_mode = disable_multibyte_mode

        self._validate_configuration()

    # -------------------------------------------------------
    # Validar configuración del driver
    # -------------------------------------------------------

    def _validate_configuration(self) -> None:

        if not self.host or not self.host.strip():
            raise PrinterConfigurationError(
                "Printer host is required"
            )

        if not 1 <= self.port <= 65535:
            raise PrinterConfigurationError(
                "Invalid printer port"
            )

        if not 0 < self.timeout <= 30:
            raise PrinterConfigurationError(
                "Invalid printer timeout"
            )

        try:
            self.encoding = codecs.lookup(
                self.encoding
            ).name

        except LookupError as exc:
            raise PrinterConfigurationError(
                f"Unsupported encoding: {self.encoding}"
            ) from exc

        if self.encoding not in self.ALLOWED_ENCODINGS:
            raise PrinterConfigurationError(
                f"Unsupported encoding: {self.encoding}"
            )

        if self.escpos_code_page is not None:

            if not 0 <= self.escpos_code_page <= 255:
                raise PrinterConfigurationError(
                    "Invalid ESC/POS code page"
                )

    # -------------------------------------------------------
    # Seleccionar tabla de caracteres ESC/POS
    # -------------------------------------------------------

    def _get_code_page_command(self) -> bytes:

        if self.escpos_code_page is None:
            return b""

        return bytes([
            0x1B,
            0x74,
            self.escpos_code_page,
        ])

    # -------------------------------------------------------
    # Desactivar modo de caracteres multibyte
    # -------------------------------------------------------

    def _get_multibyte_mode_command(self) -> bytes:

        if self.disable_multibyte_mode:
            return self.DISABLE_MULTIBYTE_MODE

        return b""

    # -------------------------------------------------------
    # Construir los datos ESC/POS
    # -------------------------------------------------------

    def _build_payload(
        self,
        text: str,
        cut: bool = True,
    ) -> bytes:

        payload = bytearray()

        # Inicializar impresora
        payload.extend(self.ESC_INIT)

        # Desactivar modo multibyte si corresponde
        payload.extend(
            self._get_multibyte_mode_command()
        )

        # Seleccionar tabla de caracteres
        payload.extend(
            self._get_code_page_command()
        )

        # Normalizar saltos de línea y sanitizar contenido.
        text = self._sanitize_text(text)

        # Codificar texto
        payload.extend(
            text.encode(
                self.encoding,
                errors="replace",
            )
        )

        # Asegurar salto de línea final
        if not text.endswith("\n"):
            payload.extend(b"\n")

        # Avanzar papel
        payload.extend(self.FEED_LINES)

        # Cortar únicamente si corresponde
        if cut and self.supports_cut:
            payload.extend(self.CUT_FULL)

        return bytes(payload)

    # -------------------------------------------------------
    # Enviar datos mediante TCP/IP
    # -------------------------------------------------------

    def _send(self, data: bytes) -> None:

        try:

            sock = socket.create_connection(
                (self.host, self.port),
                timeout=self.timeout,
            )

        except OSError as exc:

            raise PrinterConnectionError(
                "Could not connect to printer"
            ) from exc

        with sock:

            try:
                sock.sendall(data)

            except OSError as exc:

                raise PrinterSendError(
                    "Could not send data to printer"
                ) from exc


    # -------------------------------------------------------
    # Sanitizar contenido de impresión
    # -------------------------------------------------------

    @staticmethod
    def _sanitize_text(text: str) -> str:

        text = (
            text
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

        return "".join(
            character
            if character.isprintable() or character == "\n"
            else " "
            for character in text
        )


    # -------------------------------------------------------
    # Construir documento ESC/POS con formato
    # -------------------------------------------------------

    def _build_document_payload(
        self,
        document: PrintDocument,
        cut: bool = True,
    ) -> bytes:

        payload = bytearray()

        # Inicialización
        payload.extend(self.ESC_INIT)

        # Configuración de caracteres
        payload.extend(
            self._get_multibyte_mode_command()
        )

        payload.extend(
            self._get_code_page_command()
        )

        # ---------------------------------------------------
        # Procesar líneas del documento
        # ---------------------------------------------------

        for line in document.lines:

            # Configurar tamaño
            if line.size == PrintTextSize.DOUBLE:

                payload.extend(self.SIZE_DOUBLE)

            else:

                payload.extend(self.SIZE_NORMAL)

            # Configurar negrita
            if line.bold:

                payload.extend(self.BOLD_ON)

            else:

                payload.extend(self.BOLD_OFF)

            # Sanitizar contenido
            text = self._sanitize_text(line.text)

            # PrintLine representa una única línea.
            text = text.replace("\n", " ")

            # Codificar y agregar contenido
            payload.extend(
                text.encode(
                    self.encoding,
                    errors="replace",
                )
            )

            # Imprimir línea
            payload.extend(bytes([10]))

        # ---------------------------------------------------
        # Restaurar estilos normales
        # ---------------------------------------------------

        payload.extend(self.BOLD_OFF)

        payload.extend(self.SIZE_NORMAL)

        # Avanzar papel
        payload.extend(self.FEED_LINES)

        # Cortar papel si corresponde
        if cut and self.supports_cut:

            payload.extend(self.CUT_FULL)

        return bytes(payload)


    # -------------------------------------------------------
    # Imprimir texto
    # -------------------------------------------------------

    def print_text(
        self,
        text: str,
        cut: bool = True,
    ) -> None:

        payload = self._build_payload(
            text,
            cut=cut,
        )

        self._send(payload)

    # -------------------------------------------------------
    # Imprimir documento con formato
    # -------------------------------------------------------

    def print_document(
        self,
        document: PrintDocument,
        cut: bool = True,
    ) -> None:

        payload = self._build_document_payload(
            document,
            cut=cut,
        )

        self._send(payload)