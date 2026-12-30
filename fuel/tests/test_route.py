import math
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TestCase

from fuel.models import City, FuelStation
from fuel.services.map_api import MAX_POINTS, Route, get_routes
from fuel.services.places import Place, _northern_cities, miles_in_canada
from fuel.services.planner import _find_road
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
            [route] = get_routes(Place("A", 40, -100), Place("B", 41, -99))

        call.assert_called_once()
        self.assertTrue(call.call_args.args[0].endswith("/route/v1/driving/-100,40;-99,41"))
        self.assertEqual(call.call_args.kwargs["params"],
                         {"overview": "full", "geometries": "geojson", "alternatives": 3})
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

    def add(self, name, longitude, latitude):
        FuelStation.objects.create(
            opis_id=FuelStation.objects.count(), name=name, address="", city="X", state="KS",
            price=3, at_exit=True, latitude=latitude, longitude=longitude)

    def found(self):
        _all_stations.cache_clear()
        self.addCleanup(_all_stations.cache_clear)
        return stations_along(self.route, max_miles=3)

    def test_in_the_order_of_the_road_with_the_right_miles(self):
        self.add("north", -99, 40.75)
        self.add("west", -99.75, 40)
        self.add("off the end", -100.5, 40)
        self.assertEqual([(item.station.name, round(item.mile, 3)) for item in self.found()],
                         [("west", 25), ("north", 175)])

    def test_only_stations_within_3_miles_of_the_road(self):
        for miles in (2.9, 3.1):
            self.add(f"south {miles}", -99.5, 40 - miles / 69)
            self.add(f"east {miles}", -99 + miles / EAST, 40.001)
        self.assertEqual([item.station.name for item in self.found()], ["south 2.9", "east 2.9"])


class MilesInCanadaTests(TestCase):
    def test_counts_the_part_that_is_closer_to_canadian_cities(self):
        for name, country, longitude in [("Buffalo", "US", -79), ("London", "CA", -80.9),
                                         ("Detroit", "US", -83)]:
            City.objects.create(name=name, key=name.lower(), state="X", country=country,
                                latitude=43, longitude=longitude, population=1)
        _northern_cities.cache_clear()
        self.addCleanup(_northern_cities.cache_clear)
        points = [[-79, 43], [-83, 43]]  # the middle half is closer to London
        self.assertEqual(miles_in_canada(Route(200, 4, points, [0, 200])), 100)
        south = [[longitude, 41] for longitude, _ in points]  # Canada does not reach this far
        self.assertEqual(miles_in_canada(Route(200, 4, south, [0, 200])), 0)


class LakeErieTests(TestCase):
    def test_goes_south_of_the_lake_with_one_call(self):
        detroit, chicago = Place("Detroit", 42.33, -83.05), Place("Chicago", 41.85, -87.65)
        buffalo, new_york = Place("Buffalo", 42.89, -78.88), Place("New York", 40.71, -74.01)
        port_huron, hartford = Place("Port Huron", 42.97, -82.42), Place("Hartford", 41.76, -72.69)
        houston, boston = Place("Houston", 29.76, -95.36), Place("Boston", 42.36, -71.06)
        for start, finish, through_ohio in [
            (detroit, buffalo, True), (buffalo, detroit, True), (port_huron, hartford, True),
            (detroit, new_york, False), (houston, boston, False), (chicago, detroit, False),
        ]:
            with self.subTest(start=start.name, finish=finish.name), \
                    patch("fuel.services.planner.get_routes") as get_routes:
                get_routes.return_value = [Route(100, 2, [[-90, 40], [-89, 40]], [0, 100])]
                _find_road(start, finish)
                get_routes.assert_called_once()
                middle = [place.name for place in get_routes.call_args.args[1:-1]]
                self.assertEqual(middle, ["Elyria, OH"] if through_ohio else [])
