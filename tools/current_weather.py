"""Look up current conditions at a named location via Open-Meteo."""

import re
from typing import Any

import httpx


WEATHER_TOOL = {
    "name": "get_current_weather",
    "description": "Look up current weather for a city or postal code using Open-Meteo.",
    "parameters": {
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "City or postal code. An administrative region can follow a comma, e.g. Paris, Texas.",
            },
            "country_code": {"type": "string", "description": "Optional two-letter ISO country code, e.g. CN."},
        },
        "required": ["location"],
        "additionalProperties": False,
    },
}


GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CURRENT_FIELDS = (
    "temperature_2m", "apparent_temperature", "relative_humidity_2m",
    "precipitation", "weather_code", "wind_speed_10m",
)
CONDITIONS = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Light rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Light snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Light snow showers", 86: "Heavy snow showers", 95: "Thunderstorm",
    96: "Thunderstorm with slight hail", 97: "Heavy thunderstorm", 99: "Thunderstorm with heavy hail",
}


def get_payload(client: httpx.Client, url: str, params: dict[str, Any]) -> dict[str, Any]:
    response = client.get(url, params=params)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("Invalid Open-Meteo response.")
    return payload


def describe_location(place: dict[str, Any]) -> dict[str, Any]:
    return {key: place[key] for key in ("name", "admin1", "country", "country_code") if key in place}


def current_weather(location: str, country_code: str | None = None) -> dict[str, Any]:
    geocoding_params = {"name": location, "count": 5, "language": "en"}
    if country_code:
        geocoding_params["countryCode"] = country_code
    try:
        with httpx.Client(timeout=8.0) as client:
            results = get_payload(client, GEOCODING_URL, geocoding_params).get("results", [])
            if not isinstance(results, list) or any(not isinstance(place, dict) for place in results):
                raise ValueError("Invalid location results.")
            if not results:
                return {"error": "Location not found. Try a city name or postal code, with its country."}

            name = location.partition(",")[0].strip().casefold().removesuffix("市")
            exact = [
                place for place in results
                if str(place.get("name", "")).casefold().removesuffix("市") == name
            ]
            areas = {(place.get("country_code"), place.get("admin1")) for place in exact}
            if len(areas) > 1:
                return {
                    "error": "Multiple locations match. Ask which country or region the user means.",
                    "candidates": [describe_location(place) for place in exact],
                }
            place = (exact or results)[0]
            payload = get_payload(client, FORECAST_URL, {
                "latitude": place["latitude"], "longitude": place["longitude"],
                "current": ",".join(CURRENT_FIELDS), "timezone": "auto",
                "temperature_unit": "celsius", "wind_speed_unit": "kmh", "precipitation_unit": "mm",
            })
            current = payload["current"]
            if not isinstance(current["time"], str) or type(current["temperature_2m"]) not in (int, float):
                raise ValueError("Open-Meteo did not provide current conditions.")
            code = current.get("weather_code")
            return {
                "source": "Open-Meteo",
                "location": describe_location(place),
                "timezone": payload["timezone"],
                "local_time": current["time"],
                "condition": CONDITIONS.get(code),
                "weather_code": code,
                "temperature_c": current["temperature_2m"],
                "feels_like_c": current.get("apparent_temperature"),
                "humidity_percent": current.get("relative_humidity_2m"),
                "precipitation_mm": current.get("precipitation"),
                "interval_seconds": current.get("interval"),
                "wind_kmh": current.get("wind_speed_10m"),
            }
    except httpx.TimeoutException:
        return {"error": "Open-Meteo timed out."}
    except httpx.HTTPError:
        return {"error": "Could not reach Open-Meteo or retrieve its weather data."}
    except (KeyError, TypeError, ValueError):
        return {"error": "Open-Meteo did not return usable current weather data."}


def get_current_weather(values: dict[str, Any]) -> dict[str, Any]:
    location = values.get("location")
    if not isinstance(location, str) or not 2 <= len(location.strip()) <= 120:
        return {"error": "location must be a city name or postal code of 2 to 120 characters."}
    country_code = values.get("country_code")
    if "country_code" in values:
        if not isinstance(country_code, str) or not re.fullmatch(r"[A-Za-z]{2}", country_code):
            return {"error": "country_code must be a two-letter ISO country code."}
        country_code = country_code.upper()
    search_name = ", ".join(part.strip() for part in location.replace("，", ",").split(","))
    return current_weather(search_name, country_code)
