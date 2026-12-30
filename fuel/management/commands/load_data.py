"""python manage.py load_data   (run once, and again when the price file changes)"""

import csv
import math
import re
from collections import defaultdict
from statistics import median_low

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from fuel.models import City, FuelStation
from fuel.services.places import city_key


MAX_MILES_FROM_CITY = 20
MAX_MILES_SAME_LETTER = 10


def exit_number(address):
    """"I-44, EXIT 283 & US-69" gives ("283", ""), and "I-290 EX 18A" gives ("18", "A").

    Pennsylvania writes the old and the new number, "EXIT 24A/326". The new one, 326, is used.
    """
    match = re.search(r"(?:EXITS?|\bEXT?)[\s,.#-]*(?:\d+[A-Z]?/(?=\d))?(\d+)\s*-?\s*([A-Z]?)\b",
                      address.upper())
    return match.groups() if match else None


def nearest_exit(address, city, exits):
    """The exit with this number closest to the city, or None if it is not near it.

    An exit is often split into 4A and 4B, and the address may only say 4, or the other way
    round. So the letter only decides when an exit with the same letter is close.
    """
    number, letter = exit_number(address) or (None, "")
    found = []
    for exit_letter, latitude, longitude in exits.get(number, []):
        miles = 69 * math.hypot(
            latitude - city.latitude,
            (longitude - city.longitude) * math.cos(math.radians(city.latitude)))
        if miles < MAX_MILES_FROM_CITY:
            other_letter = letter != exit_letter or miles > MAX_MILES_SAME_LETTER
            found.append((bool(letter) and other_letter, miles, (latitude, longitude)))
    return min(found)[2] if found else None


class Command(BaseCommand):
    help = "Load cities, highway exits and fuel prices into the database."

    def add_arguments(self, parser):
        parser.add_argument("--if-empty", action="store_true",
                            help="Do nothing when the stations are already loaded.")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["if_empty"] and FuelStation.objects.exists():
            return
        cities = self.load_cities()
        self.load_stations(cities, self.read_exits())

    def load_cities(self):
        """Returns the US cities by (state, key), to place the stations."""
        cities = []
        with open(settings.BASE_DIR / "data/cities.csv", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                cities.append(City(
                    name=row["NAME"], key=city_key(row["NAME"]), state=row["STATE"],
                    country=row["COUNTRY"], latitude=float(row["LATITUDE"]),
                    longitude=float(row["LONGITUDE"]), population=int(row["POPULATION"])))
        City.objects.all().delete()
        City.objects.bulk_create(cities, batch_size=1000)
        us_cities = {(city.state, city.key): city for city in cities if city.country == "US"}
        self.stdout.write(f"Cities: {len(cities)} loaded, {len(us_cities)} in the USA")
        return us_cities

    def read_exits(self):
        """Returns (letter, latitude, longitude) of all exits, by exit number."""
        exits = defaultdict(list)
        with open(settings.BASE_DIR / "data/us-exits.csv", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                number, letter = re.fullmatch(r"(\d*)(.*)", row["EXIT"]).groups()
                exits[number].append((letter, float(row["LATITUDE"]), float(row["LONGITUDE"])))
        return exits

    def load_stations(self, cities, exits):
        # The same station can appear many times with different prices.
        rows_by_id = defaultdict(list)
        with open(settings.BASE_DIR / "data/fuel-prices.csv", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                rows_by_id[int(row["OPIS Truckstop ID"])].append(row)

        states = {state for state, key in cities}
        stations, outside_us, unknown = [], 0, []
        for opis_id, rows in rows_by_id.items():
            row = rows[0]
            state, city = row["State"].strip(), row["City"].strip()
            if state not in states:
                outside_us += 1  # Canada
                continue
            place = cities.get((state, city_key(city)))
            if place is None:
                unknown.append(f"{city}, {state}")
                continue
            exit_position = nearest_exit(row["Address"], place, exits)
            latitude, longitude = exit_position or (place.latitude, place.longitude)
            stations.append(FuelStation(
                opis_id=opis_id, name=" ".join(row["Truckstop Name"].split()),
                address=" ".join(row["Address"].split()), city=city, state=state,
                # The file does not say which price is newest, so take the middle one.
                # median_low always gives a price that is really in the file. Like at the pump,
                # it has three decimals, so gallons * price is exactly the cost we show.
                price=round(median_low(float(r["Retail Price"]) for r in rows), 3),
                latitude=latitude, longitude=longitude, at_exit=exit_position is not None))

        FuelStation.objects.all().delete()
        FuelStation.objects.bulk_create(stations, batch_size=1000)
        at_exit = sum(station.at_exit for station in stations)
        self.stdout.write(
            f"Stations: {len(stations)} loaded ({at_exit} placed at their highway exit, "
            f"the rest at their city centre), {outside_us} outside the USA skipped, "
            f"{len(unknown)} skipped because the city was not found")
        if unknown:
            self.stdout.write("Not found, for example: " + "; ".join(unknown[:10]))
