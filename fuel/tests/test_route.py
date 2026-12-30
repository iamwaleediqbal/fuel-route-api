import math
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase

from fuel.models import FuelStation
from fuel.services.map_api import MAX_POINTS, Route, get_route
from fuel.services.places import Place
from fuel.services.stations import _all_stations, stations_along

EAST = 69 * math.cos(math.radians(40))  # miles in one degree of longitude at latitude 40


class GetRouteTests(SimpleTestCase):
    def test_asks_once_and_keeps_the_shape_and_the_miles(self):
        # 1 degree east in 2,100 small steps, then 1 degree north in one big step.
        points = [[-100 + i / 2100, 40] for i in range(2101)] + [[-99, 41]]
        miles = (EAST + 69) * 1.1  # a real road is a bit longer than the line on the map
        answer = Mock(status_code=200, json=lambda: {"code": "Ok", "routes": [{
            "distance": miles * 1609.344, "duration": 7200, "geometry": {"coordinates": points}}]})
        with patch("fuel.services.map_api.requests.get", return_value=answer) as call:
            route = get_route(Place("A", 40, -100), Place("B", 41, -99))

        call.assert_called_once()
        self.assertTrue(call.call_args.args[0].endswith("/route/v1/driving/-100,40;-99,41"))
        self.assertEqual(call.call_args.kwargs["params"],
                         {"overview": "full", "geometries": "geojson"})
        self.assertTrue(call.call_args.kwargs["timeout"])

        self.assertLessEqual(len(route.points), MAX_POINTS + 1)
        self.assertEqual((route.points[0], route.points[-1]), ([-100, 40], [-99, 41]))
        self.assertEqual(len(route.points), len(route.mile_at))
        self.assertAlmostEqual(route.mile_at[-1], miles)
        corner = route.points.index([-99, 40])
        self.assertAlmostEqual(route.mile_at[corner], EAST * 1.1, places=1)


class StationsAlongTests(TestCase):
    """The road goes 1 degree east and then 1 degree north. It is 200 miles, 100 on each side."""

    route = Route(200, 4, [[-100, 40], [-99, 40], [-99, 41]], [0, 100, 200])

    def add(self, name, longitude, latitude, at_exit=True):
        FuelStation.objects.create(
            opis_id=FuelStation.objects.count(), name=name, address="", city="X", state="KS",
            price=3, at_exit=at_exit, latitude=latitude, longitude=longitude)

    def found(self):
        _all_stations.cache_clear()
        self.addCleanup(_all_stations.cache_clear)
        return stations_along(self.route, max_miles_at_exit=3, max_miles_in_city=10)

    def test_in_the_order_of_the_road_with_the_right_miles(self):
        self.add("north", -99, 40.75)
        self.add("west", -99.75, 40)
        self.add("off the end", -100.5, 40)
        self.assertEqual([(item.station.name, round(item.mile, 3)) for item in self.found()],
                         [("west", 25), ("north", 175)])

    def test_a_station_at_an_exit_must_be_closer_than_one_in_a_city(self):
        for miles in (2, 5, 12):
            self.add(f"exit {miles}", -99.5, 40 - miles / 69)
            self.add(f"city {miles}", -99.4, 40 - miles / 69, at_exit=False)
            self.add(f"east {miles}", -99 + miles / EAST, 40.001)
        found = {item.station.name: round(item.miles_off, 1) for item in self.found()}
        self.assertEqual(found, {"exit 2": 2, "city 2": 2, "east 2": 2, "city 5": 5})
