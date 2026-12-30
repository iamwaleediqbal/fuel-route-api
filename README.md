# Fuel route API

Give it a start and a finish in the USA. It returns the driving route, the cheapest places
to fuel up on the way, and the total money spent on fuel.

- Django 6.1 and Django REST Framework
- Free map services with no key: OSRM for routing, Nominatim for full addresses,
  Leaflet and OpenStreetMap for the map page
- One map API call for a new trip between cities, up to three with full
  addresses, none for a repeated one

## Run it

Needs Python 3.12 or newer. One command does everything:

    python start.py

The first run takes about a minute, because it installs the packages and loads the data.
After that it only starts the server. On Mac or Linux use `python3 start.py`.

### Or step by step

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

When the price file changes, run `load_data` again and restart the server.

Tests: `python manage.py test` (inside the virtual environment)

## Use it

Open http://127.0.0.1:8000/ to type a start and a finish and see the route on a map.

The API itself, for example in Postman:

    GET http://127.0.0.1:8000/api/route/?start=Chicago, IL&finish=Dallas, TX

| Parameter | Meaning |
| --- | --- |
| `start`, `finish` | a location inside the USA, in any of the forms below |
| `start_gallons` | optional, fuel in the tank at the start: 50 is full (default), 0 is empty |

| Location | Example | Extra API calls |
| --- | --- | --- |
| City | `Chicago, IL`, `Chicago, Illinois` or just `Chicago` | none |
| Coordinates | `41.88,-87.63` | none |
| Full address or landmark | `350 5th Ave, New York, NY` | one, then remembered for a day |

The answer has `distance_miles`, `total_gallons_used`, `total_fuel_cost`, `starting_fuel`,
`fuel_stops`, `route` (GeoJSON) and `map_url`. Open `map_url` in a browser to see the route
and the stops.

Errors: 400 for a wrong place, 422 when no route or no reachable station exists,
502 when the map service is down, 503 when the prices are not loaded yet.

## How it works

1. `load_data` reads the price file once, removes stations outside the USA, merges repeated
   stations and saves each one with coordinates. Nothing is looked up during a request.
   The file has no coordinates, but about half of the addresses name a highway exit
   ("I-44, EXIT 283"), so those stations are placed at the real exit.
2. A city is found in our own table, and coordinates are checked against it to be sure they
   are in the USA. Only a full address needs the Nominatim API, and a place that it finds in
   another country is refused.
3. One OSRM call gives the route.
4. NumPy finds the stations close to the route and their mile on the trip: within 3 miles
   for a station at a known exit, within 10 miles when only the city is known.
5. The optimizer finds the cheapest plan: at each station it keeps the lowest cost for every
   possible fuel level.
6. The result is cached for one hour, so opening the map does not call OSRM again.

## Assumptions

- The task does not say how much fuel is in the tank at the start. The default is a full tank,
  and `start_gallons` changes it.
- The total pays for every mile: distance / 10 gallons. Fuel bought at a stop costs the price of
  that station. Fuel that was already in the tank costs the average price of the file, because
  we do not know where it was bought. `starting_fuel` shows this part.
- The tank holds 500 miles, but the plan drives at most 475 between two stops. The other 25
  leave room for the drive between the route and a station.
- 3,464 of 6,623 stations are placed at their highway exit. The exit number is matched to the
  closest exit with that number within 20 miles of the city. The other addresses are mostly
  crossroads like "US-87", so those stations are placed at the centre of their city.
  The field `position` in the answer says which one it is.
- With little fuel at the start, the driver can fill up before leaving at the closest station
  within 15 miles. It counts as mile 0.
- When the file lists one station with several prices, the middle one is used, because
  the file does not say which is newest.
- A stop must save at least 5 dollars to be worth it. This is only used to choose stops and
  is not in the total. Change `STOP_PENALTY_USD` to 0 for the lowest price with more stops.
- The short drive from the route to a station is not counted.
- The price file has only 8 stations in California, all in the far south. Some west coast trips,
  like Los Angeles to Seattle, have a gap longer than one tank, so the answer is a 422 error
  that says where the gap is.
- A route may pass through Canada, but fuel is only bought in the USA.

For production I would run our own OSRM and Nominatim servers, because the public ones are
meant for light use, and use Redis for the cache.

## Data

- Cities: GeoNames (CC BY 4.0) and https://github.com/kelvins/US-Cities-Database (MIT)
- Highway exits, routes, addresses and map: OpenStreetMap contributors (ODbL)
