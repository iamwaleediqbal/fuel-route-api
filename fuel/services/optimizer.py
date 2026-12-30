"""Choose where to stop and how much to buy, for the lowest cost.

The idea (dynamic programming):
  cost[f] = the cheapest way to be at the current station with f miles of fuel in the tank.
We go from station to station. Driving moves every value down by the miles driven.
Buying moves from a low fuel level to a higher one and adds the price.
At the end we take the cheapest value and walk back to see where we bought.

Fuel is counted in whole miles of driving (500 miles = a full tank).
"""

from dataclasses import dataclass

import numpy as np


class OutOfRange(Exception):
    """Two stations are further apart than one tank of fuel."""


@dataclass(frozen=True)
class Purchase:
    index: int       # position in the list of stations
    gallons: float
    cost: float


def plan_stops(stations, trip_miles, *, start_miles, max_range, mpg):
    """stations: list of (mile, price per gallon, stop cost, miles to the pump), sorted by mile.

    The stop cost is a small imaginary cost for stopping there. Without it the plan would stop
    ten times to save a few cents. It is never added to the money we report.
    The miles to the pump must still be in the tank on arrival, and are gone again on the way back.
    """
    trip = round(trip_miles)
    levels = np.arange(max_range + 1)
    cost = np.full(max_range + 1, np.inf)
    cost[start_miles] = 0
    position = 0
    history = []

    for mile, price, stop_cost, to_pump in stations:
        mile = min(round(mile), trip)
        cost = _drive(cost, mile - position)
        if np.isinf(cost).all():
            raise OutOfRange(f"The price file has no fuel station on this route after mile "
                             f"{position} until mile {mile}. That is too far for the fuel "
                             f"in the tank.")
        position = mile

        # Buying from level g up to level f costs (f - g) * per_mile.
        # That is f * per_mile + (cost[g] - g * per_mile), so for each f we only need
        # the smallest bracket among all g <= f: a running minimum.
        per_mile = price / mpg
        bracket = cost - levels * per_mile
        bracket[:to_pump] = np.inf
        best_so_far = np.minimum.accumulate(bracket)
        is_new_best = np.concatenate([[True], bracket[1:] < best_so_far[:-1]])
        came_from = np.maximum.accumulate(np.where(is_new_best, levels, 0))
        with_purchase = best_so_far + levels * per_mile + stop_cost
        with_purchase[len(levels) - to_pump:] = np.inf

        bought = with_purchase < cost
        cost = np.where(bought, with_purchase, cost)
        history.append((position, np.where(bought, came_from, levels)))

    cost = _drive(cost, trip - position)
    if np.isinf(cost).all():
        raise OutOfRange(f"The price file has no fuel station on this route after mile "
                         f"{position}, and the finish is too far for the fuel in the tank.")

    return _walk_back(history, stations, int(cost.argmin()), trip, mpg)


def _drive(cost, miles):
    """After driving, having f miles left means we had f + miles before."""
    after = np.full_like(cost, np.inf)
    if miles < len(cost):
        after[: len(cost) - miles] = cost[miles:]
    return after


def _walk_back(history, stations, level, position, mpg):
    purchases = []
    for index in range(len(history) - 1, -1, -1):
        mile, came_from = history[index]
        level += position - mile
        position = mile
        before = int(came_from[level])
        if before < level:
            gallons = (level - before) / mpg
            purchases.append(Purchase(index, gallons, gallons * stations[index][1]))
        level = before
    return purchases[::-1]
