import os

from ipaddress import (
    IPv4Address,
    IPv4Network,
)

from app.infrastructure.printing.exceptions import (
    PrinterNetworkPolicyError,
    PrinterConfigurationError,
)


class PrinterNetworkPolicy:

    """
    Controla los destinos TCP autorizados para impresión.

    Por defecto, no permite conexiones hacia destinos
    que no hayan sido autorizados explícitamente.
    """

    def __init__(
        self,
        allowed_networks: list[str],
        allowed_ports: list[int],
    ) -> None:

        try:

            self.allowed_networks = tuple(
                IPv4Network(network, strict=True)
                for network in allowed_networks
            )

        except ValueError as exc:

            raise PrinterConfigurationError(
                "Invalid allowed printer network"
            ) from exc

        if any(
            not 1 <= port <= 65535
            for port in allowed_ports
        ):
            raise PrinterConfigurationError(
                "Invalid allowed printer port"
            )

        self.allowed_ports = frozenset(
            allowed_ports
        )

    # -------------------------------------------------------
    # Construir política desde variables de entorno
    # -------------------------------------------------------

    @classmethod
    def from_env(cls) -> "PrinterNetworkPolicy":

        networks = [
            value.strip()
            for value in os.getenv(
                "PRINTER_ALLOWED_NETWORKS",
                "",
            ).split(",")
            if value.strip()
        ]

        try:

            ports = [
                int(value.strip())
                for value in os.getenv(
                    "PRINTER_ALLOWED_PORTS",
                    "9100",
                ).split(",")
                if value.strip()
            ]

        except ValueError as exc:

            raise PrinterConfigurationError(
                "Invalid PRINTER_ALLOWED_PORTS"
            ) from exc

        return cls(
            allowed_networks=networks,
            allowed_ports=ports,
        )

    # -------------------------------------------------------
    # Validar destino
    # -------------------------------------------------------

    def validate(
        self,
        host: str,
        port: int,
    ) -> None:

        try:
            address = IPv4Address(host)

        except ValueError as exc:
            raise PrinterNetworkPolicyError(
                "Invalid printer IP address"
            ) from exc

        if (
            address.is_loopback
            or address.is_multicast
            or address.is_unspecified
            or address.is_link_local
            or address.is_reserved
        ):

            raise PrinterNetworkPolicyError(
                "Forbidden printer IP address"
            )

        if port not in self.allowed_ports:

            raise PrinterNetworkPolicyError(
                "Printer port is not allowed"
            )

        if not any(
            address in network
            for network in self.allowed_networks
        ):

            raise PrinterNetworkPolicyError(
                "Printer network is not allowed"
            )