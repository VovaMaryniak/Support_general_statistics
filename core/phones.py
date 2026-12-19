import re

_DIGITS = re.compile(r"\D+")


def normalize_phone(value) -> str:
    """Приводить номер до формату 380XXXXXXXXX, якщо це український номер.

    Інші номери повертаються лише цифрами. Порожнє значення -> "".
    """
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    digits = _DIGITS.sub("", str(value))
    if not digits:
        return ""
    if len(digits) == 10 and digits.startswith("0"):
        return "38" + digits
    if len(digits) == 9:
        return "380" + digits
    if len(digits) == 11 and digits.startswith("80"):
        return "3" + digits
    return digits
