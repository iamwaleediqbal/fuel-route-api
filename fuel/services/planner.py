"""Puts the pieces together: places, route, stations, cheapest stops."""

import hashlib
import json

from django.conf import settings
from django.core.cache import cache

from .map_api import get_route
from .optimizer import plan_stops
from .places import find_place
from .stations import station_near, stations_along


def plan_trip(start, finish, start_full=False):
    start, finish = find_place(start), find_place(finish)

    question = json.dumps([start.latitude, start.longitude, finish.latitude,
                           finish.longitude, start_full])
    key = "trip:" + hashlib.sha256(question.encode()).hexdigest()
    trip = cache.get(key)
    if trip is None:
        trip = _build_trip(start, finish, start_full)
        cache.set(key, trip, settings.TRIP_CACHE_SECONDS)
    return trip


def _build_trip(start, finish, start_full):
    route = get_route(start, finish)
    nearby = stations_along(route, settings.MAX_MILES_OFF_ROUTE,
                            settings.MAX_MILES_OFF_ROUTE_CITY)
    note = None
    if not start_full:
        # The tank is empty, so the first fuel is bought near the start, before leaving.
        first = station_near(start, settings.START_AREA_MILES, settings.START_MAX_MILES)
        if first is None:
            start_full = True
            note = ("The price file has no fuel station near the start, so this plan assumes "
                    "a full tank at the start. That first tank is not in the total.")
        else:
            nearby = [first] + [s for s in nearby if s.station.pk != first.station.pk]

    usable_range = settings.MAX_RANGE_MILES - settings.SAFETY_MILES
    purchases = plan_stops(
        [(item.mile, item.station.price) for item in nearby],
        route.miles,
        start_miles=usable_range if start_full else 0,
        max_range=usable_range,
        mpg=settings.MILES_PER_GALLON,
        stop_penalty=settings.STOP_PENALTY_USD,
    )

    stops = []
    for number, purchase in enumerate(purchases, start=1):
        item = nearby[purchase.index]
        stops.append({
            "stop": number,
            "name": item.station.name,
            "address": item.station.address,
            "city": item.station.city,
            "state": item.station.state,
            "latitude": item.station.latitude,
            "longitude": item.station.longitude,
            "position": "highway exit" if item.station.at_exit else "city centre",
            "mile": round(item.mile, 1),
            "price_per_gallon": round(item.station.price, 3),
            "gallons": round(purchase.gallons, 1),
            "cost": round(purchase.cost, 2),
        })

    return {
        "start": {"name": start.name, "latitude": start.latitude, "longitude": start.longitude},
        "finish": {"name": finish.name, "latitude": finish.latitude, "longitude": finish.longitude},
        "distance_miles": round(route.miles, 1),
        "drive_hours": round(route.hours, 1),
        "started_with_full_tank": start_full,
        "note": note,
        "total_gallons_bought": round(sum(p.gallons for p in purchases), 1),
        "total_fuel_cost": round(sum(p.cost for p in purchases), 2),
        "fuel_stops": stops,
        "route": {"type": "LineString", "coordinates": route.points},
    }
