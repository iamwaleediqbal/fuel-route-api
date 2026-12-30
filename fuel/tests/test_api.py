from unittest.mock import Mock, patch

import requests
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from fuel.models import City, FuelStation
from fuel.services.places import _names_the_usa, city_key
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

    def test_empty_tank_buys_everything_on_the_way(self):
        body = self.ask(start_gallons=0).json()
        self.assertEqual([s["name"] for s in body["fuel_stops"]], ["Near start", "Cheap middle"])
        self.assertEqual(body["distance_miles"], 600)
        self.assertEqual(body["starting_fuel"]["cost"], 0)
        self.assertAlmostEqual(sum(s["gallons"] for s in body["fuel_stops"]), 60)
        self.assertAlmostEqual(body["total_fuel_cost"],
                               sum(s["cost"] for s in body["fuel_stops"]), places=1)
        self.assertIn("/map/?", body["map_url"])

    def test_calls_the_map_api_once_even_when_repeated_or_drawn(self):
        self.ask()
        self.ask()
        self.ask(view="map")
        self.assertEqual(self.map_api.call_count, 1)

    def test_starts_with_a_full_tank_and_pays_for_it_at_the_average_price(self):
        body = self.ask().json()
        # 600 miles need 60 gallons. 47.5 come from the full tank, 2.5 stay in it as a reserve.
        self.assertEqual(body["starting_fuel"], {
            "gallons_in_tank": 50, "gallons_used": 47.5, "price_per_gallon": 2.5, "cost": 118.75})
        self.assertAlmostEqual(sum(s["gallons"] for s in body["fuel_stops"]), 12.5)
        self.assertEqual(body["total_gallons_used"], 60)
        self.assertAlmostEqual(body["total_fuel_cost"],
                               118.75 + sum(s["cost"] for s in body["fuel_stops"]), places=1)

    def test_custom_starting_fuel(self):
        body = self.ask(start_gallons=20).json()
        self.assertEqual(body["starting_fuel"]["gallons_used"], 17.5)
        self.assertAlmostEqual(sum(s["gallons"] for s in body["fuel_stops"]), 42.5)

    def test_a_short_trip_is_never_free(self):
        self.map_api.return_value = osrm_answer(200, [[-100, 40], [-96.2, 40]])
        body = self.ask().json()
        self.assertEqual(body["fuel_stops"], [])
        self.assertEqual(body["total_fuel_cost"], 50)  # 20 gallons at 2.5

    def test_starting_fuel_must_fit_in_the_tank(self):
        for gallons in ["51", "-1", "lots", "nan"]:
            with self.subTest(gallons=gallons):
                self.assertEqual(self.ask(start_gallons=gallons).status_code, 400)

    def test_empty_tank_uses_the_closest_station_not_the_cheapest(self):
        FuelStation.objects.create(opis_id=4, name="Cheap but 14 miles away", address="", city="X",
                                   state="KS", price=1.5, at_exit=True, latitude=40.2,
                                   longitude=-100)
        body = self.ask(start_gallons=0).json()
        self.assertEqual(body["fuel_stops"][0]["name"], "Near start")

    def test_input_errors_are_plain_text(self):
        for view in ["route", "map"]:
            with self.subTest(view=view):
                answer = self.ask(view=view, start=" ", start_gallons=60)
                self.assertContains(answer, "start: This field may not be blank.", status_code=400)
                self.assertContains(answer, "start_gallons: Ensure", status_code=400)
                self.assertNotContains(answer, "ErrorDetail", status_code=400)

    def test_blank_start_gallons_means_a_full_tank_and_the_map_link_opens(self):
        body = self.ask(start_gallons="").json()
        self.assertEqual(body["starting_fuel"]["gallons_in_tank"], 50)
        self.assertEqual(self.client.get(body["map_url"]).status_code, 200)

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

    def test_a_place_in_another_country_is_refused(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [{
            "display_name": "Toronto, Ontario, Canada", "lat": "43.65", "lon": "-79.38",
            "address": {"country": "Canada"}}])
        for start in ["Toronto, Ontario", "Toronto, Canada", "Toronto"]:
            with self.subTest(start=start):
                self.map_api.reset_mock()
                answer = self.ask(start=start)
                self.assertEqual(answer.status_code, 400)
                self.assertIn("is in Canada, not in the USA", answer.json()["error"])
                self.assertEqual(self.map_api.call_count, 1)  # no route is asked for
                self.assertNotIn("countrycodes", self.map_api.call_args.kwargs["params"])

    def test_a_landmark_in_the_usa_needs_no_state(self):
        route = self.map_api.return_value
        found = Mock(status_code=200, json=lambda: [{
            "display_name": "Big Tower, Westville, Kansas, United States", "lat": "40",
            "lon": "-100", "address": {"country": "United States"}}])
        self.map_api.side_effect = lambda url, **kwargs: found if "search" in url else route
        self.assertEqual(self.ask(start="Big Tower").status_code, 200)

    def test_searches_only_the_usa_when_the_text_names_it(self):
        for text, expected in [
                ("1 Main St, Westville, KS", True), ("1 Main St, Austin, TX 78701", True),
                ("1 Main St, Austin, Texas", True), ("1 Main St, Austin, USA", True),
                ("78701", True), ("Toronto, Ontario", False), ("Big Tower", False)]:
            with self.subTest(text=text):
                self.assertEqual(_names_the_usa(text), expected)

    def test_unknown_address(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        self.assertEqual(self.ask(start="no such place at all").status_code, 400)

    def test_map_api_down(self):
        self.map_api.side_effect = requests.Timeout
        self.assertEqual(self.ask().status_code, 502)

    def test_no_road(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: {"code": "NoRoute"})
        self.assertEqual(self.ask().status_code, 422)

    def test_prices_not_loaded(self):
        FuelStation.objects.all().delete()
        answer = self.ask()
        self.assertEqual(answer.status_code, 503)
        self.assertIn("load_data", answer.json()["error"])

    def test_other_ways_to_write_a_city(self):
        for start in ["westville , ks", "Westville, Kansas", "Westville, KS, USA", "Westville"]:
            with self.subTest(start=start):
                self.assertEqual(self.ask(start=start).json()["start"]["name"], "Westville, KS")

    def test_start_far_from_any_station(self):
        self.map_api.return_value = osrm_answer(500, [[-104.4, 40], [-95, 40]])
        self.assertEqual(self.ask(start="Far West, KS").status_code, 200)
        answer = self.ask(start="Far West, KS", start_gallons=0)
        self.assertEqual(answer.status_code, 422)
        self.assertIn("after mile 0", answer.json()["error"])

    def test_gap_in_the_price_file_is_explained(self):
        FuelStation.objects.filter(name="Cheap middle").delete()
        answer = self.ask(start_gallons=0)
        self.assertEqual(answer.status_code, 422)
        self.assertIn("after mile 0", answer.json()["error"])

    def test_address_service_answers_with_an_error(self):
        self.map_api.return_value = Mock(status_code=400, json=lambda: {"error": "bad request"})
        self.assertEqual(self.ask(start="1 Main St, Westville, KS").status_code, 502)

    @patch("fuel.services.map_api.time.sleep")
    def test_tries_again_when_the_map_api_is_busy(self, sleep):
        self.map_api.side_effect = [Mock(status_code=429), self.map_api.return_value]
        self.assertEqual(self.ask().status_code, 200)

    def test_map_page(self):
        self.assertContains(self.ask(view="map"), "1 fuel stop,")

    def test_home_page_shows_the_form_without_calling_the_map_api(self):
        page = self.client.get("/")
        self.assertContains(page, 'name="start"')
        self.assertNotContains(page, 'id="map"')
        self.map_api.assert_not_called()

    def test_map_page_keeps_what_the_user_typed(self):
        self.assertContains(self.ask(view="map"), 'value="Westville, KS"')
        page = self.ask(view="map", start="Toronto, ON")
        self.assertContains(page, "ON is not a US state.", status_code=400)
        self.assertContains(page, 'value="Toronto, ON"', status_code=400)
