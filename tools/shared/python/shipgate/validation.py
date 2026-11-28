"""Input validation. Tool input comes from the model, so treat it as untrusted."""

import re

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")


class ValidationError(Exception):
    pass


def _string(event: dict, field: str, max_len: int, required: bool = True):
    value = event.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValidationError(f"'{field}' is required.")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"'{field}' must be a string.")
    value = value.strip()
    if len(value) > max_len:
        raise ValidationError(f"'{field}' must be at most {max_len} characters.")
    if not value.isprintable():
        raise ValidationError(f"'{field}' contains invalid characters.")
    return value


def require_id(event: dict, field: str) -> str:
    value = _string(event, field, 64)
    if not ID_RE.match(value):
        raise ValidationError(f"'{field}' has an invalid format.")
    return value


def require_contact(event: dict) -> str:
    """Email address or phone number on file, used to verify the customer."""
    return _string(event, "contact", 254)


def optional_text(event: dict, field: str, max_len: int):
    return _string(event, field, max_len, required=False)


def require_enum(event: dict, field: str, allowed: set) -> str:
    value = _string(event, field, 64)
    if value not in allowed:
        raise ValidationError(f"'{field}' must be one of: {', '.join(sorted(allowed))}.")
    return value


def require_address(event: dict, field: str) -> dict:
    raw = event.get(field)
    if not isinstance(raw, dict):
        raise ValidationError(f"'{field}' must be an object.")
    address = {
        "street": _string(raw, "street", 200),
        "city": _string(raw, "city", 100),
        "postal_code": _string(raw, "postal_code", 20),
        "country": _string(raw, "country", 2).upper(),
    }
    if not COUNTRY_RE.match(address["country"]):
        raise ValidationError("'country' must be a 2-letter ISO country code.")
    return address
