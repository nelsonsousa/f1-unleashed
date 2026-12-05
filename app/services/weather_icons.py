ICON_KEYS = (
    "sun", "moon", "cloud", "partly-day", "partly-night",
    "rain", "thunder", "snow",
)

ICON_DIR = "/static/images/weather"


def icon_url(key: str) -> str:
    return f"{ICON_DIR}/{key}.svg"


def condition_for(code: int, is_day) -> tuple[str, str]:
    day = is_day != 0
    if code <= 1:
        return ("sun", "Clear") if day else ("moon", "Clear")
    if code == 2:
        return ("partly-day", "Partly cloudy") if day else ("partly-night", "Partly cloudy")
    if code in (45, 48):
        return ("cloud", "Fog")
    if code == 3:
        return ("cloud", "Overcast")
    if code >= 95:
        return ("thunder", "Thunderstorm")
    if (71 <= code <= 77) or code in (85, 86):
        return ("snow", "Snow")
    return ("rain", "Rain")


def condition_icon_key(code: int, is_day) -> str:
    return condition_for(code, is_day)[0]
