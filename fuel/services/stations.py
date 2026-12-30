"""Find the stations along the route, and at which mile each one is."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from fuel.models import FuelStation

from .us_states import US_STATES

MILES_PER_DEGREE = 69.0


class PricesNotLoaded(Exception):
    pass


@dataclass(frozen=True)
class RouteStation:
    station: FuelStation
    mile: float  # distance from the start, along the route


@lru_cache(maxsize=1)
def _all_stations():
    """Prices change only when the file is loaded again, so read them once per process."""
    stations = list(FuelStation.objects.all())
    if not stations:
        raise PricesNotLoaded("There are no fuel prices yet. Run: python manage.py load_data")
    coordinates = np.array([(s.longitude, s.latitude) for s in stations]).reshape(-1, 2)
    return stations, coordinates


def check_prices_loaded():
    """Called first, so that no map API call is made when there is nothing to plan with."""
    _all_stations()


def average_price():
    """Used for the fuel that is already in the tank, because we do not know what it cost.

    Only US stations, because every trip starts in the USA.
    """
    prices = [station.price for station in _all_stations()[0] if station.state in US_STATES]
    return round(sum(prices) / len(prices), 3)


def stations_along(route, max_miles):
    """The stations at most max_miles from the road, in the order we pass them."""
    stations, coordinates = _all_stations()
    points = np.array(route.points, dtype=float)
    if len(points) < 2:
        return []

    # Ignore stations far outside the box around the route. This is cheap and removes most.
    margin = max_miles / 20  # in degrees: up to the north of Alaska, one is more than 20 miles
    inside = np.flatnonzero(
        ((coordinates >= points.min(axis=0) - margin)
         & (coordinates <= points.max(axis=0) + margin)).all(axis=1)
    )

    # Each piece of the route is a line from a to b, measured in miles.
    # A degree of longitude gets shorter as we go north, hence the cosine.
    a, b = points[:-1], points[1:]
    scale = np.stack(
        [MILES_PER_DEGREE * np.cos(np.radians((a[:, 1] + b[:, 1]) / 2)),
         np.full(len(a), MILES_PER_DEGREE)], axis=1)
    line = (b - a) * scale
    length = np.hypot(line[:, 0], line[:, 1])

    found = []
    for index in inside:
        to_station = (coordinates[index] - a) * scale
        # How far along each piece the closest point is: 0 is its start, 1 is its end.
        along = (to_station * line).sum(axis=1) / np.maximum(length ** 2, 1e-12)
        along = np.clip(along, 0, 1)
        gap = to_station - line * along[:, None]
        distance = np.hypot(gap[:, 0], gap[:, 1])
        nearest = int(distance.argmin())
        if distance[nearest] <= max_miles:
            before, after = route.mile_at[nearest:nearest + 2]
            mile = before + along[nearest] * (after - before)
            found.append(RouteStation(stations[index], float(mile)))

    return sorted(found, key=lambda item: item.mile)
