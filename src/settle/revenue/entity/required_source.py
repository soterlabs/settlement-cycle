"""Detect suppressed provider failures in optional-fallback legacy normalizers.

Reporting cannot treat a normalizer's empty fallback as observed zero capital.
Keep canonical adapters unchanged; require a successful source read here.
"""

from functools import wraps


class RequiredSource:
    def __init__(self, source):
        self.source = source
        self.failures = []

    def __getattr__(self, name):
        value = getattr(self.source, name)
        if not callable(value):
            return value

        @wraps(value)
        def read(*args, **kwargs):
            try:
                return value(*args, **kwargs)
            except Exception as exc:
                self.failures.append(type(exc).__name__)
                raise

        return read

    def require_success(self):
        if self.failures:
            raise ValueError("Required normalized source read failed: " + self.failures[0])
