# Fuel route API

Give it a start and a finish in the USA. It returns the driving route, the cheapest places
to fuel up on the way, and the total money spent on fuel.

- Django 6.1 and Django REST Framework
- Free map services with no key: OSRM for routing, Nominatim for full addresses,
  Leaflet and OpenStreetMap for the map page
- One map API call for a new trip between cities, never more than three, none for a repeated one

## Run it

Needs Python 3.12 or newer.

Windows (PowerShell):

    python -m venv .venv
    .venv\Scripts\Activate.ps1

Mac or Linux:

    python3 -m venv .venv
    source .venv/bin/activate

Then:

    pip install -r requirements.txt
    python manage.py migrate
    python manage.py load_data
    python manage.py runserver

Tests: `python manage.py test`

## Use it

    GET http://127.0.0.1:8000/api/route/?start=Chicago, IL&finish=Dallas, TX

| Parameter | Meaning |
| --- | --- |
| `start`, `finish` | a location inside the USA, in any of the forms below |
| `start_full` | optional, `true` if the vehicle leaves with a full tank. Default `false` |

| Location | Example | Extra API calls |
| --- | --- | --- |
| City | `Chicago, IL`, `Chicago, Illinois` or just `Chicago` | none |
| Coordinates | `41.88,-87.63` | none |
| Full address or landmark | `350 5th Ave, New York, NY` | one, then remembered for a day |

The answer has `distance_miles`, `total_fuel_cost`, `total_gallons_bought`, `fuel_stops`,
`route` (GeoJSON) and `map_url`. Open `map_url` in a browser to see the route and stops.

Errors: 400 for a wrong place, 422 when no route or no reachable station exists,
502 when the map service is down.

## How it works

1. `load_data` reads the price file once, removes stations outside the USA, merges repeated
   stations and saves each one with coordinates. Nothing is looked up during a request.
   The file has no coordinates, but about half of the addresses name a highway exit
   ("I-44, EXIT 283"), so those stations are placed at the real exit.
2. A city is found in our own table, and coordinates are checked against it to be sure they
   are in the USA. Only a full address needs the Nominatim API.
3. One OSRM call gives the route.
4. NumPy finds the stations close to the route and their mile on the trip: within 3 miles
   for a station at a known exit, within 10 miles when only the city is known.
5. The optimizer finds the cheapest plan: at each station it keeps the lowest cost for every
   possible fuel level.
6. The result is cached for one hour, so opening the map does not call OSRM again.

## Assumptions

- The tank is empty at the start, so the total pays for every mile. The first fuel is bought
  near the start. Use `start_full=true` if the vehicle leaves with a full tank.
- The tank holds 500 miles, but the plan uses 475. The other 25 are kept for the drive between
  the route and a station, so no leg goes over 500 miles on real roads.
- 3,453 of 6,623 stations are placed at their highway exit. The exit number is matched to the
  closest exit with that number within 20 miles of the city. The other addresses are mostly
  crossroads like "US-87", so those stations are placed at the centre of their city.
  The field `position` in the answer says which one it is.
- When the file lists one station with several prices, the median is used, because the file
  does not say which is newest.
- A stop must save at least 5 dollars to be worth it. This is only used to choose stops and
  is not in the total. Change `STOP_PENALTY_USD` to 0 for the lowest price with more stops.
- The short drive from the route to a station is not counted.
- The price file has no stations near Los Angeles or San Francisco. If there is no station
  within 100 miles of the start, the plan assumes a full first tank and says so in `note`.

For production I would run our own OSRM and Nominatim servers, because the public ones are
meant for light use, and use Redis for the cache.

## Data

- Cities: GeoNames (CC BY 4.0) and https://github.com/kelvins/US-Cities-Database (MIT)
- Highway exits, routes, addresses and map: OpenStreetMap contributors (ODbL)
