"""The adapter's error type, importable without pydantic: hooks start on every shell command."""


class AdapterError(Exception):
    """Only fixed, value-free error codes may cross the stdio boundary."""
