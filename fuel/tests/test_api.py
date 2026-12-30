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

    def test_calls_the_map_api_once_even_when_repeated_or_drawn(self):
        self.ask()
        self.ask()
        self.ask(view="map")
        self.assertEqual(self.map_api.call_count, 1)

    def test_starts_with_a_full_tank_and_pays_for_it_at_the_average_price(self):
        body = self.ask().json()
        # 600 miles need 60 gallons: 50 from the full tank and 10 from the cheapest station.
        self.assertEqual(body["starting_fuel"], {
            "gallons_used": 50, "price_per_gallon": 2.5, "cost": 125})
        self.assertEqual([(s["name"], s["gallons"], s["cost"]) for s in body["fuel_stops"]],
                         [("Cheap middle", 10, 30)])
        self.assertEqual(body["total_gallons_used"], 60)
        self.assertEqual((body["paid_at_stops"], body["total_fuel_cost"]), (30, 155))
        self.assertIn("/map/?", body["map_url"])

    def add_station(self, name, longitude, price, state="KS"):
        FuelStation.objects.create(opis_id=FuelStation.objects.count() + 1, name=name, address="",
                                   city="X", state=state, price=price, at_exit=True, latitude=40,
                                   longitude=longitude)
        _all_stations.cache_clear()

    def test_can_buy_fuel_in_canada(self):
        self.add_station("Canadian", -94.0, 2.0, state="ON")
        body = self.ask().json()
        self.assertEqual([(s["name"], s["state"]) for s in body["fuel_stops"]],
                         [("Canadian", "ON")])
        # The first tank was filled in the USA, so only US stations count for its price.
        self.assertEqual(body["starting_fuel"]["price_per_gallon"], 2.5)

    def test_an_extra_stop_must_save_more_than_5_dollars(self):
        # 760 miles, so 26 gallons to buy. The new station is at mile 520, out of reach without
        # the first stop, and 24 of the gallons can wait for it.
        self.map_api.return_value = osrm_answer(760, [[-100, 40], [-85.62, 40]])
        self.add_station("30 cents cheaper", -90.16, 2.7)
        names = [s["name"] for s in self.ask().json()["fuel_stops"]]
        self.assertEqual(names, ["Cheap middle", "30 cents cheaper"])

        FuelStation.objects.filter(price=2.7).update(price=2.9)  # saves only 2.40 dollars
        _all_stations.cache_clear()
        self.assertEqual([s["name"] for s in self.ask().json()["fuel_stops"]], ["Cheap middle"])

    def test_500_miles_need_no_stop_and_501_do(self):
        for miles, stops in [(500, 0), (501, 1)]:
            with self.subTest(miles=miles):
                cache.clear()
                self.map_api.return_value = osrm_answer(miles, [[-100, 40], [-90.5, 40]])
                self.assertEqual(len(self.ask().json()["fuel_stops"]), stops)

    def test_the_parts_add_up_to_the_total_to_the_cent(self):
        FuelStation.objects.filter(name="Cheap middle").update(price=3.017)
        for miles in range(480, 600):
            cache.clear()
            self.map_api.return_value = osrm_answer(miles, [[-100, 40], [-88.65, 40]])
            body = self.ask().json()
            start, stops = body["starting_fuel"], body["fuel_stops"]
            self.assertEqual(body["paid_at_stops"], round(sum(s["cost"] for s in stops), 2))
            self.assertEqual(body["total_fuel_cost"],
                             round(start["cost"] + body["paid_at_stops"], 2))
            for gallons, part in [(start["gallons_used"], start),
                                  *((s["gallons"], s) for s in stops)]:
                self.assertAlmostEqual(gallons * part["price_per_gallon"], part["cost"],
                                       delta=0.00501)

    def test_a_gap_in_the_price_file_is_explained_and_the_road_is_asked_only_once(self):
        FuelStation.objects.exclude(name="Near start").delete()  # the only one left, at mile 5
        for _ in range(2):
            answer = self.ask()
            self.assertEqual(answer.status_code, 422)
            self.assertIn("after mile 5, and the finish is too far", answer.json()["error"])
        self.assertEqual(self.map_api.call_count, 1)

        self.map_api.return_value = osrm_answer(1200, [[-100, 40], [-77.3, 40]])
        self.add_station("Too far", -82, 3)
        cache.clear()
        self.assertIn("between mile 5 and mile 952", self.ask().json()["error"])

    def test_a_short_trip_is_never_free(self):
        self.map_api.return_value = osrm_answer(200, [[-100, 40], [-96.2, 40]])
        body = self.ask().json()
        self.assertEqual(body["fuel_stops"], [])
        self.assertEqual(body["total_fuel_cost"], 50)  # 20 gallons at 2.5

    def test_the_answer_shows_the_place_as_it_was_asked(self):
        self.ask()
        self.assertEqual(self.ask(start="40,-100").json()["start"]["name"], "40.0,-100.0")
        self.assertEqual(self.map_api.call_count, 1)

    def test_a_post_gets_the_same_error_shape(self):
        answer = self.client.post(reverse("route"))
        self.assertEqual(answer.status_code, 405)
        self.assertEqual(list(answer.json()), ["error"])

    def test_another_start_or_finish_asks_for_another_road(self):
        self.ask()
        self.ask(start="Detroit, KS")
        self.ask(finish="Detroit, KS")
        self.assertEqual(self.map_api.call_count, 3)

    def test_a_place_far_from_any_road_is_refused(self):
        answer = self.map_api.return_value.json()
        answer["waypoints"] = [{"distance": 160_000}, {"distance": 5}]
        self.map_api.return_value = Mock(status_code=200, json=lambda: answer)
        response = self.ask()
        self.assertEqual(response.status_code, 422)
        self.assertIn("99 miles from the closest road", response.json()["error"])

    def test_strange_map_api_answers_are_a_502(self):
        for answer in [None, [], "busy", {}, {"code": "Ok"}, {"code": "Ok", "routes": []},
                       {"code": "Ok", "routes": [{"distance": None}]}, {"code": "InvalidQuery"},
                       {"code": "Ok", "routes": [{"distance": 1, "duration": 1,
                                                  "geometry": {"coordinates": []}}]}]:
            with self.subTest(answer=answer):
                self.map_api.return_value = Mock(status_code=200, json=lambda: answer)
                self.assertEqual(self.ask().status_code, 502)

    def test_strange_address_answers_are_a_502(self):
        for answer in [None, {}, [None], [{}], [{"display_name": "X", "lat": "?", "lon": "1"}]]:
            with self.subTest(answer=answer):
                self.map_api.return_value = Mock(status_code=200, json=lambda: answer)
                self.assertEqual(self.ask(start="1 Main St, Westville, KS").status_code, 502)

    def test_input_errors_are_plain_text(self):
        for view in ["route", "map"]:
            with self.subTest(view=view):
                answer = self.ask(view=view, start=" ")
                self.assertContains(answer, "start: This field may not be blank.", status_code=400)
                self.assertNotContains(answer, "ErrorDetail", status_code=400)

    def test_bad_input_never_reaches_the_map_api(self):
        for start in ["", "Toronto, ON"]:
            with self.subTest(start=start):
                self.assertEqual(self.ask(start=start).status_code, 400)
        self.map_api.assert_not_called()

    def test_full_address_adds_one_call_and_is_remembered(self):
        route = self.map_api.return_value
        found = Mock(status_code=200, json=lambda: [{"display_name": "1 Main St, Westville, Kansas",
                                    "lat": "40", "lon": "-100",
                                    "address": {"country": "United States"}}])
        self.map_api.side_effect = lambda url, **kwargs: found if "search" in url else route
        for _ in range(2):
            body = self.ask(start="1 Main St, Westville, KS").json()
        self.assertEqual(body["start"]["name"], "1 Main St, Westville, Kansas")
        self.assertEqual(self.map_api.call_count, 2)

    def test_a_place_in_another_country_is_refused(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [{
            "display_name": "Toronto, Ontario, Canada", "lat": "43.65", "lon": "-79.38",
            "address": {"country": "Canada"}}])
        City.objects.create(name="Toronto", key="toronto", state="ON", country="CA",
                            latitude=43.65, longitude=-79.38, population=2_600_000)
        for start in ["Toronto", "Toronto, Ontario", "Toronto, Canada", "Toronto, CA",
                      "Toronto, Ontario, CA"]:
            with self.subTest(start=start):
                self.map_api.reset_mock()
                answer = self.ask(start=start)
                self.assertEqual(answer.status_code, 400)
                self.assertIn("is in Canada, not in the USA", answer.json()["error"])
                self.assertEqual(self.map_api.call_count, 1)  # no route is asked for
                self.assertNotIn("countrycodes", self.map_api.call_args.kwargs["params"])

    def test_coordinates_near_a_border_are_checked_with_the_address_service(self):
        route = self.map_api.return_value
        for country, status, calls in [("Canada", 400, 1), ("United States", 200, 2)]:
            with self.subTest(country=country):
                cache.clear()
                self.map_api.reset_mock()
                found = Mock(status_code=200, json=lambda: [{
                    "display_name": "Riverside", "lat": "42.3", "lon": "-83.0",
                    "address": {"country": country}}])
                self.map_api.side_effect = lambda url, **kwargs: (
                    found if "search" in url else route)
                # The closest city is Detroit, but that does not say on which side the point is.
                self.assertEqual(self.ask(start="42.32,-83.04").status_code, status)
                self.assertEqual(self.map_api.call_count, calls)

    def test_coordinates_far_from_a_border_need_no_extra_call(self):
        self.assertEqual(self.ask(start="40.0,-100.0").status_code, 200)
        self.assertEqual(self.map_api.call_count, 1)

    def test_a_small_town_is_found_by_the_address_search(self):
        City.objects.create(name="Holly Springs", key="hollysprings", state="MS", country="US",
                            latitude=31.3, longitude=-90.0, population=7_901)  # the wrong one
        route = self.map_api.return_value
        found = Mock(status_code=200, json=lambda: [{
            "display_name": "Holly Springs, Marshall County, Mississippi", "lat": "34.77",
            "lon": "-89.45"}])
        nothing = Mock(status_code=200, json=lambda: [])
        self.map_api.side_effect = lambda url, **kwargs: found if "search" in url else route
        for _ in range(2):
            body = self.ask(start="Holly Springs, MS").json()
        self.assertEqual(body["start"], {
            "name": "Holly Springs, MS", "latitude": 34.77, "longitude": -89.45})
        self.assertEqual(self.map_api.call_count, 2)

        cache.clear()  # when the address service does not know the town, our table is used
        self.map_api.side_effect = lambda url, **kwargs: nothing if "search" in url else route
        self.assertEqual(self.ask(start="Holly Springs, MS").json()["start"]["latitude"], 31.3)

    def test_only_a_name_means_the_largest_city_or_else_an_address_search(self):
        for name, state, population in [("Marion", "IA", 41_000), ("Marion", "OH", 36_000),
                                        ("Toronto", "OH", 5_000)]:
            City.objects.create(name=name, key=city_key(name), state=state, country="US",
                                latitude=40, longitude=-100, population=population)
        self.assertEqual(self.ask(start="Marion").json()["start"]["name"], "Marion, IA")
        self.map_api.return_value = Mock(status_code=200, json=lambda: [{
            "display_name": "Toronto, Ontario, Canada", "lat": "43.65", "lon": "-79.38",
            "address": {"country": "Canada"}}])
        self.assertIn("is in Canada", self.ask(start="Toronto").json()["error"])

    def test_the_answer_has_the_road_and_all_details_of_a_stop(self):
        body = self.ask().json()
        self.assertEqual(body["fuel_stops"], [{
            "stop": 1, "name": "Cheap middle", "address": "", "city": "X", "state": "KS",
            "latitude": 40, "longitude": -95, "position": "highway exit", "mile": 264.3,
            "price_per_gallon": 3, "gallons": 10, "cost": 30}])
        self.assertEqual(body["route"], {
            "type": "LineString", "coordinates": [[-100, 40], [-88.65, 40]]})
        self.assertEqual(body["drive_hours"], 10)
        self.assertTrue(body["map_url"].endswith(
            "/map/?start=Westville%2C+KS&finish=Saint+Easton%2C+KS"))
        FuelStation.objects.update(at_exit=False)
        _all_stations.cache_clear()
        self.assertEqual(self.ask().json()["fuel_stops"][0]["position"], "city centre")

    def test_a_zip_code_is_searched_only_in_the_usa(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        for start, limit in [("78701", "us"), ("1 Main St, Austin, TX 78701", None)]:
            with self.subTest(start=start):
                self.ask(start=start)
                self.assertEqual(self.map_api.call_args.kwargs["params"].get("countrycodes"), limit)

    def test_a_landmark_in_the_usa_needs_no_state(self):
        route = self.map_api.return_value
        found = Mock(status_code=200, json=lambda: [{
            "display_name": "Big Tower, Westville, Kansas, United States", "lat": "40",
            "lon": "-100", "address": {"country": "United States"}}])
        self.map_api.side_effect = lambda url, **kwargs: found if "search" in url else route
        self.assertEqual(self.ask(start="Big Tower").status_code, 200)

    def test_a_misspelled_city_gets_a_suggestion_without_a_call(self):
        answer = self.ask(start="Westvile, KS")
        self.assertEqual(answer.status_code, 400)
        self.assertIn('Did you mean "Westville, KS"?', answer.json()["error"])
        self.map_api.assert_not_called()
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        self.assertNotIn("Did you mean", self.ask(start="West Westville, KS").json()["error"])

    def test_unknown_address(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        answer = self.ask(start="no such place at all")
        self.assertEqual(answer.status_code, 400)
        self.assertIn("or only the city and state", answer.json()["error"])

    def test_a_suite_or_apartment_number_is_not_searched(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: [])
        for start, searched in [
                ("1 Main St Suite 100, Austin, TX", "1 Main St, Austin, TX"),
                ("1 Main St, Ste. 4B, Austin, TX", "1 Main St, Austin, TX"),
                ("1 Main St apt b, Austin, TX", "1 Main St, Austin, TX"),
                ("1 Main St, Unit #7, Austin, TX", "1 Main St, Austin, TX"),
                ("1 Main St, Sault Ste. Marie, MI", "1 Main St, Sault Ste. Marie, MI")]:
            with self.subTest(start=start):
                cache.clear()
                self.ask(start=start)
                self.assertEqual(self.map_api.call_args.kwargs["params"]["q"], searched)

    def test_map_api_down(self):
        self.map_api.side_effect = requests.Timeout("too slow")
        with self.assertLogs("fuel.services.map_api", "WARNING"):
            self.assertEqual(self.ask().status_code, 502)

    def test_no_road(self):
        self.map_api.return_value = Mock(status_code=200, json=lambda: {"code": "NoRoute"})
        self.assertEqual(self.ask().status_code, 422)

    def test_prices_not_loaded(self):
        FuelStation.objects.all().delete()
        answer = self.ask()
        self.assertEqual(answer.status_code, 503)
        self.assertIn("load_data", answer.json()["error"])
        City.objects.all().delete()
        self.assertEqual(self.ask(start="40,-100").status_code, 503)
        self.map_api.assert_not_called()

    def test_other_ways_to_write_a_city(self):
        for start in ["westville , ks", "Westville, Kansas", "Westville, KS, USA", "Westville",
                      "Westville KS"]:
            with self.subTest(start=start):
                self.assertEqual(self.ask(start=start).json()["start"]["name"], "Westville, KS")

    def test_address_service_answers_with_an_error(self):
        self.map_api.return_value = Mock(status_code=400, json=lambda: {"error": "bad request"})
        self.assertEqual(self.ask(start="1 Main St, Westville, KS").status_code, 502)

    @patch("fuel.services.map_api.time.sleep")
    def test_tries_again_when_the_map_api_is_busy(self, sleep):
        self.map_api.side_effect = [Mock(status_code=429), self.map_api.return_value]
        self.assertEqual(self.ask().status_code, 200)

    def test_map_page(self):
        page = self.ask(view="map")
        self.assertContains(page, "1 fuel stop,")
        self.assertContains(page, "total fuel cost $155.00")
        self.assertContains(page, '<script id="trip"')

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
