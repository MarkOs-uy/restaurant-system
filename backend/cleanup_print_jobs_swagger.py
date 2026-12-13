from types import SimpleNamespace

from app.db.session import SessionLocal

from app.models.restaurant import Restaurant

from test_print_queue_concurrency import (
    configure_transaction,
    cleanup_restaurant,
    ensure_empty_database,
)


def main():

    restaurant_id = int(
        input("ID del restaurante temporal: ")
    )

    with SessionLocal() as db:

        configure_transaction(db)

        restaurant = db.get(
            Restaurant,
            restaurant_id,
        )

        if restaurant is None:

            raise RuntimeError(
                "Restaurante no encontrado"
            )

        if not restaurant.name.startswith(
            "TEST_PRINT_CONCURRENCY_"
        ):

            raise RuntimeError(
                "No es un restaurante temporal"
            )

        data = SimpleNamespace(
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
        )

    print(f"Restaurante: {data.restaurant_name}")

    confirmation = input(
        f"Escribí ELIMINAR {restaurant_id}: "
    )

    if confirmation != f"ELIMINAR {restaurant_id}":

        print("Operación cancelada")

        return

    cleanup_restaurant(data)

    ensure_empty_database()

    print("LIMPIEZA FINAL COMPLETADA")


if __name__ == "__main__":

    main()