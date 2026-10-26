"""Current machine adjudication, separate from the immutable import receipt."""


def current_parsing(fields):
    fields = fields or {}
    current = fields.get("_parsing_current")
    return current if isinstance(current, dict) else fields.get("_parsing") or {}
