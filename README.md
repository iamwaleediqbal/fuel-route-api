# Fuel route API

Give it a start and a finish in the USA. It returns the driving route, the cheapest places
to fuel up on the way, and the total money spent on fuel.

- Django 6.1 and Django REST Framework
- Free map services with no key: OSRM for routing, Nominatim for addresses and small towns,
  Leaflet and OpenStreetMap for the map page
- One map API call for a new trip between cities, one more for each full address or small town
  (so three at most), none for a repeated trip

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

    GET http://127.0.0.1:8000/api/route/?start=Chicago, IL&finish=San Antonio, TX

Or import `postman_collection.json` into Postman. It has three example requests.

`start` and `finish` are locations inside the USA, written like this:

| Location | Example | Extra API calls |
| --- | --- | --- |
| City of 20,000 people or more | `Chicago, IL`, `Chicago IL` or `Chicago, Illinois` | none |
| Only the name of such a city | `Chicago`, the largest US city with that name | none |
| Coordinates | `41.88,-87.63` | none |
| Smaller town, address or landmark | `Holly Springs, MS`, `350 5th Ave, New York, NY` | one, then remembered for a day |

The answer for this trip, with the route shortened:

```json
{
  "map_url": "http://127.0.0.1:8000/map/?start=Chicago%2C+IL&finish=San+Antonio%2C+TX",
  "start": {"name": "Chicago, IL", "latitude": 41.85003, "longitude": -87.65005},
  "finish": {"name": "San Antonio, TX", "latitude": 29.42412, "longitude": -98.49363},
  "distance_miles": 1239.3,
  "drive_hours": 21.8,
  "total_gallons_used": 123.9,
  "total_fuel_cost": 383.74,
  "starting_fuel": {"gallons_used": 50.0, "price_per_gallon": 3.415, "cost": 170.75},
  "paid_at_stops": 212.99,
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
      "mile": 449.7,
      "price_per_gallon": 2.976,
      "gallons": 30.3,
      "cost": 90.17
    },
    "... and one more stop"
  ],
  "route": {"type": "LineString", "coordinates": [[-87.65, 41.85], "..."]}
}
```

`total_fuel_cost` pays for every mile of the trip: `starting_fuel`, which was in the tank at the
start, plus `paid_at_stops`. `position` says if a station is shown at its highway exit or only at
its city centre. `route` is GeoJSON. Open `map_url` in a browser to see the route and the stops on
a map.

Errors are `{"error": "a sentence that says what is wrong"}`:

| Status | When |
| --- | --- |
| 400 | a missing or wrong value, or a place that is unknown or outside the USA |
| 405 | a request that changes data, like POST |
| 422 | no road between the places, a place far from any road, or no station in reach |
| 502 | the map service is down or gave a strange answer |
| 503 | the prices are not loaded yet |

## How it works

1. `load_data` reads the price file once, removes stations outside the USA, merges repeated
   stations and saves each one with coordinates. Three are skipped, because their city is not in
   our table. No station is looked up during a request. The file has no coordinates, but about
   half of the addresses name a highway exit ("I-44, EXIT 283"), so those stations are placed at
   the closest exit with that number.
2. A city is found in our own table. Small towns, under 20,000 people, are looked up with
   Nominatim, because some states have two with the same name and our table can have the wrong
   one. If Nominatim does not know the town, our table is used. Addresses are searched in the
   whole world, and a place outside the USA is refused. Only a ZIP code is searched just in the
   USA, because other countries have the same numbers. Coordinates are in the USA when the
   closest city in our table is, so a point very close to the border can be judged wrong.
3. One OSRM call gives the fastest road and its alternatives, and we take the fastest one that
   stays inside the USA. Between places like Detroit and Buffalo, all of them can be a shortcut
   through Canada. We see that from the coordinates before the call: when a straight line passes
   north of Lake Erie, we ask for the road south of the lake, through Elyria, Ohio.
4. NumPy finds the stations within 3 miles of the road, and their mile on the trip.
5. The optimizer finds the cheapest plan: at each station it keeps the lowest cost for every
   possible fuel level. An extra stop must save at least 5 dollars.
6. The route is cached for one hour, so the same trip again, or its map, does not call OSRM.

A new trip between cities takes about 1 to 2 seconds, and each address or small town adds about
one second. Almost all of it is waiting for the map services. Our own part takes about 0.1 seconds,
even from coast to coast, so a repeated trip is that fast.

## Assumptions

The rules behind every answer. The numbers in rules 1, 2, 7, 8, 10, 12, 18 and 22 are
settings in `config/settings.py`.

**The trip**

1. The start and the finish are both inside the USA. Any other place is refused, and so
   is a place more than 10 miles from any road.
2. The route stays inside the USA too. A short piece in Canada, under 100 miles, is allowed,
   because Canada is recognized by its closest city and some US roads run right beside the border.
   Mexico is not checked, so a road between two places right at that border can cross it.
3. Some trips have no such road, like from Hawaii to the mainland, or from Alaska to any other
   state. In the far north of Maine, the map service can offer only the road through Canada. The
   answer is then a 422 error.
4. The route is the fastest road for a car. Truck limits, like low bridges, are not checked. The
   cheapest stops are found on that one road, so a longer road with cheaper fuel is not compared.
5. Miles on a car ferry count as driven miles, for example from Nantucket to the mainland.
6. `drive_hours` is the time on the road and on a ferry, without breaks or time at the stops.

**The vehicle**

7. A full tank is enough for 500 miles, so a longer trip has one stop or more.
8. It drives 10 miles per gallon, on every road and at every speed. So a full tank is 50 gallons.
9. The tank is full at the start. It can be empty at the finish, because the plan buys only the
   fuel that this trip needs.
10. The plan uses all 500 miles, so the vehicle can arrive at a station almost empty. For a safety
    margin, make the range smaller. Fuel is counted in whole miles, so a plan can be off by less
    than one mile.

**The cost**

11. The best stops are the ones with the lowest total cost of fuel.
12. An extra stop must save at least 5 dollars, because a stop takes time. Without this, New York
    to Los Angeles has 15 stops instead of 6, to save 6.50 dollars. For the lowest possible price,
    set it to 0. The 5 dollars are never added to the cost.
13. The total pays for every mile: distance / 10 gallons. Fuel bought at a stop costs the price of
    that station.
14. We do not know what the first tank cost, so it is priced at 3.415 dollars, the average of all
    US stations in the file. It costs the same in every plan, so it does not change the best stops.

**The stations and their prices**

15. Every price comes from `data/fuel-prices.csv`. The file has no dates and does not name the
    kind of fuel, so the prices are used as they are, and every station is taken to be open.
16. Fuel is only bought in the USA, so the Canadian stations in the file are left out.
17. When the file lists one station with several prices, the middle one is used, or the lower one
    of two, because the file does not say which is newest.
18. A station within 3 miles of the road counts as on the way. The short drive to it is not added.
19. The file has no coordinates. 3,541 of 6,623 stations are placed at the closest exit with the
    number in their address, within 20 miles of the city. The list of exits has no highway names,
    and about 400 stations have more than one possible exit, so some of them can be on another
    highway. The other stations are placed at the centre of their city, and can be in the wrong
    town when a small town shares its name with another one in the state.
20. A stop is never invented. The file has only 8 stations in California, all in the far south, so
    some west coast trips, like Los Angeles or San Francisco to Seattle, have a gap longer than
    one tank. The answer is then a 422 error that says where the gap is.

**The map services**

21. They are free and need no key, so they are used as little as possible: one call for a new trip
    between cities, three at most, and none for a repeated trip. Only when a service says it is
    busy, that call is tried once more.
22. A road is remembered for one hour, so a road that closed in that hour can still be used.

## In production

- Set the environment variables `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`.
- The public OSRM and Nominatim servers are meant for light use. Run your own, and set `OSRM_URL`
  and `NOMINATIM_URL`.
- Use Redis for the cache, so that all server processes share it.
- Limit the requests per user.

## Data

- Cities: GeoNames (CC BY 4.0) and https://github.com/kelvins/US-Cities-Database (MIT)
- Highway exits, routes, addresses and map: OpenStreetMap contributors (ODbL)
