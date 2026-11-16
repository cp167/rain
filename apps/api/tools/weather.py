"""Weather, from Open-Meteo (free, no API key).

Two requests: one turns a place name into coordinates, one fetches the
forecast for those coordinates.
"""

from __future__ import annotations

from typing import Any

import httpx

from tools.base import Tool, ToolContext, ToolError, ToolResult

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Open-Meteo reports conditions as WMO weather codes.
WEATHER_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "heavy freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "heavy freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light showers", 81: "showers", 82: "violent showers",
    85: "snow showers", 86: "heavy snow showers",
    95: "thunderstorm", 96: "thunderstorm with hail",
    99: "thunderstorm with heavy hail",
}


def _describe(code: Any) -> str:
    return WEATHER_CODES.get(code, "unknown conditions")


async def get_weather(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    location = str(args.get("location", "")).strip()
    if not location:
        raise ToolError("No location was given.")

    try:
        days = max(1, min(int(args.get("days", 1)), 7))
    except (TypeError, ValueError):
        days = 1

    async with httpx.AsyncClient(timeout=8) as http:
        geo = await http.get(GEOCODE_URL, params={"name": location, "count": 1})
        geo.raise_for_status()
        places = geo.json().get("results") or []
        if not places:
            raise ToolError(f"Couldn't find a place called '{location}'.")
        place = places[0]

        forecast = await http.get(
            FORECAST_URL,
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,apparent_temperature,"
                           "relative_humidity_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,"
                         "precipitation_probability_max,weather_code",
                "timezone": "auto",
                "forecast_days": days,
            },
        )
        forecast.raise_for_status()
        body = forecast.json()

    current = body["current"]
    daily = body["daily"]

    place_name = ", ".join(
        part for part in (place.get("name"), place.get("admin1"), place.get("country")) if part
    )

    data = {
        "place": place_name,
        "units": {"temperature": "°C", "wind": "km/h"},
        "now": {
            "temperature": current["temperature_2m"],
            "feels_like": current["apparent_temperature"],
            "humidity_percent": current["relative_humidity_2m"],
            "wind_speed": current["wind_speed_10m"],
            "conditions": _describe(current["weather_code"]),
        },
        "forecast": [
            {
                "date": daily["time"][i],
                "high": daily["temperature_2m_max"][i],
                "low": daily["temperature_2m_min"][i],
                "rain_chance_percent": daily["precipitation_probability_max"][i],
                "conditions": _describe(daily["weather_code"][i]),
            }
            for i in range(len(daily["time"]))
        ],
    }

    summary = (
        f"{place.get('name', location)}: {round(current['temperature_2m'])}°C, "
        f"{_describe(current['weather_code'])}"
    )
    return ToolResult(data=data, summary=summary)


TOOLS = [
    Tool(
        name="get_weather",
        description=(
            "Get the current weather and a daily forecast for a city or place. "
            "Use for any question about weather, temperature, rain, or what to "
            "wear outside."
        ),
        parameters={
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "City or place name, e.g. 'Pilani' or 'Mumbai'.",
                },
                "days": {
                    "type": "integer",
                    "description": "How many days of forecast, 1 to 7. Default 1.",
                },
            },
            "required": ["location"],
        },
        handler=get_weather,
    ),
]
