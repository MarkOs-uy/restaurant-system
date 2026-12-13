from enum import Enum

class BackupFrequency(str, Enum):
    MANUAL = "manual"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"

class TableShape(str, Enum):
    CIRCLE = "circle"
    SQUARE = "square"
    RECTANGLE_HORIZONTAL = "rectangle-horizontal"
    RECTANGLE_VERTICAL = "rectangle-vertical"

class PrinterDriverType(str, Enum):
    ESCPOS = "ESCPOS"

class PrinterConnectionType(str, Enum):
    TCP = "TCP"

class KitchenTicketType(str, Enum):
    NEW_ORDER = "NEW_ORDER"
    ADDITION = "ADDITION"
    CANCELLATION = "CANCELLATION"

class PrintJobStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    RETRY_WAIT = "RETRY_WAIT"
    SENT = "SENT"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    BLOCKED = "BLOCKED"
    DISCARDED = "DISCARDED"
    CONFIRMED = "CONFIRMED"

class PrintJobActionType(str, Enum):
    DISCARD = "DISCARD"
    RETRY_NOW = "RETRY_NOW"
    UNBLOCK = "UNBLOCK"
    RETRY_FAILED = "RETRY_FAILED"
    CONFIRM_DELIVERY = "CONFIRM_DELIVERY"
    RETRY_UNCERTAIN = "RETRY_UNCERTAIN"
    REPRINT = "REPRINT"