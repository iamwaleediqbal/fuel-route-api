from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from fuel.management.commands.load_data import exit_numbers, nearest_exit
from fuel.models import City, FuelStation


class ExitTests(SimpleTestCase):
    city = City(name="Big Cabin", state="OK", country="US", latitude=36.54, longitude=-95.22)

    def test_reads_the_exit_number(self):
        for address, expected in [("I-44, EXIT 283 & US-69", ["283"]),
                                  ("I-290 EXIT 18A", ["18A", "18"]),
                                  ("I-80 EXIT 395 AT MILE 395", ["395"]),
                                  ("I-80 EX 360", ["360"]), ("I-10 EXIT, 139", ["139"]),
                                  ("I-35 EXT 138C", ["138C", "138"]), ("US-30 EXIT-202", ["202"]),
                                  ("I-65, RAYMOND EXIT", []), ("TEXAS 12", []),
                                  ("US-87", [])]:
            with self.subTest(address=address):
                self.assertEqual(exit_numbers(address), expected)

    def test_takes_the_exit_near_the_city(self):
        exits = {"283": [(40.0, -80.0), (36.57, -95.21)]}
        self.assertEqual(nearest_exit("I-44, EXIT 283", self.city, exits), (36.57, -95.21))

    def test_ignores_the_same_number_far_away(self):
        self.assertIsNone(nearest_exit("I-44, EXIT 283", self.city, {"283": [(40.0, -80.0)]}))


class LoadDataTests(TestCase):
    """Loads three tiny files instead of the real ones."""

    def load(self, prices, **options):
        with TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            data.mkdir()
            (data / "cities.csv").write_text(
                "NAME,STATE,COUNTRY,LATITUDE,LONGITUDE,POPULATION\nTomah,WI,US,43.98,-90.5,9000\n")
            (data / "us-exits.csv").write_text("EXIT,LATITUDE,LONGITUDE\n")
            (data / "fuel-prices.csv").write_text(
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                + "".join(f"9,KWIK TRIP,US-12,Tomah,WI,420,{price}\n" for price in prices)
                + "10,CANADA STOP,HWY 1,Calgary,AB,50,4.5\n")
            with self.settings(BASE_DIR=Path(folder)):
                call_command("load_data", stdout=StringIO(), **options)
        return FuelStation.objects.get()  # one station, so repeats and Canada are gone

    def test_a_repeated_station_gets_a_price_that_is_in_the_file(self):
        self.assertEqual(self.load([3.1, 3.4]).price, 3.1)
        self.assertEqual(self.load([3.1, 3.9, 3.4]).price, 3.4)

    def test_if_empty_does_not_load_twice(self):
        self.load([3.1])
        self.assertEqual(self.load([3.8], if_empty=True).price, 3.1)
