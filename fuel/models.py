from django.db import models


class City(models.Model):
    """City coordinates, so most places need no API call.

    Cities of Canada and Mexico are here too, to know which coordinates are close to a border.
    Those of Canada also place the Canadian stations.
    """

    name = models.CharField(max_length=200)
    key = models.CharField(max_length=200)  # normalised name, see services/places.py
    state = models.CharField(max_length=4)
    country = models.CharField(max_length=2)
    latitude = models.FloatField()
    longitude = models.FloatField()
    population = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["country", "state", "key"], name="unique_city")
        ]

    def __str__(self):
        return f"{self.name}, {self.state}"


class FuelStation(models.Model):
    """One truck stop from the price file."""

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.FloatField(help_text="USD per gallon")
    latitude = models.FloatField()
    longitude = models.FloatField()
    at_exit = models.BooleanField(
        help_text="True: placed at its highway exit. False: at the centre of its city.")

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state})"
