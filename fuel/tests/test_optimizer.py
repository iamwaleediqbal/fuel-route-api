import random

from django.test import SimpleTestCase

from fuel.services.optimizer import OutOfRange, plan_stops


def plan(stations, miles, start_miles=0, penalty=0, max_range=500):
    """stations: (mile, price), or (mile, price, stop cost, miles to the pump)."""
    stations = [station if len(station) == 4 else (*station, penalty, 0) for station in stations]
    return plan_stops(stations, miles, start_miles=start_miles, max_range=max_range, mpg=10)


def money(purchases):
    return round(sum(p.cost for p in purchases), 6)


def greedy_cost(stations, miles, tank):
    """The textbook answer to the same problem, written in a different way, as a check:
    buy only enough to reach the next cheaper station, or fill up if there is none in range."""
    points = stations + [(miles, 0)]
    fuel = total = i = 0
    while i < len(stations):
        here, price = points[i]
        cheaper = next(j for j in range(i + 1, len(points)) if points[j][1] <= price)
        need = min(points[cheaper][0] - here, tank)
        total += max(need - fuel, 0) * price / 10
        fuel = max(need, fuel) - (points[i + 1][0] - here)
        i += 1
    return round(total, 6)


def slow_cost(stations, miles, tank, start_miles):
    """Tries every amount of fuel at every station. Returns the lowest fuel money plus stop
    costs, or None when the trip is not possible."""
    best, here = {start_miles: 0}, 0
    for mile, price, stop_cost, to_pump in stations + [(miles, 0, 0, 0)]:
        best = {fuel - (mile - here): cost for fuel, cost in best.items() if fuel >= mile - here}
        here = mile
        if mile < miles:
            for fuel, cost in list(best.items()):
                for more in range(fuel + 1, tank - to_pump + 1) if fuel >= to_pump else ():
                    total = cost + (more - fuel) * price / 10 + stop_cost
                    best[more] = min(best.get(more, total), total)
    return min(best.values(), default=None)


class OptimizerTests(SimpleTestCase):
    def test_buys_just_enough_to_reach_the_cheaper_station(self):
        result = plan([(0, 4.0), (200, 3.0)], 600)
        self.assertEqual([(p.index, p.gallons) for p in result], [(0, 20), (1, 40)])
        self.assertEqual(money(result), 200)

    def test_fills_up_at_a_cheap_station_before_expensive_ones(self):
        result = plan([(0, 3.0), (400, 5.0)], 700)
        self.assertEqual([(p.index, p.gallons) for p in result], [(0, 50), (1, 20)])

    def test_full_tank_and_short_trip_needs_no_stop(self):
        self.assertEqual(plan([(100, 3.0)], 450, start_miles=500), [])

    def test_exactly_500_miles_is_possible_but_501_is_not(self):
        self.assertEqual(plan([(0, 3.0)], 500)[0].gallons, 50)
        with self.assertRaises(OutOfRange):
            plan([(0, 3.0)], 501)

    def test_gap_between_stations_is_too_long(self):
        with self.assertRaises(OutOfRange):
            plan([(0, 3.0), (600, 3.0)], 900)

    def test_penalty_avoids_a_stop_that_saves_only_cents(self):
        stations = [(0, 3.00), (100, 2.99)]
        self.assertEqual(len(plan(stations, 400, penalty=0)), 2)
        self.assertEqual(len(plan(stations, 400, penalty=5)), 1)

    def test_the_tank_must_hold_the_drive_to_the_pump_and_back(self):
        self.assertEqual(len(plan([(495, 3.0, 0, 5)], 900, start_miles=500)), 1)
        with self.assertRaises(OutOfRange):
            plan([(496, 3.0, 0, 5)], 900, start_miles=500)
        with self.assertRaises(OutOfRange):
            plan([(100, 3.0, 0, 5)], 596, start_miles=500)

    def test_a_station_far_off_the_road_must_be_cheaper_to_be_chosen(self):
        near, far = (100, 3.00, 5, 0), (101, 2.99, 9, 0)
        self.assertEqual([p.index for p in plan([near, far], 500, start_miles=110)], [0])

    def test_matches_trying_everything_with_starting_fuel_and_stop_costs(self):
        rng, possible = random.Random(2), 0
        for _ in range(300):
            tank, miles = 20, rng.randint(10, 60)
            stations = sorted(
                (rng.randint(0, miles - 1), rng.uniform(2, 6), rng.choice([0, 0.5, 3]),
                 rng.choice([0, 0, 1, 4]))
                for _ in range(rng.randint(0, 6)))
            start_miles = rng.randint(0, tank)
            expected = slow_cost(stations, miles, tank, start_miles)
            if expected is None:
                with self.assertRaises(OutOfRange):
                    plan(stations, miles, start_miles, max_range=tank)
                continue
            possible += 1
            stops = plan(stations, miles, start_miles, max_range=tank)
            self.assertAlmostEqual(
                sum(p.cost + stations[p.index][2] for p in stops), expected, places=6)
        self.assertGreater(possible, 100)

    def test_matches_the_textbook_answer_on_random_trips(self):
        rng = random.Random(1)
        for _ in range(200):
            tank, miles = 60, rng.randint(100, 300)
            stations = [(0, rng.uniform(2, 6))]
            while stations[-1][0] + tank < miles or rng.random() < 0.5:
                mile = stations[-1][0] + rng.randint(1, tank)
                if mile >= miles:
                    break
                stations.append((mile, rng.uniform(2, 6)))
            if stations[-1][0] + tank < miles:
                continue
            self.assertAlmostEqual(
                money(plan(stations, miles, max_range=tank)),
                greedy_cost(stations, miles, tank), places=4)
