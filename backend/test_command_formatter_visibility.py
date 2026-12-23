"""Verifica tamaños y ajuste de líneas, sin impresora.
Ejecutar con --module app.infrastructure.printing.command_formatter si ese
es el nombre real del módulo de CommandFormatter en el repositorio.
"""
import argparse
from datetime import datetime, timezone
from importlib import import_module

from app.infrastructure.printing.print_document import PrintTextSize
from app.models.enums import KitchenTicketType
from app.schemas.kitchen_ticket import KitchenTicketData, KitchenTicketItem


def exercise(formatter, width, kind, reprint):
    ticket = KitchenTicketData(
        restaurant_id=1, restaurant_name="Marcha",
        order_id=1, table_number=22, station_id=1, station_name="Cocina",
        ticket_type=kind, sent_at=datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc),
        sent_by_id=1, sent_by_username="mozo",
        items=(KitchenTicketItem(
            order_item_id=1, product_name="Milanesa napolitana con papas fritas",
            quantity=2, notes="Sin sal",
            cancellation_reason="Cambio de pedido" if kind == KitchenTicketType.CANCELLATION else None,
        ),),
    )
    lines = formatter(width).format(ticket, reprint=reprint).lines
    for line in lines:
        assert len(line.text) <= (width // 2 if line.size == PrintTextSize.DOUBLE else width)
    # Mesa y productos son los únicos textos que deberían ocupar doble tamaño.
    double = [line.text.strip() for line in lines if line.size == PrintTextSize.DOUBLE]
    assert double[0] == "MESA 22"
    assert double[1].startswith("2 x")
    if width // 2 < len("2 x Milanesa napolitana con papas fritas"):
        assert len(double) >= 3
    assert "".join("".join(double[1:]).split()) == "2xMilanesanapolitanaconpapasfritas"
    assert all(line.bold for line in lines if line.size == PrintTextSize.DOUBLE)
    normal = [line.text.strip() for line in lines if line.size == PrintTextSize.NORMAL]
    assert "*** SIN SAL" in normal
    if kind == KitchenTicketType.CANCELLATION:
        assert "CANCELAR:" in normal
        assert "Motivo:" in " ".join(normal)
    if reprint:
        assert "REIMPRESIÓN - COPIA" in " ".join(normal)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--module", default="app.infrastructure.printing.command_formatter")
    args = parser.parse_args()
    formatter = import_module(args.module).CommandFormatter
    n = 0
    for width in (16, 32, 42, 48, 80, 100):
        for kind in KitchenTicketType:
            for reprint in (False, True):
                exercise(formatter, width, kind, reprint)
                n += 1
    print(f"[OK] {n} combinaciones de ancho, tipo y reimpresión")
