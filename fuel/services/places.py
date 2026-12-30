"""Turn what the user typed into coordinates: a city, coordinates or a full address."""

import hashlib
import math
import re
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from fuel.models import City

from .map_api import search_address
from .us_states import CODE_BY_NAME, US_STATES

SHORT_FORMS = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "n": "north",
               "s": "south", "e": "east", "w": "west"}

USA_NAMES = ("us", "usa", "united states")
BIG_CITY = 100_000
SMALL_TOWN = 8_000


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
        # Only a name: use it when it is a big city, otherwise let the address search decide.
        city = cities.filter(key=city_key(parts[0]), population__gte=BIG_CITY).order_by(
            "-population").first()
    elif len(parts) == 2:
        state = CODE_BY_NAME.get(parts[1].lower(), parts[1].upper())
        if state not in US_STATES:
            if len(state) == 2:
                raise PlaceNotFound(f"{state} is not a US state.")
            return None
        city = cities.filter(state=state, key=city_key(parts[0])).first()
        if city and city.population < SMALL_TOWN:
            return _small_town(city)
    else:
        return None
    return city and Place(str(city), city.latitude, city.longitude)


def _small_town(city):
    """Some states have two small towns with the same name, and our table can have the wrong one.
    So this is one call too. Our table is used when the address service does not know the town."""
    key = f"town:{city.state}:{city.key}"
    place = cache.get(key)
    if place is None:
        found = search_address(str(city), only_usa=True, only_towns=True)
        latitude, longitude = found[1:3] if found else (city.latitude, city.longitude)
        place = Place(str(city), latitude, longitude)
        cache.set(key, place, settings.ADDRESS_CACHE_SECONDS)
    return place


def _is_canadian_city(text):
    """CA is California, but also Canada: "Toronto, CA" and "Toronto, Ontario, CA"."""
    parts = [part.strip() for part in text.split(",")]
    named = City.objects.filter(key=city_key(parts[0]))
    return (len(parts) > 1 and parts[-1].upper() == "CA"
            and named.filter(country="CA", population__gte=BIG_CITY).exists()
            and not named.filter(country="US", state="CA").exists())


def _names_the_usa(text):
    """True for "..., Austin, TX 78701", "..., Texas", "..., USA" and a ZIP code."""
    if re.fullmatch(r"\s*\d{5}(-\d{4})?\s*", text):
        return True
    last = re.sub(r"\s+\d{5}(-\d{4})?$", "", text.split(",")[-1].strip()).lower()
    return last in USA_NAMES or last in CODE_BY_NAME or last.upper() in US_STATES


def _from_address(text):
    """Full addresses and landmarks. This is one call, and the answer is remembered.

    A search only inside the USA always finds something there: "Toronto, Ontario" became a
    street in Ontario, California. So unless the text names the USA or a state, search the
    whole world and refuse a place in another country.
    """
    key = "address:" + hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()
    place = cache.get(key)
    if place is None:
        only_usa = _names_the_usa(text) and not _is_canadian_city(text)
        found = search_address(text, only_usa)
        if found is None:
            raise PlaceNotFound(f'Could not find "{text}" in the USA.')
        *place, country = found
        if not only_usa and country != "United States":
            message = f'"{text}" is in {country or "another country"}, not in the USA.'
            city = City.objects.filter(country="US", key=city_key(text)).order_by(
                "-population").first()
            if city:  # "Santa Fe" alone finds the one in Argentina
                message += f' For the city in the USA, write "{city}".'
            raise PlaceNotFound(message)
        place = Place(*place)
        cache.set(key, place, settings.ADDRESS_CACHE_SECONDS)
    return place


def _from_coordinates(latitude, longitude):
    """The point is in the USA if the closest city is in the USA."""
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
