"""python manage.py load_data   (run once, and again when the price file changes)"""

import csv
import difflib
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


def exit_numbers(address):
    """"I-44, EXIT 283 & US-69" gives ["283"]. "I-290 EX 18A" gives ["18A", "18"]."""
    match = re.search(r"(?:EXITS?|\bEXT?)[\s,.#-]*(\d+)\s*-?\s*([A-Z]?)\b", address.upper())
    if not match:
        return []
    number, letter = match.groups()
    return [number + letter, number] if letter else [number]


def nearest_exit(address, city, exits):
    """The exit with this number closest to the city, or None if it is not near it."""
    for number in exit_numbers(address):
        best, best_miles = None, MAX_MILES_FROM_CITY
        for latitude, longitude in exits.get(number, []):
            miles = 69 * math.hypot(
                latitude - city.latitude,
                (longitude - city.longitude) * math.cos(math.radians(city.latitude)))
            if miles < best_miles:
                best, best_miles = (latitude, longitude), miles
        if best:
            return best
    return None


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
        exits = defaultdict(list)
        with open(settings.BASE_DIR / "data/us-exits.csv", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                exits[row["EXIT"]].append((float(row["LATITUDE"]), float(row["LONGITUDE"])))
        return exits

    def load_stations(self, cities, exits):
        # The same station can appear many times with different prices.
        rows_by_id = defaultdict(list)
        with open(settings.BASE_DIR / "data/fuel-prices.csv", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                rows_by_id[int(row["OPIS Truckstop ID"])].append(row)

        names_by_state = defaultdict(list)
        for state, key in cities:
            names_by_state[state].append(key)

        stations, outside_us, unknown = [], 0, []
        for opis_id, rows in rows_by_id.items():
            row = rows[0]
            state, city = row["State"].strip(), row["City"].strip()
            if state not in names_by_state:
                outside_us += 1  # Canada
                continue
            place = cities.get((state, city_key(city)))
            if place is None:  # small spelling differences, only inside the same state
                close = difflib.get_close_matches(
                    city_key(city), names_by_state[state], n=1, cutoff=0.88)
                place = cities[(state, close[0])] if close else None
            if place is None:
                unknown.append(f"{city}, {state}")
                continue
            exit_position = nearest_exit(row["Address"], place, exits)
            latitude, longitude = exit_position or (place.latitude, place.longitude)
            stations.append(FuelStation(
                opis_id=opis_id, name=" ".join(row["Truckstop Name"].split()),
                address=" ".join(row["Address"].split()), city=city, state=state,
                # The file does not say which price is newest, so take the middle one.
                # median_low always gives a price that is really in the file.
                price=median_low(float(r["Retail Price"]) for r in rows),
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
