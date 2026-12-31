import os

from enum import Enum


class EventDeliveryMode(str, Enum):

    LOCAL = "local"

    REDIS = "redis"


raw_mode = os.getenv(
    "EVENT_DELIVERY_MODE",
    "redis",
).strip().lower()


try:

    EVENT_DELIVERY_MODE = EventDeliveryMode(raw_mode)

except ValueError as exc:

    raise RuntimeError(
        f"Invalid EVENT_DELIVERY_MODE: {raw_mode}"
    ) from exc