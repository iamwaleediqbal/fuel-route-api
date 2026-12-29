"""Puts the pieces together: places, route, stations, cheapest stops."""

import hashlib
import json

from django.conf import settings
from django.core.cache import cache

from .map_api import get_route
from .optimizer import plan_stops
from .places import find_place
from .stations import average_price, station_near, stations_along


def plan_trip(start, finish, start_gallons):
    start, finish = find_place(start), find_place(finish)

    question = json.dumps([start.latitude, start.longitude, finish.latitude,
                           finish.longitude, start_gallons])
    key = "trip:" + hashlib.sha256(question.encode()).hexdigest()
    trip = cache.get(key)
    if trip is None:
        trip = _build_trip(start, finish, start_gallons)
        cache.set(key, trip, settings.TRIP_CACHE_SECONDS)
    return trip


def _build_trip(start, finish, start_gallons):
    route = get_route(start, finish)
    mpg = settings.MILES_PER_GALLON
    nearby = stations_along(route, settings.MAX_MILES_OFF_ROUTE,
                            settings.MAX_MILES_OFF_ROUTE_CITY)
    first = station_near(start, settings.START_AREA_MILES)
    if first:  # the driver can fill up here before leaving, so it counts as mile 0
        nearby = [first] + [s for s in nearby if s.station.pk != first.station.pk]

    purchases = plan_stops(
        [(item.mile, item.station.price) for item in nearby],
        route.miles,
        start_miles=max(start_gallons * mpg - settings.SAFETY_MILES, 0),
        max_range=settings.MAX_RANGE_MILES - settings.SAFETY_MILES,
        mpg=mpg,
        stop_penalty=settings.STOP_PENALTY_USD,
    )

    # The trip burns miles / mpg gallons. What we did not buy came from the starting fuel.
    gallons_used = round(route.miles) / mpg
    from_tank = gallons_used - sum(p.gallons for p in purchases)
    tank_price = average_price()
    tank_cost = from_tank * tank_price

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
        "total_gallons_used": round(gallons_used, 1),
        "total_fuel_cost": round(tank_cost + sum(p.cost for p in purchases), 2),
        "starting_fuel": {
            "gallons_in_tank": start_gallons,
            "gallons_used": round(from_tank, 1),
            "price_per_gallon": round(tank_price, 3),  # the average of the price file
            "cost": round(tank_cost, 2),
        },
        "fuel_stops": stops,
        "route": {"type": "LineString", "coordinates": route.points},
    }
