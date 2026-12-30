from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import reverse
from rest_framework.response import Response
from rest_framework.views import APIView, exception_handler

from .serializers import TripRequest
from .services.map_api import NoRouteFound, RoutingError
from .services.optimizer import OutOfRange
from .services.places import PlaceNotFound
from .services.planner import plan_trip
from .services.stations import PricesNotLoaded

ERROR_STATUS = {PlaceNotFound: 400, NoRouteFound: 422, OutOfRange: 422, RoutingError: 502,
                PricesNotLoaded: 503}


def _plan(params):
    """Returns (trip, None) or (None, (message, status))."""
    form = TripRequest(data=params)
    if not form.is_valid():
        message = " ".join(f"{field}: {errors[0]}" for field, errors in form.errors.items())
        return None, (message, 400)
    try:
        return plan_trip(**form.validated_data), None
    except tuple(ERROR_STATUS) as error:
        return None, (str(error), ERROR_STATUS[type(error)])


def framework_error(error, context):
    """Errors from Django REST framework, like a POST, in the same shape as ours."""
    response = exception_handler(error, context)
    if response is not None:
        response.data = {"error": str(response.data["detail"])}
    return response


class RouteView(APIView):
    """GET /api/route/?start=Chicago, IL&finish=Dallas, TX"""

    def get(self, request):
        trip, problem = _plan(request.query_params)
        if problem:
            return Response({"error": problem[0]}, status=problem[1])
        map_url = request.build_absolute_uri(
            f"{reverse('map')}?{urlencode(request.query_params)}")
        return Response({"map_url": map_url, **trip})


def map_view(request):
    """A small form, and the same trip drawn on a map."""
    if not request.GET:
        return render(request, "fuel/map.html")
    trip, problem = _plan(request.GET)
    status = problem[1] if problem else 200
    return render(request, "fuel/map.html",
                  {"asked": request.GET, "trip": trip, "error": problem and problem[0]},
                  status=status)
