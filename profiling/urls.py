from django.urls import path

from .views import (
    GlobalDimensionBandDetailAPIView,
    GlobalDimensionBandListCreateAPIView,
    GlobalDimensionDetailAPIView,
    GlobalDimensionListCreateAPIView,
)

urlpatterns = [
    path(
        'dimensions/',
        GlobalDimensionListCreateAPIView.as_view(),
        name='profiling-dimension-list-create',
    ),
    path(
        'dimensions/<int:dimension_id>/',
        GlobalDimensionDetailAPIView.as_view(),
        name='profiling-dimension-detail',
    ),
    path(
        'dimensions/<int:dimension_id>/bands/',
        GlobalDimensionBandListCreateAPIView.as_view(),
        name='profiling-dimension-band-list-create',
    ),
    path(
        'dimensions/<int:dimension_id>/bands/<int:band_id>/',
        GlobalDimensionBandDetailAPIView.as_view(),
        name='profiling-dimension-band-detail',
    ),
]
