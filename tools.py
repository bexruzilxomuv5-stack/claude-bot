"""Bot uchun qo'shimcha asboblar (tool) va fayl o'qish yordamchilari.

- get_exchange_rates: O'zbekiston Markaziy banki rasmiy kurslari (cbu.uz)
- get_weather: istalgan shahar uchun ob-havo (open-meteo.com, kalitsiz)
- Word / Excel / PowerPoint fayllardan matn olish
"""

import asyncio
import io
import json
import urllib.parse
import urllib.request

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TelegramBot/1.0)"}

TOOLS = [
    {
        "name": "get_exchange_rates",
        "description": (
            "Official exchange rates of the Central Bank of Uzbekistan (cbu.uz) in Uzbek so'm (UZS). "
            "Use this for any question about currency rates involving the so'm (dollar kursi, rubl, evro, etc.). "
            "Returns the latest official rate, its change, and the date it applies to. "
            "Commercial bank buy/sell rates differ slightly; use web search for those."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "currencies": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "ISO codes, e.g. [\"USD\", \"EUR\", \"RUB\"]. Empty list = main currencies.",
                }
            },
            "required": ["currencies"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "get_weather",
        "description": (
            "Current weather and a 3-day forecast for a city or place anywhere in the world "
            "(works well for Uzbek cities like Toshkent, Samarqand, Buxoro, Andijon, Namangan, Farg'ona, "
            "Qarshi, Nukus, Urganch, Termiz, Jizzax, Guliston, Navoiy). Use for any weather question."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "City name, e.g. \"Toshkent\""}},
            "required": ["city"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

WEATHER_CODES = {
    0: "ochiq osmon", 1: "asosan ochiq", 2: "qisman bulutli", 3: "bulutli", 45: "tuman", 48: "qirovli tuman",
    51: "yengil shivalama", 53: "shivalama", 55: "kuchli shivalama", 61: "yengil yomg'ir", 63: "yomg'ir",
    65: "kuchli yomg'ir", 66: "muzlovchi yomg'ir", 67: "kuchli muzlovchi yomg'ir", 71: "yengil qor",
    73: "qor", 75: "kuchli qor", 77: "qor donalari", 80: "jala", 81: "kuchli jala", 82: "juda kuchli jala",
    85: "qor yog'ishi", 86: "kuchli qor yog'ishi", 95: "momaqaldiroq", 96: "do'l bilan momaqaldiroq",
    99: "kuchli do'l bilan momaqaldiroq",
}

CITY_ALIASES = {
    "toshkent": "Tashkent", "samarqand": "Samarkand", "buxoro": "Bukhara", "farg'ona": "Fergana",
    "fargona": "Fergana", "xiva": "Khiva", "urganch": "Urgench", "qarshi": "Karshi", "jizzax": "Jizzakh",
    "navoiy": "Navoiy", "andijon": "Andijan", "namangan": "Namangan", "termiz": "Termez",
    "guliston": "Gulistan", "nukus": "Nukus", "qo'qon": "Kokand", "qoqon": "Kokand",
    "marg'ilon": "Margilan", "chirchiq": "Chirchiq", "olmaliq": "Almalyk", "angren": "Angren",
}


def _get_json(url: str):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def _exchange_rates(currencies: list[str]) -> str:
    data = _get_json("https://cbu.uz/uz/arkhiv-kursov-valyut/json/")
    wanted = {c.strip().upper() for c in currencies if c.strip()} or {"USD", "EUR", "RUB", "GBP", "CNY", "KZT"}
    rows = [
        {"currency": x["Ccy"], "name": x.get("CcyNm_UZ"), "nominal": x.get("Nominal"),
         "rate_uzs": x["Rate"], "change": x["Diff"], "date": x["Date"]}
        for x in data if x["Ccy"] in wanted
    ]
    if not rows:
        return json.dumps({"error": f"Not found: {sorted(wanted)}"})
    return json.dumps({"source": "Central Bank of Uzbekistan (cbu.uz)", "rates": rows}, ensure_ascii=False)


def _norm_city(name: str) -> str:
    n = name.strip().lower()
    for ch in "'`ʻʼ‘’":
        n = n.replace(ch, "")
    return n.replace(" shahri", "").replace(" shahar", "").replace(" city", "").strip()


_ALIASES_NORM = {_norm_city(k): v for k, v in CITY_ALIASES.items()}
_ALIASES_NORM.update({_norm_city(v): v for v in CITY_ALIASES.values()})


def _resolve_city(city: str) -> str:
    """Shahar nomini xatolar bilan ham taniydi: 'samarqnd', 'toshkn', 'buxara' -> to'g'ri nom."""
    import difflib

    n = _norm_city(city)
    if n in _ALIASES_NORM:
        return _ALIASES_NORM[n]
    m = difflib.get_close_matches(n, _ALIASES_NORM.keys(), n=1, cutoff=0.75)
    return _ALIASES_NORM[m[0]] if m else city.strip()


def _geocode(name: str):
    geo = _get_json("https://geocoding-api.open-meteo.com/v1/search?"
                    + urllib.parse.urlencode({"name": name, "count": 1, "language": "en"}))
    return (geo.get("results") or [None])[0]


def _weather(city: str) -> str:
    p = _geocode(_resolve_city(city))
    if p is None:
        # oxirgi urinish: yumshoqroq moslashtirish bilan
        import difflib

        m = difflib.get_close_matches(_norm_city(city), _ALIASES_NORM.keys(), n=1, cutoff=0.6)
        p = _geocode(_ALIASES_NORM[m[0]]) if m else None
    if p is None:
        return json.dumps({"error": f"City not found: {city}. Ask the user to check the city name."})
    geo = {"results": [p]}
    p = geo["results"][0]
    w = _get_json(
        "https://api.open-meteo.com/v1/forecast?"
        + urllib.parse.urlencode({
            "latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto", "forecast_days": 3,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m",
            "daily": "temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max",
        })
    )
    cur = w["current"]
    d = w["daily"]
    return json.dumps({
        "place": f"{p['name']}, {p.get('country', '')}",
        "source": "open-meteo.com",
        "now": {
            "time": cur["time"], "temp_c": cur["temperature_2m"], "feels_like_c": cur["apparent_temperature"],
            "condition": WEATHER_CODES.get(cur["weather_code"], str(cur["weather_code"])),
            "wind_kmh": cur["wind_speed_10m"], "humidity_pct": cur["relative_humidity_2m"],
        },
        "forecast": [
            {"date": d["time"][i], "min_c": d["temperature_2m_min"][i], "max_c": d["temperature_2m_max"][i],
             "condition": WEATHER_CODES.get(d["weather_code"][i], str(d["weather_code"][i])),
             "precip_chance_pct": d["precipitation_probability_max"][i]}
            for i in range(len(d["time"]))
        ],
    }, ensure_ascii=False)


async def run_tool(name: str, args: dict) -> tuple[str, bool]:
    """(natija, xato_bormi) qaytaradi."""
    try:
        if not isinstance(args, dict):
            raise ValueError("invalid input")
        if name == "get_exchange_rates":
            cur = args.get("currencies", [])
            if not isinstance(cur, list):
                raise ValueError("currencies must be a list")
            return await asyncio.to_thread(_exchange_rates, [str(c) for c in cur]), False
        if name == "get_weather":
            city = args.get("city")
            if not isinstance(city, str) or not city.strip():
                raise ValueError("city is required")
            return await asyncio.to_thread(_weather, city), False
        return f"Unknown tool: {name}", True
    except Exception as e:  # tarmoq xatosi va h.k. - modelga xabar qilamiz
        return f"Tool error: {e}", True


# ----------------------------------------------------------- ofis fayllari
def extract_docx(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def extract_xlsx(data: bytes, max_rows: int = 2000) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append(f"## Sheet: {ws.title}")
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max_rows:
                out.append(f"... (qolgan qatorlar qisqartirildi)")
                break
            if any(v is not None for v in row):
                out.append(",".join("" if v is None else str(v) for v in row))
    return "\n".join(out)


def extract_pptx(data: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    out = []
    for i, slide in enumerate(prs.slides, 1):
        out.append(f"## Slide {i}")
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                out.append(shape.text_frame.text)
    return "\n".join(out)


OFFICE_EXTRACTORS = {".docx": extract_docx, ".xlsx": extract_xlsx, ".xlsm": extract_xlsx, ".pptx": extract_pptx}
