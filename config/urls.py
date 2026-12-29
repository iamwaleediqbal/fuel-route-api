from django.urls import path

from fuel.views import RouteView, map_view

urlpatterns = [
    path("", map_view, name="home"),
    path("api/route/", RouteView.as_view(), name="route"),
    path("map/", map_view, name="map"),
]
