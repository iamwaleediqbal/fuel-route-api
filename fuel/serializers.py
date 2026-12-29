from django.conf import settings
from rest_framework import serializers


class TripRequest(serializers.Serializer):
    start = serializers.CharField(max_length=200)
    finish = serializers.CharField(max_length=200)
    start_gallons = serializers.IntegerField(
        min_value=0, max_value=settings.FULL_TANK_GALLONS, default=settings.FULL_TANK_GALLONS)
