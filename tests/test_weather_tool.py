import unittest
from unittest.mock import patch

import httpx

from agent.tools.registry import execute_tool


class WeatherToolTest(unittest.TestCase):
    def test_queries_resolved_city_and_returns_current_conditions(self):
        city = {
            "name": "Paris", "admin1": "Texas", "country": "United States", "country_code": "US",
            "latitude": 33.66, "longitude": -95.55,
        }

        def handler(request):
            if request.url.host == "geocoding-api.open-meteo.com":
                self.assertEqual(request.url.params["name"], "Paris, Texas")
                self.assertEqual(request.url.params["countryCode"], "US")
                return httpx.Response(200, json={"results": [city]})
            self.assertEqual(request.url.host, "api.open-meteo.com")
            self.assertEqual(request.url.params["latitude"], "33.66")
            self.assertEqual(request.url.params["longitude"], "-95.55")
            self.assertEqual(request.url.params["timezone"], "auto")
            return httpx.Response(200, json={
                "timezone": "America/Chicago",
                "current": {
                    "time": "2026-11-27T09:15", "interval": 900, "temperature_2m": 12.4,
                    "apparent_temperature": 10.0, "relative_humidity_2m": 84, "precipitation": 0.2,
                    "weather_code": 61, "wind_speed_10m": 18.0,
                },
            })

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch("agent.tools.current_weather.httpx.Client", return_value=client):
            result = execute_tool("get_current_weather", '{"location":"Paris，Texas","country_code":"us"}')
        self.assertEqual(result["location"]["admin1"], "Texas")
        self.assertEqual(result["local_time"], "2026-11-27T09:15")
        self.assertEqual(result["condition"], "Light rain")
        self.assertEqual(result["temperature_c"], 12.4)
        self.assertEqual(result["interval_seconds"], 900)

    def test_same_named_cities_return_candidates_without_querying_weather(self):
        def handler(request):
            self.assertEqual(request.url.host, "geocoding-api.open-meteo.com")
            return httpx.Response(200, json={"results": [
                {"name": "Paris", "admin1": "Île-de-France", "country_code": "FR"},
                {"name": "Paris", "admin1": "Texas", "country_code": "US"},
            ]})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch("agent.tools.current_weather.httpx.Client", return_value=client):
            result = execute_tool("get_current_weather", '{"location":"Paris"}')
        self.assertIn("error", result)
        self.assertEqual([place["country_code"] for place in result["candidates"]], ["FR", "US"])

    def test_invalid_arguments_do_not_trigger_http(self):
        with patch("agent.tools.current_weather.current_weather") as weather:
            for arguments in ('{}', '{"location":" "}', '{"location":"Paris","country_code":"USA"}'):
                with self.subTest(arguments=arguments):
                    self.assertIn("error", execute_tool("get_current_weather", arguments))
            weather.assert_not_called()

    def test_unavailable_weather_service_returns_a_tool_error(self):
        client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503)))
        with patch("agent.tools.current_weather.httpx.Client", return_value=client):
            result = execute_tool("get_current_weather", '{"location":"深圳","country_code":"CN"}')
        self.assertIn("error", result)
