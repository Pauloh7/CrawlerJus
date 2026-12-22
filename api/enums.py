from enum import Enum


class HealthStatus(str, Enum):
    """Possible states returned by the healthcheck endpoint.

    Values:
        OK: Service available.
        DOWN: Service unavailable.
        DEGRADED: API available, but an external dependency is degraded.
    """
    OK = "ok"
    DOWN = "down"
    DEGRADED = "degraded"
