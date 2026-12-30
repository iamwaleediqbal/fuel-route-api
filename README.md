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

If PowerShell does not allow scripts, use `.venv\Scripts\activate.bat` in Command Prompt.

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
| City of 8,000 people or more | `Chicago, IL`, `Chicago IL` or `Chicago, Illinois` | none |
| Big city (100,000 or more), only the name | `Chicago`, the largest one with that name | none |
| Coordinates | `41.88,-87.63` | none |
| Smaller town, full address or landmark | `Holly Springs, MS`, `350 5th Ave, New York, NY` | one, then remembered for a day |

The answer for this trip, with the route shortened:

```json
{
  "map_url": "http://127.0.0.1:8000/map/?start=Chicago%2C+IL&finish=Dallas%2C+TX",
  "start": {"name": "Chicago, IL", "latitude": 41.85003, "longitude": -87.65005},
  "finish": {"name": "Dallas, TX", "latitude": 32.78306, "longitude": -96.80667},
  "distance_miles": 966.9,
  "drive_hours": 17.1,
  "total_gallons_used": 96.7,
  "total_fuel_cost": 306.04,
  "starting_fuel": {"gallons_in_tank": 50, "gallons_used": 47.5, "price_per_gallon": 3.415, "cost": 162.21},
  "paid_at_stops": 143.83,
  "reserve_miles": 25,
  "fuel_stops": [
    {
      "stop": 1,
      "name": "DEERFIELD TRAVEL CENTER",
      "address": "I-55, EXIT 8",
      "city": "Steele",
      "state": "MO",
      "latitude": 36.08808,
      "longitude": -89.79772,
      "position": "highway exit",
      "mile": 449.9,
      "miles_off_route": 0.0,
      "price_per_gallon": 2.976,
      "gallons": 32.9,
      "cost": 97.91
    },
    "... and one more stop"
  ],
  "route": {"type": "LineString", "coordinates": [[-87.65, 41.85], "..."]}
}
```

`total_fuel_cost` pays for every mile of the trip. `paid_at_stops` is the part paid on the way, and
the rest is the fuel that was already in the tank. `route` is GeoJSON. Open `map_url` in a browser to see the route and the stops on a map.

Errors are `{"error": "a sentence that says what is wrong"}`:

| Status | When |
| --- | --- |
| 400 | a missing or wrong value, or a place that is unknown or outside the USA |
| 405 | anything but GET |
| 422 | no road between the places, a place far from any road, or no station in reach |
| 502 | the map service is down or gave a strange answer |
| 503 | the prices are not loaded yet |

## How it works

1. `load_data` reads the price file once, removes stations outside the USA, merges repeated
   stations and saves each one with coordinates. Nothing is looked up during a request.
   The file has no coordinates, but about half of the addresses name a highway exit
   ("I-44, EXIT 283"), so those stations are placed at the closest exit with that number.
2. A city is found in our own table. Coordinates are in the USA when the closest city in that
   table is, so a point very close to the border can be judged wrong. Smaller towns and full
   addresses need the Nominatim API, because some states have two small towns with the same
   name. A place that it finds in another country is refused.
3. One OSRM call gives the route.
4. NumPy finds the stations close to the route and their mile on the trip: within 3 miles
   for a station at a known exit, within 10 miles when only the city is known.
5. The optimizer finds the cheapest plan: at each station it keeps the lowest cost for every
   possible fuel level.
   It minimises the money paid at the stops, plus 5 dollars for each stop, plus the fuel for the
   drive from the route to the station and back. `total_fuel_cost` also adds an estimate for the
   fuel that was in the tank at the start, so it is a report and not the number we minimise.
6. The route and the result are cached for one hour. Opening the map, or asking again with
   another `start_gallons`, does not call OSRM again.

A new trip takes about 1 to 2 seconds, and almost all of it is waiting for OSRM. Our own part takes
less than 0.2 seconds, even from coast to coast. A repeated trip takes a few milliseconds.

## Assumptions

- The task does not say how much fuel is in the tank at the start. The default is a full tank,
  and `start_gallons` changes it.
- The total pays for every mile: distance / 10 gallons. Fuel bought at a stop costs the price of
  that station. Fuel that was already in the tank costs the average price of all US stations in
  the file, 3.415 dollars, because we do not know where it was bought. `starting_fuel` shows
  this part.
- The tank holds 500 miles, but the plan keeps 25 of them as a reserve for the drive to a
  station. It uses all 500 only when the trip is not possible with the reserve, or when that
  avoids a stop for less than 5 gallons. `reserve_miles` in the answer is the reserve that the
  plan kept. With less than 2.5 gallons at the start, there is less to keep.
- 3,540 of 6,623 stations are placed at the closest exit with the number in their address, within
  20 miles of the city. The list of exits has no highway names, and about 400 stations have more
  than one possible exit, so some of them are placed on another highway. The
  other addresses are mostly road names like "US-87", so those stations are placed at the centre
  of their city. A few small towns share their name with another town in the state, so their
  stations can be in the wrong one. The field `position` says exit or city centre.
- With little fuel at the start, the driver can fill up before leaving at the closest station
  within 15 miles. It counts as mile 0.
- When the file lists one station with several prices, the middle one is used, or the lower one
  of two, because the file does not say which is newest.
- The 5 dollars for each stop, and the drive to the station, are only used to choose stops. They
  are not in the total. Change `STOP_PENALTY_USD` to 0 for a lower price with more stops.
- The price file has only 8 stations in California, all in the far south. Some west coast trips,
  like Los Angeles or San Francisco to Seattle, have a gap longer than one tank, so the answer
  is a 422 error that says where the gap is.
- OSRM gives the fastest road for a car. Truck limits, like low bridges, are not checked.
- A route may pass through Canada, but fuel is only bought in the USA.

For production I would run our own OSRM and Nominatim servers, because the public ones are
meant for light use, use Redis so that all server processes share the cache, and limit the
requests per user. Set `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`.

## Data

- Cities: GeoNames (CC BY 4.0) and https://github.com/kelvins/US-Cities-Database (MIT)
- Highway exits, routes, addresses and map: OpenStreetMap contributors (ODbL)
