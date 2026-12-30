"""The only file that talks to the free map APIs.

get_route       one call for each new trip
search_address  one call for each full address, none for a city or coordinates
So a trip needs one call, or up to three with full addresses. A call is tried once more only
if the service is too busy.
"""

import math
import time
from dataclasses import dataclass

import requests
from django.conf import settings

METERS_PER_MILE = 1609.344
MAX_POINTS = 1000  # a coast to coast route has tens of thousands, far more than we need


class RoutingError(Exception):
    """The map API is down or gave an unusable answer."""


class NoRouteFound(Exception):
    """The map API works, but there is no road between the two places."""


@dataclass(frozen=True)
class Route:
    miles: float
    hours: float
    points: list  # [[longitude, latitude], ...]


def get_route(start, finish):
    url = (f"{settings.OSRM_URL}/route/v1/driving/"
           f"{start.longitude},{start.latitude};{finish.longitude},{finish.latitude}")
    data = _get_json(url, {"overview": "full", "geometries": "geojson"})

    if data.get("code") in ("NoRoute", "NoSegment"):
        raise NoRouteFound("There is no driving route between these places.")
    if data.get("code") != "Ok":
        raise RoutingError("The map service could not make a route.")

    route = data["routes"][0]
    return Route(
        miles=route["distance"] / METERS_PER_MILE,
        hours=route["duration"] / 3600,
        points=_thin_out(route["geometry"]["coordinates"]),
    )


def _thin_out(points):
    """Keep every n-th point, and always the last one."""
    step = math.ceil(len(points) / MAX_POINTS)
    thinned = points[::step]
    if thinned[-1] != points[-1]:
        thinned.append(points[-1])
    return thinned


def search_address(text, only_usa):
    """Returns (name, latitude, longitude, country), or None if there is no such place."""
    params = {"q": text, "format": "jsonv2", "limit": 1, "addressdetails": 1,
              "accept-language": "en"}
    if only_usa:
        params["countrycodes"] = "us"
    found = _get_json(f"{settings.NOMINATIM_URL}/search", params)
    if not isinstance(found, list):
        raise RoutingError("The address service gave an unusable answer.")
    if not found:
        return None
    country = found[0].get("address", {}).get("country", "")
    return found[0]["display_name"], float(found[0]["lat"]), float(found[0]["lon"]), country


def _get_json(url, params):
    try:
        for attempt in (1, 2):
            response = requests.get(url, params=params, timeout=10,
                                    headers={"User-Agent": settings.MAP_API_USER_AGENT})
            # The free address service allows about one call per second. If a service says it is
            # too busy (429 and above), wait and try once more.
            if response.status_code >= 429 and attempt == 1:
                time.sleep(1.2)
                continue
            return response.json()
    except (requests.RequestException, ValueError) as error:
        raise RoutingError("The map service did not respond.") from error
