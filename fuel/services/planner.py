"""Puts the pieces together: places, route, stations, cheapest stops."""

from django.conf import settings
from django.core.cache import cache

from .map_api import NoRouteFound, get_routes
from .optimizer import plan_stops
from .places import Place, find_place, miles_in_canada
from .stations import average_price, check_prices_loaded, stations_along

# Lake Erie lies between Ohio and Buffalo, and Canada is on its north side. All roads around the
# south of the lake, to Buffalo and to New York City, pass near Elyria.
ELYRIA = Place("Elyria, OH", 41.40, -82.105)
EAST_OF_LAKE = -79.4  # longitude
NORTH_SHORE = 42.15, -80  # latitude and longitude


def plan_trip(start, finish):
    check_prices_loaded()
    start, finish = find_place(start), find_place(finish)

    # The map call is the only slow part, so the road is what we keep.
    key = f"route:{start.latitude},{start.longitude};{finish.latitude},{finish.longitude}"
    route = cache.get_or_set(key, lambda: _find_road(start, finish), settings.ROUTE_CACHE_SECONDS)

    nearby = stations_along(route, settings.MAX_MILES_OFF_ROUTE)
    purchases = plan_stops(
        [(item.mile, item.station.price) for item in nearby],
        route.miles,
        start_miles=settings.MAX_RANGE_MILES,  # the tank is full at the start
        max_range=settings.MAX_RANGE_MILES,
        mpg=settings.MILES_PER_GALLON,
        stop_penalty=settings.STOP_PENALTY_USD,
    )
    return {"start": vars(start), "finish": vars(finish), **_describe(route, nearby, purchases)}


def _find_road(start, finish):
    """The fastest road that stays inside the USA, with one call.

    The fastest road can be a shortcut through Canada, north of Lake Erie. We see that before the
    call, and ask for the road south of the lake instead, through Elyria, Ohio.
    """
    if _is_north_of_lake_erie(start, finish):
        roads = get_routes(start, ELYRIA, finish)
    else:
        roads = get_routes(start, finish)
    for road in roads:
        if miles_in_canada(road) < settings.CANADA_SHORTCUT_MILES:
            return road
    raise NoRouteFound("The map service found no road between these places that stays inside "
                       "the USA.")


def _is_north_of_lake_erie(start, finish):
    """Does a straight line between the places pass the lake on its Canadian side?"""
    west, east = sorted((start, finish), key=lambda place: place.longitude)
    if west.longitude > ELYRIA.longitude or east.longitude < EAST_OF_LAKE:
        return False  # not on opposite sides of the lake
    latitude, longitude = NORTH_SHORE
    slope = (east.latitude - west.latitude) / (east.longitude - west.longitude)
    return west.latitude + slope * (longitude - west.longitude) > latitude


def _describe(route, nearby, purchases):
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
            "price_per_gallon": item.station.price,
            "gallons": round(purchase.gallons, 1),
            "cost": round(purchase.cost, 2),
        })

    # The trip burns miles / mpg gallons. What we did not buy was in the tank at the start.
    gallons_used = round(route.miles) / settings.MILES_PER_GALLON
    from_tank = gallons_used - sum(purchase.gallons for purchase in purchases)
    tank_price = average_price()
    tank_cost = round(from_tank * tank_price, 2)
    paid_at_stops = round(sum(stop["cost"] for stop in stops), 2)

    return {
        "distance_miles": round(route.miles, 1),
        "drive_hours": round(route.hours, 1),
        "total_gallons_used": round(gallons_used, 1),
        "total_fuel_cost": round(tank_cost + paid_at_stops, 2),
        "starting_fuel": {
            "gallons_used": round(from_tank, 1),
            "price_per_gallon": tank_price,  # the average of all US stations
            "cost": tank_cost,
        },
        "paid_at_stops": paid_at_stops,
        "fuel_stops": stops,
        "route": {"type": "LineString", "coordinates": route.points},
    }
