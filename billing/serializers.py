from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers

from exams.models import Exam, ExamEnrollment

from .b2c_subscription_service import get_user_subscription_coverage
from .models import Order, TryoutPackage, Voucher


class PackageExamSummarySerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True, default='')
    assessment_status_label = serializers.CharField(
        source='get_assessment_status_display',
        read_only=True,
    )

    class Meta:
        model = Exam
        fields = [
            'id',
            'title',
            'duration',
            'category_name',
            'is_free',
            'assessment_status',
            'assessment_status_label',
        ]


class TryoutPackageSerializer(serializers.ModelSerializer):
    category_code = serializers.CharField(source='category.code', read_only=True, default='')
    category_name = serializers.CharField(source='category.name', read_only=True, default='')
    market_category_code = serializers.CharField(
        source='market_category.code',
        read_only=True,
        default='',
    )
    market_category_name = serializers.CharField(
        source='market_category.name',
        read_only=True,
        default='',
    )
    education_level_code = serializers.CharField(
        source='education_level.code',
        read_only=True,
        default='',
    )
    education_level_name = serializers.CharField(
        source='education_level.name',
        read_only=True,
        default='',
    )
    exam_type_code = serializers.CharField(
        source='exam_type.code',
        read_only=True,
        default='',
    )
    exam_type_name = serializers.CharField(
        source='exam_type.name',
        read_only=True,
        default='',
    )
    assessment_status_label = serializers.CharField(
        source='get_assessment_status_display',
        read_only=True,
    )
    effective_disclaimer = serializers.CharField(
        source='get_effective_disclaimer',
        read_only=True,
    )
    is_free = serializers.BooleanField(read_only=True)
    exams = PackageExamSummarySerializer(many=True, read_only=True)
    exam_count = serializers.SerializerMethodField()
    is_owned = serializers.SerializerMethodField()

    class Meta:
        model = TryoutPackage
        fields = [
            'id',
            'code',
            'slug',
            'title',
            'subtitle',
            'description',
            'category_code',
            'category_name',
            'market_category_code',
            'market_category_name',
            'education_level_code',
            'education_level_name',
            'exam_type_code',
            'exam_type_name',
            'badge',
            'highlights',
            'price_idr',
            'original_price_idr',
            'duration_days',
            'is_active',
            'is_free',
            'is_featured',
            'assessment_status',
            'assessment_status_label',
            'disclaimer_text',
            'effective_disclaimer',
            'exam_count',
            'is_owned',
            'exams',
        ]

    def get_exam_count(self, obj) -> int:
        # Use prefetched exams when available to avoid N+1 COUNT queries
        return sum(1 for exam in obj.exams.all() if exam.is_active)

    def _get_user_ownership_sets(self, user) -> tuple[set[int], set[int], bool, set[int], set[int]]:
        cache_key = f'_giras_pkg_ownership_{user.pk}'
        cached = self.context.get(cache_key)
        if cached is not None:
            return cached

        now = timezone.now()
        active_enrolled_exam_ids = set(
            ExamEnrollment.objects.filter(
                user=user,
                status=ExamEnrollment.Status.ACTIVE,
            )
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .values_list('exam_id', flat=True)
        )
        paid_package_ids = set(
            Order.objects.filter(
                user=user,
                status=Order.Status.PAID,
            ).values_list('package_id', flat=True)
        )
        has_all_public, sub_pkg_ids, sub_cat_ids = get_user_subscription_coverage(user, now=now)
        result = (
            active_enrolled_exam_ids,
            paid_package_ids,
            has_all_public,
            sub_pkg_ids,
            sub_cat_ids,
        )
        self.context[cache_key] = result
        return result

    def get_is_owned(self, obj) -> bool:
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return False

        (
            active_enrolled_exam_ids,
            paid_package_ids,
            has_all_public,
            sub_pkg_ids,
            sub_cat_ids,
        ) = self._get_user_ownership_sets(user)

        if has_all_public or obj.id in sub_pkg_ids:
            return True
        if obj.category_id and obj.category_id in sub_cat_ids:
            return True

        active_exam_ids = [exam.id for exam in obj.exams.all() if exam.is_active]
        if not active_exam_ids:
            return obj.id in paid_package_ids

        return all(exam_id in active_enrolled_exam_ids for exam_id in active_exam_ids)


class VoucherValidateInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=50)
    package_id = serializers.IntegerField(min_value=1)


class VoucherPreviewSerializer(serializers.Serializer):
    code = serializers.CharField()
    description = serializers.CharField()
    discount_type = serializers.ChoiceField(choices=Voucher.DiscountType.choices)
    discount_value = serializers.IntegerField()
    subtotal_idr = serializers.IntegerField()
    discount_idr = serializers.IntegerField()
    total_idr = serializers.IntegerField()


class RedeemCodeInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=50)
    package_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class CreateOrderInputSerializer(serializers.Serializer):
    package_id = serializers.IntegerField(min_value=1)
    voucher_code = serializers.CharField(max_length=50, required=False, allow_blank=True, default='')


class ConfirmTransferInputSerializer(serializers.Serializer):
    payment_reference = serializers.CharField(max_length=120)
    customer_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')


class AdminOrderActionInputSerializer(serializers.Serializer):
    admin_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')


class OrderSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    package_code = serializers.CharField(source='package.code', read_only=True)
    package_slug = serializers.CharField(source='package.slug', read_only=True)
    package_title = serializers.CharField(source='package.title', read_only=True)
    package_exam_ids = serializers.SerializerMethodField()
    voucher_code = serializers.CharField(source='voucher.code', read_only=True, default='')
    approved_by_username = serializers.CharField(
        source='approved_by.username',
        read_only=True,
        default='',
    )

    class Meta:
        model = Order
        fields = [
            'id',
            'invoice_number',
            'username',
            'user_email',
            'package',
            'package_code',
            'package_slug',
            'package_title',
            'package_exam_ids',
            'voucher_code',
            'status',
            'subtotal_idr',
            'discount_idr',
            'total_idr',
            'payment_provider',
            'payment_reference',
            'payment_url',
            'payment_instructions',
            'customer_note',
            'admin_note',
            'paid_at',
            'expires_at',
            'approved_by_username',
            'created_at',
            'updated_at',
        ]

    def get_package_exam_ids(self, obj) -> list[int]:
        return list(obj.package.exams.filter(is_active=True).values_list('id', flat=True))


class MidtransWebhookResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()


class AdminTryoutPackageWriteSerializer(serializers.ModelSerializer):
    exam_ids = serializers.PrimaryKeyRelatedField(
        source='exams',
        queryset=Exam.objects.all(),
        many=True,
        required=False,
    )

    class Meta:
        model = TryoutPackage
        fields = [
            'id',
            'code',
            'slug',
            'title',
            'subtitle',
            'description',
            'category',
            'market_category',
            'education_level',
            'exam_type',
            'badge',
            'highlights',
            'price_idr',
            'original_price_idr',
            'duration_days',
            'is_active',
            'is_featured',
            'display_order',
            'assessment_status',
            'disclaimer_text',
            'exam_ids',
        ]
        read_only_fields = ['id']


class AdminVoucherSerializer(serializers.ModelSerializer):
    package_title = serializers.CharField(source='package.title', read_only=True, default='Semua Paket')

    class Meta:
        model = Voucher
        fields = [
            'id',
            'code',
            'description',
            'discount_type',
            'discount_value',
            'package',
            'package_title',
            'max_uses',
            'used_count',
            'valid_from',
            'valid_until',
            'is_active',
            'created_at',
        ]
        read_only_fields = ['id', 'used_count', 'created_at']


class AdminBatchVoucherInputSerializer(serializers.Serializer):
    prefix = serializers.CharField(max_length=25)
    quantity = serializers.IntegerField(min_value=1, max_value=500)
    discount_type = serializers.ChoiceField(
        choices=Voucher.DiscountType.choices,
        default=Voucher.DiscountType.FREE_ACCESS,
    )
    discount_value = serializers.IntegerField(min_value=0, default=100)
    package_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    max_uses_per_code = serializers.IntegerField(min_value=0, default=1)
    valid_until = serializers.DateTimeField(required=False, allow_null=True)
    description = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')


class AdminBatchVoucherResponseSerializer(serializers.Serializer):
    created_count = serializers.IntegerField()
    vouchers = AdminVoucherSerializer(many=True)


class AdminAnalyticsResponseSerializer(serializers.Serializer):
    users = serializers.DictField()
    revenue = serializers.DictField()
    assessments = serializers.DictField()


class AdminOrderRefundInputSerializer(serializers.Serializer):
    admin_note = serializers.CharField(max_length=500, required=False, allow_blank=True, default='')
    revoke_access = serializers.BooleanField(required=False, default=True)
