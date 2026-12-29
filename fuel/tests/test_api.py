from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from fuel.models import City, FuelStation
from fuel.services.places import city_key
from fuel.services.stations import _all_stations


def osrm_answer(miles, points):
    return Mock(status_code=200, json=lambda: {"code": "Ok", "routes": [{
        "distance": miles * 1609.344, "duration": 3600 * miles / 60,
        "geometry": {"type": "LineString", "coordinates": points}}]})


class RouteApiTests(TestCase):
    """A straight road along latitude 40. The map API is always faked here."""

    @classmethod
    def setUpTestData(cls):
        for name, country, latitude, longitude in [
                ("Westville", "US", 40, -100.0), ("St. Easton", "US", 40, -88.65),
                ("Detroit", "US", 42.33, -83.05), ("Windsor", "CA", 42.30, -83.02),
                ("Far West", "US", 40, -120)]:
            City.objects.create(name=name, key=city_key(name), state="KS", country=country,
                                latitude=latitude, longitude=longitude, population=200_000)
        stations = [(1, "Near start", -99.9, 40, 3.5), (2, "Cheap middle", -95.0, 40, 3.0),
                    (3, "Cheapest but far away", -95.0, 42, 1.0)]
        for opis_id, name, longitude, latitude, price in stations:
            FuelStation.objects.create(opis_id=opis_id, name=name, address="", city="X",
                                       state="KS", price=price, at_exit=True, latitude=latitude,
                                       longitude=longitude)

    def setUp(self):
        cache.clear()
        _all_stations.cache_clear()
        patcher = patch("fuel.services.map_api.requests.get",
                        return_value=osrm_answer(600, [[-100, 40], [-88.65, 40]]))
        self.map_api = patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self, view="route", **params):
        params = {"start": "Westville, KS", "finish": "Saint Easton, KS", **params}
        return self.client.get(reverse(view), params)

    def test_returns_route_stops_and_total(self):
        body = self.ask().json()
        self.assertEqual([s["name"] for s in body["fuel_stops"]], ["Near start", "Cheap middle"])
        self.assertEqual(body["distance_miles"], 600)
        self.assertAlmostEqual(body["total_gallons_bought"], 60)
        self.assertAlmostEqual(body["total_fuel_cost"],
                               sum(s["cost"] for s in body["fuel_stops"]), places=1)
        self.assertIn("/map/?", body["map_url"])

    def test_calls_the_map_api_once_even_when_repeated_or_drawn(self):
        self.ask()
        self.ask()
        self.ask(view="map")
        self.assertEqual(self.map_api.call_count, 1)

    def test_start_full_buys_less(self):
        body = self.ask(start_full="true").json()
        # 600 miles, minus the 475 we may use of the first tank.
        self.assertAlmostEqual(body["total_gallons_bought"], 12.5)

    def test_bad_input_never_reaches_the_map_api(self):
        for start in ["", "Toronto, ON", "51.5,-0.12", "42.30,-83.02"]:
            with self.subTest(start=start):
                self.assertEqual(self.ask(start=start).status_code, 400)
        self.map_api.assert_not_called()

    def test_full_address_adds_one_call_and_is_remembered(self):
        route = self.map_api.return_value
        found = Mock(status_code=200, json=lambda: [{"display_name": "1 Main St, Westville, Kansas",
                                    "lat": "40", "lon": "-100"}])
        self.map_api.side_effect = lambda url, **kwargs: found if "search" in url else route
        for _ in range(2):
            body = self.ask(start="1 Main St, Westville, KS").json()
        self.assertEqual(body["start"]["name"], "1 Main St, Westville, Kansas")
        self.assertEqual(self.map_api.call_count, 2)

    def test_unknown_address(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        self.assertEqual(self.ask(start="no such place at all").status_code, 400)

    def test_map_api_down(self):
        self.map_api.side_effect = requests.Timeout
        self.assertEqual(self.ask().status_code, 502)

    def test_no_road(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: {"code": "NoRoute"})
        self.assertEqual(self.ask().status_code, 422)

    def test_no_stations_on_the_way(self):
        FuelStation.objects.all().delete()
        self.assertEqual(self.ask().status_code, 422)

    def test_other_ways_to_write_a_city(self):
        for start in ["westville , ks", "Westville, Kansas", "Westville, KS, USA", "Westville"]:
            with self.subTest(start=start):
                self.assertEqual(self.ask(start=start).json()["start"]["name"], "Westville, KS")

    def test_no_station_near_the_start_assumes_a_full_tank(self):
        self.map_api.return_value = osrm_answer(500, [[-104.4, 40], [-95, 40]])
        body = self.ask(start="Far West, KS").json()
        self.assertTrue(body["started_with_full_tank"])
        self.assertIn("full tank", body["note"])

    @patch("fuel.services.map_api.time.sleep")
    def test_tries_again_when_the_map_api_is_busy(self, sleep):
        self.map_api.side_effect = [Mock(status_code=429), self.map_api.return_value]
        self.assertEqual(self.ask().status_code, 200)

    def test_map_page(self):
        self.assertContains(self.ask(view="map"), "2 fuel stops")
