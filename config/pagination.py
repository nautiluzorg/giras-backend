from collections.abc import Sequence

from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class StandardPageNumberPagination(PageNumberPagination):
    """Standard server-side pagination for all GIRAS data tables and list views."""

    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        page_size = self.get_page_size(self.request) or self.page_size
        return Response({
            'count': self.page.paginator.count,
            'page': self.page.number,
            'page_size': page_size,
            'total_pages': self.page.paginator.num_pages if self.page.paginator.count else 0,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'results': data,
        })

    def get_paginated_response_schema(self, schema):
        return {
            'type': 'object',
            'required': ['count', 'page', 'page_size', 'total_pages', 'results'],
            'properties': {
                'count': {'type': 'integer', 'example': 125},
                'page': {'type': 'integer', 'example': 1},
                'page_size': {'type': 'integer', 'example': 20},
                'total_pages': {'type': 'integer', 'example': 7},
                'next': {'type': 'string', 'nullable': True, 'format': 'uri'},
                'previous': {'type': 'string', 'nullable': True, 'format': 'uri'},
                'results': schema,
            },
        }


PAGINATION_OPENAPI_PARAMETERS = [
    OpenApiParameter(
        name='page',
        type=int,
        required=False,
        description='Nomor halaman (mulai dari 1).',
    ),
    OpenApiParameter(
        name='page_size',
        type=int,
        required=False,
        description='Jumlah baris per halaman (default 20, maks 100).',
    ),
]


def paginated_serializer_class(item_serializer_cls, name: str):
    """Build a DRF Serializer class representing a paginated response for OpenAPI schema."""
    return type(
        name,
        (serializers.Serializer,),
        {
            'count': serializers.IntegerField(),
            'page': serializers.IntegerField(),
            'page_size': serializers.IntegerField(),
            'total_pages': serializers.IntegerField(),
            'next': serializers.CharField(allow_null=True),
            'previous': serializers.CharField(allow_null=True),
            'results': item_serializer_cls(many=True),
        },
    )


def paginate_response(
    request,
    queryset_or_list,
    serializer_class,
    *,
    default_page_size: int = 20,
    max_page_size: int = 100,
    serializer_context: dict | None = None,
    view=None,
) -> Response:
    """Apply server-side PageNumberPagination on a QuerySet or Python sequence."""
    paginator = StandardPageNumberPagination()
    paginator.page_size = default_page_size
    paginator.max_page_size = max_page_size

    # Ensure deterministic list behavior if a generator was passed
    if not hasattr(queryset_or_list, 'model') and not isinstance(queryset_or_list, Sequence):
        queryset_or_list = list(queryset_or_list)

    page = paginator.paginate_queryset(queryset_or_list, request, view=view)
    context = serializer_context if serializer_context is not None else {'request': request}
    serializer = serializer_class(page, many=True, context=context)
    return paginator.get_paginated_response(serializer.data)
