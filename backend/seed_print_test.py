"""
MARCHA - Inicialización del laboratorio de pruebas manuales.

Ejecutar exclusivamente contra restaurant_print_test.

Crea datos de prueba y configura una impresora física
de laboratorio. No realiza impresiones directamente.

No debe utilizarse en producción.
"""

from decimal import Decimal
from getpass import getpass

from sqlalchemy import text

import app.models

from app.core.security import get_password_hash
from app.db.session import SessionLocal

from app.models.restaurant import Restaurant
from app.models.user import User, UserRole
from app.models.table import Table
from app.models.category import Category
from app.models.product import Product
from app.models.production_station import ProductionStation
from app.models.printer import Printer

from app.models.enums import (
    PrinterDriverType,
    PrinterConnectionType,
)


EXPECTED_DATABASE = "restaurant_print_test"


def run() -> None:

    with SessionLocal.begin() as db:

        # --------------------------------------------------
        # PROTECCIÓN DE LA BASE DE DATOS
        # --------------------------------------------------

        database_name = db.execute(
            text("SELECT current_database()")
        ).scalar_one()

        if database_name != EXPECTED_DATABASE:

            raise RuntimeError(
                f"Base de datos incorrecta: {database_name}. "
                f"Se esperaba {EXPECTED_DATABASE}."
            )

        print(f"Base de datos verificada: {database_name}")

        if db.query(Restaurant).count() != 0:

            raise RuntimeError(
                "La base ya contiene restaurantes. "
                "No se realizará una nueva inicialización."
            )

        # --------------------------------------------------
        # CONTRASEÑA PARA LOS USUARIOS DE PRUEBA
        # --------------------------------------------------

        password = getpass(
            "Contraseña para los usuarios de prueba: "
        )

        if len(password) < 8:

            raise RuntimeError(
                "Utiliza una contraseña de al menos 8 caracteres."
            )

        if password != getpass("Repite la contraseña: "):

            raise RuntimeError(
                "Las contraseñas no coinciden."
            )

        # --------------------------------------------------
        # RESTAURANTE
        # --------------------------------------------------

        restaurant = Restaurant(
            name="Marcha Laboratorio de Impresión",
            active=True,
        )

        db.add(restaurant)

        db.flush()

        restaurant_id = restaurant.id

        # --------------------------------------------------
        # USUARIOS
        # --------------------------------------------------

        users = [
            ("admin", UserRole.ADMIN),
            ("mozo", UserRole.WAITER),
            ("cocina", UserRole.KITCHEN),
            ("caja", UserRole.CASHIER),
        ]

        for username, role in users:

            db.add(
                User(
                    restaurant_id=restaurant_id,
                    username=username,
                    role=role,
                    password_hash=get_password_hash(password),
                    active=True,
                )
            )

        # --------------------------------------------------
        # IMPRESORA FÍSICA DE LABORATORIO
        # --------------------------------------------------

        printer = Printer(
            restaurant_id=restaurant_id,
            name="Xprinter XP-N160II",

            driver_type=PrinterDriverType.ESCPOS,
            connection_type=PrinterConnectionType.TCP,

            host="192.168.1.151",
            port=9100,

            paper_width_mm=80,
            chars_per_line=48,

            encoding="cp850",
            escpos_code_page=2,
            disable_multibyte_mode=True,

            supports_cut=True,
            active=True,
        )

        db.add(printer)
        db.flush()

        # --------------------------------------------------
        # ESTACIONES
        # --------------------------------------------------

        digital = ProductionStation(
            restaurant_id=restaurant_id,
            name="Cocina digital",
            active=True,
            screen_enabled=True,
            printer_enabled=False,
        )

        traditional = ProductionStation(
            restaurant_id=restaurant_id,
            name="Pizzería tradicional",
            active=True,
            screen_enabled=False,
            printer_enabled=True,
            printer_id=printer.id,
        )

        hybrid = ProductionStation(
            restaurant_id=restaurant_id,
            name="Barra híbrida",
            active=True,
            screen_enabled=True,
            printer_enabled=True,
            printer_id=printer.id,
        )

        db.add_all([
            digital,
            traditional,
            hybrid,
        ])

        db.flush()

        # --------------------------------------------------
        # CATEGORÍAS
        # --------------------------------------------------

        food = Category(
            restaurant_id=restaurant_id,
            name="Minutas",
            active=True,
        )

        pizzas = Category(
            restaurant_id=restaurant_id,
            name="Pizzas",
            active=True,
        )

        drinks = Category(
            restaurant_id=restaurant_id,
            name="Bebidas",
            active=True,
        )

        db.add_all([
            food,
            pizzas,
            drinks,
        ])

        db.flush()

        # --------------------------------------------------
        # PRODUCTOS
        # --------------------------------------------------

        products = [
            ("Milanesa", "450.00", food, digital),
            ("Hamburguesa", "350.00", food, digital),
            ("Pizza muzzarella", "600.00", pizzas, traditional),
            ("Pizza napolitana", "750.00", pizzas, traditional),
            ("Cerveza", "180.00", drinks, hybrid),
            ("Refresco", "120.00", drinks, hybrid),
        ]

        for name, price, category, station in products:

            db.add(
                Product(
                    restaurant_id=restaurant_id,
                    name=name,
                    price=Decimal(price),
                    category_id=category.id,
                    station_id=station.id,
                    active=True,
                )
            )

        # --------------------------------------------------
        # MESAS
        # --------------------------------------------------

        for number in range(1, 4):

            db.add(
                Table(
                    restaurant_id=restaurant_id,
                    number=number,
                    capacity=4,
                    active=True,
                    x=number * 150,
                    y=100,
                )
            )

        db.flush()

    # El context manager realiza el commit si todo salió bien.
    # Si se produce una excepción, revierte toda la inicialización.

    print()
    print("=" * 60)
    print("MARCHA LABORATORIO INICIALIZADO")
    print("=" * 60)

    print(f"Restaurante ID: {restaurant_id}")
    print("Usuarios:       4")
    print("Estaciones:     3")
    print("Categorías:     3")
    print("Productos:      6")
    print("Mesas:          3")
    print("Impresoras:     1")

    print("=" * 60)


if __name__ == "__main__":

    run()