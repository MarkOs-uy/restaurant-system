from textwrap import wrap

from app.models.printer import Printer


class TestTicketFormatter:

    """
    Genera tickets de diagnóstico de impresoras.

    Adapta el contenido al ancho de impresión
    configurado para cada dispositivo.
    """

    def __init__(self, printer: Printer) -> None:

        self.printer = printer
        self.width = printer.chars_per_line

    # -------------------------------------------------------
    # Generar separador
    # -------------------------------------------------------

    def _separator(self) -> str:

        return "-" * self.width

    # -------------------------------------------------------
    # Centrar texto
    # -------------------------------------------------------

    def _center(self, text: str) -> str:

        return text.center(self.width)

    # -------------------------------------------------------
    # Ajustar texto al ancho disponible
    # -------------------------------------------------------

    def _wrap(self, text: str) -> list[str]:

        return wrap(
            text,
            width=self.width,
            break_long_words=True,
            break_on_hyphens=False,
        ) or [""]

    # -------------------------------------------------------
    # Representar valores booleanos
    # -------------------------------------------------------

    @staticmethod
    def _yes_no(value: bool) -> str:

        return "Sí" if value else "No"

    # -------------------------------------------------------
    # Generar regla de medición del ancho
    # -------------------------------------------------------

    def _width_ruler(self) -> str:

        return "".join(
            str((position + 1) % 10)
            for position in range(self.width)
        )

    # -------------------------------------------------------
    # Formatear ticket de diagnóstico
    # -------------------------------------------------------

    def format(self) -> str:

        printer = self.printer

        code_page = (
            str(printer.escpos_code_page)
            if printer.escpos_code_page is not None
            else "Predeterminada"
        )

        configuration = [
            f"Nombre: {printer.name}",
            f"Driver: {printer.driver_type.value}",
            f"Conexión: {printer.connection_type.value}",
            f"IP: {printer.host}",
            f"Puerto: {printer.port}",
            f"Papel: {printer.paper_width_mm} mm",
            f"Caracteres por línea: {self.width}",
            f"Codificación: {printer.encoding.upper()}",
            f"Tabla ESC/POS: {code_page}",
            (
                "Multibyte desactivado: "
                f"{self._yes_no(printer.disable_multibyte_mode)}"
            ),
            (
                "Corte automático: "
                f"{self._yes_no(printer.supports_cut)}"
            ),
        ]

        character_test = [
            "á é í ó ú ü ñ",
            "Á É Í Ó Ú Ü Ñ",
            "Café con leche",
            "Milanesa con puré",
            "Ñoquis con salsa",
            "Piñones",
            "¿Qué desea comer?",
            "¡Buen provecho!",
        ]

        lines: list[str] = []

        # Encabezado
        lines.append(self._center("MARCHA"))

        lines.extend(
            self._center(line)
            for line in self._wrap("PRUEBA DE IMPRESIÓN")
        )

        lines.append(self._separator())

        # Configuración
        for item in configuration:
            lines.extend(self._wrap(item))

        lines.append(self._separator())

        # Prueba de caracteres
        lines.extend(
            self._wrap("PRUEBA DE CARACTERES")
        )

        lines.append("")

        for item in character_test:
            lines.extend(self._wrap(item))

        lines.append(self._separator())

        # Prueba de ancho
        lines.extend(
            self._wrap("PRUEBA DE ANCHO")
        )

        lines.append("")
        lines.append(self._width_ruler())
        lines.append(self._separator())

        # Cierre
        lines.extend(
            self._center(line)
            for line in self._wrap("FIN DE PRUEBA")
        )

        return "\n".join(lines) + "\n"