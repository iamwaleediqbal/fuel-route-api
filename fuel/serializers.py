from rest_framework import serializers


class TripRequest(serializers.Serializer):
    start = serializers.CharField(max_length=200)
    finish = serializers.CharField(max_length=200)
    start_full = serializers.BooleanField(default=False)
