from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from fuel.management.commands.load_data import exit_number, nearest_exit
from fuel.models import City, FuelStation


class ExitTests(SimpleTestCase):
    city = City(name="Big Cabin", state="OK", country="US", latitude=36.54, longitude=-95.22)

    def test_reads_the_exit_number(self):
        for address, expected in [("I-44, EXIT 283 & US-69", ("283", "")),
                                  ("I-290 EXIT 18A", ("18", "A")),
                                  ("I-80 EXIT 395 AT MILE 395", ("395", "")),
                                  ("I-80 EX 360", ("360", "")), ("I-10 EXIT, 139", ("139", "")),
                                  ("I-35 EXT 138C", ("138", "C")),
                                  ("US-30 EXIT-202", ("202", "")),
                                  ("I-76, EXIT 24A/326", ("326", "")),
                                  ("I-476,  EXIT 35/95", ("95", "")),
                                  ("I-15/84, EXIT 343 & SR-126", ("343", "")),
                                  ("I-65, RAYMOND EXIT", None), ("TEXAS 12", None),
                                  ("US-87", None)]:
            with self.subTest(address=address):
                self.assertEqual(exit_number(address), expected)

    def nearest(self, address, **miles_north):
        """miles_north: exits by letter, _ for none, and how far north of the city they are."""
        exits = {"4": [(letter.strip("_"), 36.54 + miles / 69, -95.22)
                       for letter, miles in miles_north.items()]}
        found = nearest_exit(address, self.city, exits)
        return found and round((found[0] - 36.54) * 69)

    def test_takes_the_closest_exit_with_that_number(self):
        self.assertEqual(self.nearest("I-80, EXIT 4", _=18), 18)
        self.assertIsNone(self.nearest("I-80, EXIT 4", _=21))
        self.assertIsNone(self.nearest("I-80, EXIT 5", _=1))
        self.assertEqual(self.nearest("I-80, EXIT 4", _=18, A=2, B=3), 2)

    def test_the_letter_decides_only_when_it_is_close(self):
        self.assertEqual(self.nearest("I-80, EXIT 4B", A=2, B=3), 3)
        self.assertEqual(self.nearest("I-80, EXIT 4B", _=1, B=18), 1)
        self.assertEqual(self.nearest("I-80, EXIT 4B", _=5), 5)


class LoadDataTests(TestCase):
    """Loads three tiny files instead of the real ones."""

    def load(self, prices, address="US-12", exits="", **options):
        with TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            data.mkdir()
            (data / "cities.csv").write_text(
                "NAME,STATE,COUNTRY,LATITUDE,LONGITUDE,POPULATION\nTomah,WI,US,43.98,-90.5,9000\n")
            (data / "us-exits.csv").write_text("EXIT,LATITUDE,LONGITUDE\n" + exits)
            (data / "fuel-prices.csv").write_text(
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                + "".join(f"9,KWIK TRIP,{address},Tomah,WI,420,{price}\n" for price in prices)
                + "10,CANADA STOP,HWY 1,Calgary,AB,50,4.5\n")
            with self.settings(BASE_DIR=Path(folder)):
                call_command("load_data", stdout=StringIO(), **options)
        return FuelStation.objects.get()  # one station, so repeats and Canada are gone

    def test_a_repeated_station_gets_a_price_that_is_in_the_file(self):
        self.assertEqual(self.load([3.1, 3.4]).price, 3.1)
        self.assertEqual(self.load([3.1, 3.9, 3.4]).price, 3.4)

    def test_a_station_goes_to_its_exit_or_else_to_its_city(self):
        for address, expected in [("I-94 EXIT 143", (43.99, -90.45, True)),
                                  ("I-94 EXIT 5", (43.98, -90.5, False))]:
            with self.subTest(address=address):
                station = self.load([3.1], address=address, exits="143,43.99,-90.45\n")
                self.assertEqual(
                    (station.latitude, station.longitude, station.at_exit), expected)

    def test_if_empty_does_not_load_twice(self):
        self.load([3.1])
        self.assertEqual(self.load([3.8], if_empty=True).price, 3.1)
