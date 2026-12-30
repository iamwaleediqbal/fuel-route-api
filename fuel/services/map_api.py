"""The only file that talks to the free map APIs.

get_route       one call for each new trip
search_address  one call for each full address or small town, none for a city or coordinates
So a trip needs one call, or up to three with two of those. A call is tried once more only
if the service is too busy.
"""

import logging
import math
import time
from dataclasses import dataclass

import numpy as np
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344
MAX_POINTS = 1000  # a coast to coast route has tens of thousands, far more than we need
BAD_DATA = (AttributeError, IndexError, KeyError, TypeError, ValueError)


class RoutingError(Exception):
    """The map API is down or gave an unusable answer."""


class NoRouteFound(Exception):
    """The map API works, but there is no road between the two places."""


@dataclass(frozen=True)
class Route:
    miles: float
    hours: float
    points: list  # [[longitude, latitude], ...]
    mile_at: list  # the mile of each point


def get_route(start, finish):
    url = (f"{settings.OSRM_URL}/route/v1/driving/"
           f"{start.longitude},{start.latitude};{finish.longitude},{finish.latitude}")
    data = _get_json(url, {"overview": "full", "geometries": "geojson"})
    try:
        if data["code"] in ("NoRoute", "NoSegment"):
            raise NoRouteFound("There is no driving route between these places.")
        # OSRM moves each place to the closest road, even when that is 100 miles away.
        for place, waypoint in zip((start, finish), data.get("waypoints", [])):
            miles = waypoint["distance"] / METERS_PER_MILE
            if miles > settings.MAX_MILES_TO_ROAD:
                raise NoRouteFound(f"{place.name} is {miles:.0f} miles from the closest road.")
        route = data["routes"][0]
        miles, points = route["distance"] / METERS_PER_MILE, route["geometry"]["coordinates"]
        mile_at = _mile_at(points, miles)
        keep = _thin_out(len(points))
        return Route(miles, route["duration"] / 3600,
                     [points[i] for i in keep], [mile_at[i] for i in keep])
    except BAD_DATA as error:
        raise RoutingError("The map service could not make a route.") from error


def _mile_at(points, miles):
    """Measured on all points, so before thinning. Stretched to end at the distance from OSRM."""
    steps = np.diff(np.radians(points), axis=0)
    # A degree of longitude gets shorter as we go north, hence the cosine.
    steps[:, 0] *= np.cos(np.radians(points)[1:, 1])
    so_far = np.concatenate([[0], np.cumsum(np.hypot(steps[:, 0], steps[:, 1]))])
    return (so_far * miles / so_far[-1] if so_far[-1] else so_far).tolist()


def _thin_out(count):
    """The positions of every n-th point, and always the last one."""
    keep = list(range(0, count, math.ceil(count / MAX_POINTS)))
    return keep if keep[-1] == count - 1 else keep + [count - 1]


def search_address(text, only_usa, only_towns=False):
    """Returns (name, latitude, longitude, country), or None if there is no such place."""
    params = {"q": text, "format": "jsonv2", "limit": 1, "addressdetails": 1,
              "accept-language": "en"}
    if only_usa:
        params["countrycodes"] = "us"
    if only_towns:  # without this, "Marion, IL" finds Marion County
        params["featureType"] = "city"
    found = _get_json(f"{settings.NOMINATIM_URL}/search", params)
    if found == []:
        return None
    try:
        place = found[0]
        country = place.get("address", {}).get("country", "")
        return place["display_name"], float(place["lat"]), float(place["lon"]), country
    except BAD_DATA as error:
        raise RoutingError("The address service gave an unusable answer.") from error


def _get_json(url, params):
    try:
        for attempt in (1, 2):
            response = requests.get(url, params=params, timeout=10,
                                    headers={"User-Agent": settings.MAP_API_USER_AGENT})
            # The free address service allows about one call per second. If a service says it is
            # too busy (429 and above), wait and try once more.
            if response.status_code >= 429 and attempt == 1:
                logger.warning("Map service is busy (%s), trying again", response.status_code)
                time.sleep(1.2)
                continue
            return response.json()
    except (requests.RequestException, ValueError) as error:
        logger.warning("Map service failed: %s", error)
        raise RoutingError("The map service did not respond.") from error
