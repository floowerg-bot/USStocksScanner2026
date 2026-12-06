"""Safe parsing for single-symbol Telegram analysis requests."""
import re


_TICKER_PATTERN = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")


def parse_ticker_request(message_text):
    """Return a normalized ticker, or None for non-ticker input.

    Supports ONCO, $ONCO, /ONCO, and /ONCO@BotName.
    The caller handles reserved bot commands before calling this function.
    """
    if not isinstance(message_text, str):
        return None

    value = message_text.strip()
    if not value or any(character.isspace() for character in value):
        return None

    if value.startswith("/"):
        value = value[1:].split("@", 1)[0]
    elif value.startswith("$"):
        value = value[1:]

    value = value.upper()
    if not _TICKER_PATTERN.fullmatch(value):
        return None

    return value
