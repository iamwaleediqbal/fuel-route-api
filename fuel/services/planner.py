"""Puts the pieces together: places, route, stations, cheapest stops."""

import math

from django.conf import settings
from django.core.cache import cache

from .map_api import get_route
from .optimizer import OutOfRange, plan_stops
from .places import find_place
from .stations import average_price, check_prices_loaded, station_near, stations_along


def plan_trip(start, finish, start_gallons):
    check_prices_loaded()
    start, finish = find_place(start), find_place(finish)

    # The road does not depend on the fuel, so it is kept on its own. Then the same trip with
    # another start_gallons needs no new map API call.
    route_key = f"{start.latitude},{start.longitude};{finish.latitude},{finish.longitude}"
    trip_key = f"{route_key};{start_gallons}"
    trip = cache.get(trip_key)
    if trip is None:
        route = cache.get_or_set(route_key, lambda: get_route(start, finish),
                                 settings.TRIP_CACHE_SECONDS)
        trip = _build_trip(start, start_gallons, route)
        cache.set(trip_key, trip, settings.TRIP_CACHE_SECONDS)
    return {"start": vars(start), "finish": vars(finish), **trip}


def _choose_stops(nearby, route, start_gallons):
    """Returns (purchases, reserve in miles)."""
    mpg = settings.MILES_PER_GALLON
    # The drive to the station and back burns fuel too, so a station far off the route must be
    # cheaper to be worth it. At mile 0 the driver fills up before leaving.
    stations = [(item.mile, item.station.price,
                 settings.STOP_PENALTY_USD + 2 * item.miles_off / mpg * item.station.price,
                 math.ceil(item.miles_off) if item.mile else 0)
                for item in nearby]
    in_tank = int(start_gallons * mpg)
    # Keep a reserve. Use the full range only when the trip is not possible with the reserve, or
    # when that avoids a stop for a gallon or two.
    best = None
    for reserve in (min(settings.SAFETY_MILES, in_tank), 0):
        try:
            purchases = plan_stops(stations, route.miles, start_miles=in_tank - reserve,
                                   max_range=settings.MAX_RANGE_MILES - reserve, mpg=mpg)
        except OutOfRange as error:
            problem = error
            continue
        if best is None or len(purchases) < len(best[0]):
            best = purchases, reserve
        if all(purchase.gallons >= settings.SMALL_STOP_GALLONS for purchase in purchases):
            break
    if best is None:
        raise problem
    return best


def _build_trip(start, start_gallons, route):
    mpg = settings.MILES_PER_GALLON
    nearby = stations_along(route, settings.MAX_MILES_OFF_ROUTE,
                            settings.MAX_MILES_OFF_ROUTE_CITY)
    first = station_near(start, settings.START_AREA_MILES)
    if first:  # the driver can fill up here before leaving, so it counts as mile 0
        nearby = [first] + [s for s in nearby if s.station.pk != first.station.pk]
    purchases, reserve = _choose_stops(nearby, route, start_gallons)

    # The trip burns miles / mpg gallons. What we did not buy came from the starting fuel.
    gallons_used = round(route.miles) / mpg
    from_tank = max(gallons_used - sum(p.gallons for p in purchases), 0.0)
    tank_price = average_price()
    tank_cost = round(from_tank * tank_price, 2)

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
            "miles_off_route": round(item.miles_off, 1),
            "price_per_gallon": item.station.price,
            "gallons": round(purchase.gallons, 1),
            "cost": round(purchase.cost, 2),
        })

    return {
        "distance_miles": round(route.miles, 1),
        "drive_hours": round(route.hours, 1),
        "total_gallons_used": round(gallons_used, 1),
        "total_fuel_cost": round(tank_cost + sum(stop["cost"] for stop in stops), 2),
        "starting_fuel": {
            "gallons_in_tank": start_gallons,
            "gallons_used": round(from_tank, 1),
            "price_per_gallon": tank_price,  # the average of all US stations
            "cost": tank_cost,
        },
        "paid_at_stops": round(sum(stop["cost"] for stop in stops), 2),
        "reserve_miles": reserve,  # what is always left in the tank
        "fuel_stops": stops,
        "route": {"type": "LineString", "coordinates": route.points},
    }
