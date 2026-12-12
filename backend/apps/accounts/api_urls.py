from django.urls import path

from .views import (
    ConfigView,
    DemoLoginView,
    DemoUsersView,
    MeView,
    StoreListView,
)

urlpatterns = [
    path("config/", ConfigView.as_view(), name="config"),
    path("demo/", DemoLoginView.as_view(), name="demo-login"),
    path("me/", MeView.as_view(), name="me"),
    path("stores/", StoreListView.as_view(), name="stores"),
    path("demo-users/", DemoUsersView.as_view(), name="demo-users"),
]
