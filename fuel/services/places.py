"""Turn what the user typed into coordinates: a city, coordinates or a full address."""

import hashlib
import math
import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from django.conf import settings
from django.core.cache import cache

from fuel.models import City

from .map_api import search_address
from .us_states import CODE_BY_NAME, US_STATES

SHORT_FORMS = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "n": "north",
               "s": "south", "e": "east", "w": "west"}

USA_NAMES = ("us", "usa", "united states")
# Some states have two small towns with the same name, and our table can have the wrong one of
# them. So a town with fewer people than this is looked up with the address service.
MIN_POPULATION = 20_000
CANADA_STARTS_AT = 41.6  # the latitude of its most southern point


class PlaceNotFound(Exception):
    pass


@dataclass(frozen=True)
class Place:
    name: str
    latitude: float
    longitude: float


def city_key(name):
    """"St. Louis" and "Saint Louis" must match, and so must "De Kalb" and "DeKalb"."""
    words = re.sub(r"[^a-z0-9 ]", "", name.lower().replace("-", " ")).split()
    return "".join(SHORT_FORMS.get(word, word) for word in words)


def find_place(text):
    """Three ways to write a location, the ones that need no API call first."""
    numbers = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", text)
    if numbers:
        return _from_coordinates(float(numbers[1]), float(numbers[2]))
    return _from_city_table(text) or _from_address(text)


def _from_city_table(text):
    """"Chicago, IL", "Chicago IL", "Chicago, Illinois", "Chicago, IL, USA" or "Chicago"."""
    parts = [part.strip() for part in text.split(",")]
    if parts[-1].lower() in USA_NAMES:
        parts.pop()
    cities = City.objects.filter(country="US")

    no_comma = re.fullmatch(r"(.+) ([A-Za-z]{2})", parts[0]) if len(parts) == 1 else None
    if no_comma and no_comma[2].upper() in US_STATES:
        parts = [no_comma[1], no_comma[2]]
    if len(parts) == 1:
        # Only a name: the largest city with that name, or else an address search.
        city = cities.filter(key=city_key(parts[0]), population__gte=MIN_POPULATION).order_by(
            "-population").first()
    elif len(parts) == 2:
        state = CODE_BY_NAME.get(parts[1].lower(), parts[1].upper())
        if state not in US_STATES:
            if len(state) == 2:
                raise PlaceNotFound(f"{state} is not a US state.")
            return None
        city = cities.filter(state=state, key=city_key(parts[0])).first()
        if city and city.population < MIN_POPULATION:
            return _small_town(city)
    else:
        return None
    return city and Place(str(city), city.latitude, city.longitude)


def _small_town(city):
    """Asks the address service which town it is. If it does not know, we use our table."""
    found = _search(str(city), countrycodes="us", featureType="city")
    latitude, longitude = found[1:3] if found else (city.latitude, city.longitude)
    return Place(str(city), latitude, longitude)


def _from_address(text):
    """Full addresses and landmarks.

    We search the whole world and refuse a place outside the USA. A search only inside the USA
    always finds something: "Toronto, Ontario" became a street in Ontario, California.
    """
    is_zip_code = re.fullmatch(r"\s*\d{5}(-\d{4})?\s*", text)  # other countries have these too
    found = _search(text, countrycodes="us") if is_zip_code else _search(text)
    if found is None:
        raise PlaceNotFound(f'Could not find "{text}".')
    name, latitude, longitude, country = found
    if country != "United States":
        raise PlaceNotFound(f'"{text}" is in {country or "another country"}, not in the USA.')
    return Place(name, latitude, longitude)


def _search(text, **limits):
    """One call to the address service, and the answer is remembered."""
    question = " ".join(text.lower().split()) + str(limits)
    key = "address:" + hashlib.sha256(question.encode()).hexdigest()
    return cache.get_or_set(key, lambda: search_address(text, **limits),
                            settings.ADDRESS_CACHE_SECONDS)


def _from_coordinates(latitude, longitude):
    """The point is in the USA if the closest city is in the USA."""
    # Only cities within about 70 miles, so that we do not read the whole table.
    nearby = City.objects.filter(
        latitude__range=(latitude - 1, latitude + 1),
        longitude__range=(longitude - 1.5, longitude + 1.5),
    ).values_list("latitude", "longitude", "country")
    shrink = math.cos(math.radians(latitude))  # degrees of longitude are shorter in the north
    closest = min(nearby, default=None, key=lambda city: math.hypot(
        city[0] - latitude, (city[1] - longitude) * shrink))
    if closest is None or closest[2] != "US":
        raise PlaceNotFound(f"{latitude},{longitude} is not in the USA.")
    return Place(f"{latitude},{longitude}", latitude, longitude)


@lru_cache(maxsize=1)
def _northern_cities():
    """Cities of the USA and Canada near the border, as (longitude, latitude), and their country."""
    cities = City.objects.filter(country__in=["US", "CA"], latitude__gte=CANADA_STARTS_AT - 1)
    rows = list(cities.values_list("longitude", "latitude", "country"))
    return (np.array([row[:2] for row in rows], dtype=float).reshape(-1, 2),
            np.array([row[2] == "CA" for row in rows], dtype=bool))


def miles_in_canada(route):
    """Looks at one point every 10 miles. It is in Canada if the closest city is in Canada."""
    points = np.array(route.points, dtype=float)
    miles = np.arange(0, route.miles, 10)
    longitude = np.interp(miles, route.mile_at, points[:, 0])
    latitude = np.interp(miles, route.mile_at, points[:, 1])
    positions, is_canadian = _northern_cities()
    count = 0
    for x, y in zip(longitude, latitude):
        if y > CANADA_STARTS_AT and len(positions):
            offset = (positions - [x, y]) * [math.cos(math.radians(y)), 1]
            count += is_canadian[np.hypot(offset[:, 0], offset[:, 1]).argmin()]
    return int(count) * 10
