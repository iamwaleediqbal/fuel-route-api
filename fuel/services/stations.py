"""Find the stations near the start and along the route, and at which mile each one is."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from fuel.models import FuelStation

MILES_PER_DEGREE = 69.0


@dataclass(frozen=True)
class RouteStation:
    station: FuelStation
    mile: float        # distance from the start, along the route
    miles_off: float   # straight line distance from the route


@lru_cache(maxsize=1)
def _all_stations():
    """Prices change only when the file is loaded again, so read them once per process."""
    stations = list(FuelStation.objects.all())
    coordinates = np.array([(s.longitude, s.latitude) for s in stations]).reshape(-1, 2)
    return stations, coordinates


def station_near(place, good_radius, max_radius):
    """The cheapest station within good_radius. If there is none, the closest one."""
    stations, coordinates = _all_stations()
    if not stations:
        return None
    scale = [MILES_PER_DEGREE * np.cos(np.radians(place.latitude)), MILES_PER_DEGREE]
    offset = (coordinates - [place.longitude, place.latitude]) * scale
    distance = np.hypot(offset[:, 0], offset[:, 1])

    near = np.flatnonzero(distance <= good_radius)
    if len(near):
        best = min(near, key=lambda i: (stations[i].price, distance[i]))
    else:
        best = distance.argmin()
        if distance[best] > max_radius:
            return None
    return RouteStation(stations[best], 0.0, float(distance[best]))


def stations_along(route, max_miles_at_exit, max_miles_in_city):
    stations, coordinates = _all_stations()
    points = np.array(route.points, dtype=float)
    if not stations or len(points) < 2:
        return []

    # Ignore stations far outside the box around the route. This is cheap and removes most.
    margin = max(max_miles_at_exit, max_miles_in_city) / 40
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
    miles_before = np.concatenate([[0], np.cumsum(length)])
    # The simplified line is slightly shorter than the real road, so stretch it to match.
    stretch = route.miles / miles_before[-1] if miles_before[-1] else 0

    found = []
    for index in inside:
        to_station = (coordinates[index] - a) * scale
        # How far along each piece the closest point is: 0 is its start, 1 is its end.
        along = (to_station * line).sum(axis=1) / np.maximum(length ** 2, 1e-12)
        along = np.clip(along, 0, 1)
        gap = to_station - line * along[:, None]
        distance = np.hypot(gap[:, 0], gap[:, 1])
        nearest = int(distance.argmin())
        limit = max_miles_at_exit if stations[index].at_exit else max_miles_in_city
        if distance[nearest] <= limit:
            mile = (miles_before[nearest] + along[nearest] * length[nearest]) * stretch
            found.append(RouteStation(stations[index], float(mile), float(distance[nearest])))

    return sorted(found, key=lambda item: item.mile)
