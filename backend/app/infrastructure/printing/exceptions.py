class PrinterError(Exception):
    """Error base de la infraestructura de impresión."""
    pass


class PrinterConfigurationError(PrinterError):
    """Configuración de impresión inválida."""
    pass


class PrinterConnectionError(PrinterError):
    """No se pudo establecer conexión con la impresora."""
    pass


class PrinterSendError(PrinterError):
    """Error durante el envío de datos a la impresora."""
    pass


class PrinterUnsupportedDriverError(PrinterError):
    """Driver o conexión no soportados."""
    pass


class PrinterNetworkPolicyError(PrinterError):
    """Destino de red no autorizado."""
    pass

class PrinterBusyError(PrinterError):
    """El dispositivo físico está siendo utilizado."""
    pass


class PrinterLockError(PrinterError):
    """No se pudo garantizar la exclusividad física."""
    pass