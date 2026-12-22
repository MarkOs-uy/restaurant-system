from textwrap import wrap
from zoneinfo import ZoneInfo

from app.models.enums import KitchenTicketType

from app.schemas.kitchen_ticket import KitchenTicketData

from app.infrastructure.printing.print_document import (
    PrintDocument,
    PrintLine,
    PrintTextSize,
)


class CommandFormatter:

    """
    Genera documentos de impresión para comandas
    de las estaciones de producción.

    No conoce protocolos de impresión, conexiones
    de red ni modelos SQLAlchemy.
    """

    TICKET_TITLES = {
        KitchenTicketType.NEW_ORDER: "NUEVO PEDIDO",
        KitchenTicketType.ADDITION: "AGREGADO",
        KitchenTicketType.CANCELLATION: "CANCELACIÓN",
    }

    def __init__(
        self,
        chars_per_line: int,
        timezone_name: str = "America/Montevideo",
    ) -> None:

        if not 16 <= chars_per_line <= 100:
            raise ValueError("Invalid printing width")

        self.width = chars_per_line
        self.timezone = ZoneInfo(timezone_name)

    # -------------------------------------------------------
    # Obtener ancho disponible según tamaño de texto
    # -------------------------------------------------------

    def _effective_width(
        self,
        size: PrintTextSize,
    ) -> int:

        if size == PrintTextSize.DOUBLE:
            return self.width // 2

        return self.width

    # -------------------------------------------------------
    # Separador
    # -------------------------------------------------------

    def _separator(self) -> PrintLine:

        return PrintLine("-" * self.width)

    # -------------------------------------------------------
    # Línea vacía
    # -------------------------------------------------------

    def _blank(self) -> PrintLine:

        return PrintLine("")

    # -------------------------------------------------------
    # Ajustar y formatear texto
    # -------------------------------------------------------

    def _format_text(
        self,
        text: str,
        bold: bool = False,
        size: PrintTextSize = PrintTextSize.NORMAL,
        centered: bool = False,
    ) -> list[PrintLine]:

        width = self._effective_width(size)

        result: list[PrintLine] = []

        paragraphs = text.splitlines() or [""]

        for paragraph in paragraphs:

            paragraph = "".join(
                character
                if character.isprintable()
                else " "
                for character in paragraph
            )

            lines = wrap(
                paragraph,
                width=width,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]

            for line in lines:

                if centered:
                    line = line.center(width).rstrip()

                result.append(
                    PrintLine(
                        text=line,
                        bold=bold,
                        size=size,
                    )
                )

        return result

    # -------------------------------------------------------
    # Generar comanda
    # -------------------------------------------------------

    def format(
        self,
        ticket: KitchenTicketData,
        reprint: bool = False,
    ) -> PrintDocument:

        lines: list[PrintLine] = []

        local_datetime = ticket.sent_at.astimezone(
            self.timezone
        )

        # ---------------------------------------------------
        # Encabezado
        # ---------------------------------------------------

        lines.extend(
            self._format_text(
                ticket.restaurant_name.upper(),
                centered=True,
            )
        )

        lines.extend(
            self._format_text(
                ticket.station_name.upper(),
                bold=True,
                centered=True,
            )
        )

        lines.append(self._separator())

        # ---------------------------------------------------
        # Identificar reimpresiones
        # ---------------------------------------------------

        if reprint:

            lines.extend(
                self._format_text(
                    "REIMPRESIÓN - COPIA",
                    bold=True,
                    centered=True,
                )
            )

            lines.append(self._separator())

        # ---------------------------------------------------
        # Identificación de mesa
        # ---------------------------------------------------

        lines.extend(
            self._format_text(
                f"MESA {ticket.table_number}",
                bold=True,
                size=PrintTextSize.DOUBLE,
                centered=True,
            )
        )

        lines.append(self._blank())

        lines.extend(
            self._format_text(
                self.TICKET_TITLES[ticket.ticket_type],
                bold=True,
                centered=True,
            )
        )

        lines.append(self._separator())

        # ---------------------------------------------------
        # Datos del envío
        # ---------------------------------------------------

        metadata = [
            f"Pedido: #{ticket.order_id}",
            f"Fecha: {local_datetime:%d/%m/%Y %H:%M}",
            f"Enviado por: {ticket.sent_by_username}",
        ]

        for item in metadata:

            lines.extend(
                self._format_text(item)
            )

        lines.append(self._separator())

        # ---------------------------------------------------
        # Productos
        # ---------------------------------------------------

        is_cancellation = (
            ticket.ticket_type
            == KitchenTicketType.CANCELLATION
        )

        for item in ticket.items:

            if is_cancellation:

                lines.extend(
                    self._format_text(
                        "CANCELAR:",
                        bold=True,
                    )
                )

            lines.extend(
                self._format_text(
                    f"{item.quantity} x {item.product_name}",
                    bold=True,
                    size=PrintTextSize.DOUBLE,
                )
            )

            # Observaciones del producto
            if item.notes and item.notes.strip():

                lines.extend(
                    self._format_text(
                        f"*** {item.notes.strip().upper()}",
                        bold=True,
                    )
                )

            # Motivo de cancelación
            if is_cancellation and item.cancellation_reason:

                lines.extend(
                    self._format_text(
                        f"Motivo: {item.cancellation_reason}",
                        bold=True,
                    )
                )

            lines.append(self._blank())

        lines.append(self._separator())

        # ---------------------------------------------------
        # Total de unidades
        # ---------------------------------------------------

        total_units = sum(
            item.quantity
            for item in ticket.items
        )

        if is_cancellation:

            if total_units == 1:
                footer = "UNIDAD CANCELADA: 1"
            else:
                footer = f"UNIDADES CANCELADAS: {total_units}"

        else:

            unit_label = (
                "UNIDAD"
                if total_units == 1
                else "UNIDADES"
            )

            footer = f"TOTAL: {total_units} {unit_label}"

        lines.extend(
            self._format_text(
                footer,
                bold=True,
                centered=True,
            )
        )

        lines.append(self._separator())

        return PrintDocument(
            lines=tuple(lines)
        )