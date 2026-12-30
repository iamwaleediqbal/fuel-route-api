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
        for address, expected in [("I-44, EXIT 283 & US-69", "283"),
                                  ("I-290 EXIT 18A", "18"),
                                  ("I-80 EXIT 395 AT MILE 395", "395"),
                                  ("I-80 EX 360", "360"), ("I-10 EXIT, 139", "139"),
                                  ("I-35 EXT 138C", "138"),
                                  ("US-30 EXIT-202", "202"),
                                  ("I-76, EXIT 24A/326", "326"),
                                  ("I-476,  EXIT 35/95", "95"),
                                  ("I-15/84, EXIT 343 & SR-126", "343"),
                                  ("I-65, RAYMOND EXIT", None), ("TEXAS 12", None),
                                  ("US-87", None)]:
            with self.subTest(address=address):
                self.assertEqual(exit_number(address), expected)

    def test_takes_the_closest_exit_with_that_number(self):
        exits = {"4": [(36.54 + miles / 69, -95.22) for miles in (18, 2, 21)],
                 "5": [(36.54 + 21 / 69, -95.22)]}
        self.assertEqual(nearest_exit("I-80, EXIT 4B", self.city, exits), exits["4"][1])
        self.assertIsNone(nearest_exit("I-80, EXIT 5", self.city, exits))  # over 20 miles away
        self.assertIsNone(nearest_exit("I-80, EXIT 6", self.city, exits))
        self.assertIsNone(nearest_exit("US-87", self.city, exits))


class LoadDataTests(TestCase):
    """Loads three tiny files instead of the real ones."""

    def load(self, prices, address="US-12", exits="", **options):
        with TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            data.mkdir()
            (data / "cities.csv").write_text(
                "NAME,STATE,COUNTRY,LATITUDE,LONGITUDE,POPULATION\nTomah,WI,US,43.98,-90.5,9000\n"
                "Windsor,08,CA,42.3,-83.02,278000\n")
            (data / "us-exits.csv").write_text("EXIT,LATITUDE,LONGITUDE\n" + exits)
            (data / "fuel-prices.csv").write_text(
                "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                + "".join(f"9,KWIK TRIP,{address},Tomah,WI,420,{price}\n" for price in prices)
                + "10,CANADA STOP,\"HWY 401, EXIT 13\",Windsor,ON,50,4.5\n"
                + "11,UNKNOWN TOWN,HWY 1,Nowhere,ON,50,4.5\n")
            with self.settings(BASE_DIR=Path(folder)):
                call_command("load_data", stdout=StringIO(), **options)
        return FuelStation.objects.get(state="WI")  # one, so the repeats are merged

    def test_a_repeated_station_gets_a_price_that_is_in_the_file(self):
        self.assertEqual(self.load([3.1, 3.4]).price, 3.1)
        self.assertEqual(self.load([3.1, 3.9, 3.4]).price, 3.4)

    def test_a_station_goes_to_its_exit_or_else_to_its_city(self):
        for address, expected in [("I-94 EXIT 143", (43.99, -90.45, True)),
                                  ("I-94 EXIT 5", (43.98, -90.5, False))]:
            with self.subTest(address=address):
                station = self.load([3.1], address=address, exits="143A,43.99,-90.45\n")
                self.assertEqual(
                    (station.latitude, station.longitude, station.at_exit), expected)

    def test_a_canadian_station_goes_to_its_city_and_not_to_a_us_exit(self):
        self.load([3.1], exits="13,42.31,-83.04\n")  # an exit in Detroit, 1 mile away
        self.assertEqual(FuelStation.objects.count(), 2)  # the unknown town is skipped
        station = FuelStation.objects.get(state="ON")
        self.assertEqual((station.latitude, station.longitude, station.at_exit),
                         (42.3, -83.02, False))

    def test_if_empty_does_not_load_twice(self):
        self.load([3.1])
        self.assertEqual(self.load([3.8], if_empty=True).price, 3.1)
