from django.test import SimpleTestCase

from fuel.management.commands.load_data import exit_numbers, nearest_exit
from fuel.models import City


class ExitTests(SimpleTestCase):
    city = City(name="Big Cabin", state="OK", country="US", latitude=36.54, longitude=-95.22)

    def test_reads_the_exit_number(self):
        for address, expected in [("I-44, EXIT 283 & US-69", ["283"]),
                                  ("I-290 EXIT 18A", ["18A", "18"]),
                                  ("I-80 EXIT 395 AT MILE 395", ["395"]),
                                  ("US-87", [])]:
            with self.subTest(address=address):
                self.assertEqual(exit_numbers(address), expected)

    def test_takes_the_exit_near_the_city(self):
        exits = {"283": [(40.0, -80.0), (36.57, -95.21)]}
        self.assertEqual(nearest_exit("I-44, EXIT 283", self.city, exits), (36.57, -95.21))

    def test_ignores_the_same_number_far_away(self):
        self.assertIsNone(nearest_exit("I-44, EXIT 283", self.city, {"283": [(40.0, -80.0)]}))
