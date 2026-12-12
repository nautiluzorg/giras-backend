import re
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode

from config.permissions import ROLE_PARTICIPANT, assign_role
from questions.models import AssessmentCategory, EducationLevel

from .audit import record_audit_log
from .models import AuditLog, ParticipantProfile

User = get_user_model()


class AccountError(ValueError):
    """Raised when an account registration, verification, or reset operation fails."""


def get_or_create_profile(user) -> ParticipantProfile:
    profile, _ = ParticipantProfile.objects.select_related(
        'education_level',
        'target_exam_category',
    ).get_or_create(
        user=user,
        defaults={'full_name': f'{user.first_name} {user.last_name}'.strip()},
    )
    return profile


def _resolve_profile_taxonomy(
    *,
    education_level_id: int | None = None,
    target_exam_category_id: int | None = None,
    has_education_level: bool = False,
    has_target_exam_category: bool = False,
) -> dict:
    resolved = {}
    if has_education_level:
        if education_level_id is None:
            resolved['education_level'] = None
        else:
            lvl = EducationLevel.objects.filter(pk=education_level_id, is_active=True).first()
            if lvl is None:
                raise AccountError(f'education_level_id ({education_level_id}) tidak ditemukan atau tidak aktif.')
            resolved['education_level'] = lvl

    if has_target_exam_category:
        if target_exam_category_id is None:
            resolved['target_exam_category'] = None
        else:
            cat = AssessmentCategory.objects.filter(pk=target_exam_category_id, is_active=True).first()
            if cat is None:
                raise AccountError(
                    f'target_exam_category_id ({target_exam_category_id}) tidak ditemukan atau tidak aktif.'
                )
            resolved['target_exam_category'] = cat

    return resolved


@transaction.atomic
def update_participant_profile(user, validated_data: dict) -> ParticipantProfile:
    """Update ParticipantProfile safely, resolving optional taxonomy FKs without wiping omitted fields."""
    profile = get_or_create_profile(user)
    taxonomy_fields = _resolve_profile_taxonomy(
        education_level_id=validated_data.get('education_level_id'),
        target_exam_category_id=validated_data.get('target_exam_category_id'),
        has_education_level='education_level_id' in validated_data,
        has_target_exam_category='target_exam_category_id' in validated_data,
    )

    for field in ('full_name', 'phone_number', 'province', 'city', 'institution_name'):
        if field in validated_data:
            setattr(profile, field, validated_data[field].strip())

    if 'target_assessment' in validated_data:
        normalized_target = validated_data['target_assessment'].strip().upper()
        profile.target_assessment = normalized_target or ParticipantProfile.TargetAssessment.GENERAL

    if 'allow_public_ranking' in validated_data:
        profile.allow_public_ranking = bool(validated_data['allow_public_ranking'])

    for field, value in taxonomy_fields.items():
        setattr(profile, field, value)

    profile.save()

    if 'full_name' in validated_data:
        parts = profile.full_name.strip().split(' ', 1)
        user.first_name = parts[0][:150] if parts and parts[0] else ''
        user.last_name = parts[1][:150] if len(parts) > 1 else ''
        user.save(update_fields=['first_name', 'last_name'])

    return profile


def _generate_unique_username(email: str) -> str:
    local_part = email.split('@', 1)[0].lower()
    base = re.sub(r'[^a-z0-9_]+', '_', local_part).strip('_') or 'peserta'
    base = base[:120]
    candidate = base
    while User.objects.filter(username__iexact=candidate).exists():
        candidate = f'{base[:110]}_{secrets.token_hex(3)}'
    return candidate


def _frontend_url(path: str) -> str:
    base = getattr(settings, 'FRONTEND_BASE_URL', 'http://localhost:5173').rstrip('/')
    return f'{base}{path}'


def send_verification_email(user) -> tuple[str, str]:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    verify_link = _frontend_url(f'/verify-email?uid={uid}&token={token}')
    if user.email:
        send_mail(
            subject='Verifikasi Email Akun GIRAS',
            message=(
                f'Halo {user.username},\n\n'
                'Terima kasih telah mendaftar di platform GIRAS.\n'
                f'Silakan verifikasi alamat email Anda melalui tautan berikut:\n{verify_link}\n\n'
                'Jika Anda tidak merasa mendaftar, abaikan email ini.'
            ),
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@giras.id'),
            recipient_list=[user.email],
            fail_silently=False,
        )
    return uid, token


@transaction.atomic
def register_participant(
    *,
    full_name: str,
    email: str,
    password: str,
    privacy_consent: bool,
    username: str | None = None,
    phone_number: str = '',
    target_assessment: str = ParticipantProfile.TargetAssessment.GENERAL,
    education_level_id: int | None = None,
    target_exam_category_id: int | None = None,
    province: str = '',
    city: str = '',
    institution_name: str = '',
):
    """Create a public Participant account with UU PDP consent audit and verification email."""
    if not privacy_consent:
        raise AccountError(
            'Anda wajib menyetujui Ketentuan Penggunaan dan Kebijakan Privasi (UU PDP).'
        )

    taxonomy_fields = _resolve_profile_taxonomy(
        education_level_id=education_level_id,
        target_exam_category_id=target_exam_category_id,
        has_education_level=education_level_id is not None,
        has_target_exam_category=target_exam_category_id is not None,
    )

    cleaned_email = email.strip().lower()
    if User.objects.filter(email__iexact=cleaned_email).exists():
        raise AccountError('Alamat email ini sudah terdaftar. Silakan masuk atau reset password.')

    cleaned_username = (username or '').strip()
    if cleaned_username:
        if User.objects.filter(username__iexact=cleaned_username).exists():
            raise AccountError('Username sudah digunakan. Silakan pilih username lain.')
    else:
        cleaned_username = _generate_unique_username(cleaned_email)

    candidate_user = User(username=cleaned_username, email=cleaned_email)
    try:
        validate_password(password, user=candidate_user)
    except DjangoValidationError as exc:
        raise AccountError(' '.join(exc.messages)) from exc

    name_parts = full_name.strip().split(' ', 1)
    first_name = name_parts[0][:150]
    last_name = name_parts[1][:150] if len(name_parts) > 1 else ''

    user = User.objects.create_user(
        username=cleaned_username,
        email=cleaned_email,
        password=password,
        first_name=first_name,
        last_name=last_name,
    )
    assign_role(user, ROLE_PARTICIPANT)

    normalized_target = (target_assessment or '').strip().upper() or ParticipantProfile.TargetAssessment.GENERAL
    profile = ParticipantProfile.objects.create(
        user=user,
        full_name=full_name.strip(),
        phone_number=phone_number.strip(),
        target_assessment=normalized_target,
        province=province.strip(),
        city=city.strip(),
        institution_name=institution_name.strip(),
        privacy_consent_accepted_at=timezone.now(),
        privacy_policy_version='1.0',
        **taxonomy_fields,
    )
    send_verification_email(user)
    return user, profile


def _decode_user_from_uid(uid: str):
    try:
        user_id = force_str(urlsafe_base64_decode(uid))
        return User.objects.filter(pk=user_id, is_active=True).first()
    except Exception:
        return None


@transaction.atomic
def verify_email_token(*, uid: str, token: str):
    user = _decode_user_from_uid(uid)
    if user is None or not default_token_generator.check_token(user, token):
        raise AccountError('Tautan verifikasi email tidak valid atau sudah kedaluwarsa.')

    profile = get_or_create_profile(user)
    if not profile.email_verified:
        profile.email_verified = True
        profile.email_verified_at = timezone.now()
        profile.save(update_fields=['email_verified', 'email_verified_at', 'updated_at'])
    return user, profile


def request_password_reset(email: str) -> tuple[str, str] | None:
    """Send password reset link if email exists; silently succeed otherwise to avoid enumeration."""
    cleaned_email = email.strip().lower()
    user = User.objects.filter(email__iexact=cleaned_email, is_active=True).first()
    if user is None:
        return None

    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    reset_link = _frontend_url(f'/reset-password?uid={uid}&token={token}')
    send_mail(
        subject='Reset Password Akun GIRAS',
        message=(
            f'Halo {user.username},\n\n'
            'Kami menerima permintaan untuk mengatur ulang password akun GIRAS Anda.\n'
            f'Klik tautan berikut untuk membuat password baru:\n{reset_link}\n\n'
            'Jika Anda tidak meminta reset password, abaikan email ini.'
        ),
        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@giras.id'),
        recipient_list=[user.email],
        fail_silently=False,
    )
    return uid, token


@transaction.atomic
def confirm_password_reset(*, uid: str, token: str, new_password: str):
    user = _decode_user_from_uid(uid)
    if user is None or not default_token_generator.check_token(user, token):
        raise AccountError('Tautan reset password tidak valid atau sudah kedaluwarsa.')

    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise AccountError(' '.join(exc.messages)) from exc

    user.set_password(new_password)
    user.save(update_fields=['password'])
    profile = get_or_create_profile(user)
    if profile.must_change_password:
        profile.must_change_password = False
        profile.save(update_fields=['must_change_password', 'updated_at'])
    return user


@transaction.atomic
def change_user_password(*, user, old_password: str, new_password: str):
    if not user.check_password(old_password):
        raise AccountError('Password lama tidak sesuai.')

    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise AccountError(' '.join(exc.messages)) from exc

    user.set_password(new_password)
    user.save(update_fields=['password'])
    profile = get_or_create_profile(user)
    if profile.must_change_password:
        profile.must_change_password = False
        profile.save(update_fields=['must_change_password', 'updated_at'])
    return user


@transaction.atomic
def deactivate_own_account(*, user, password: str):
    """UU PDP right-to-erasure: deactivate account and anonymize personal profile data."""
    if not user.check_password(password):
        raise AccountError('Password konfirmasi tidak sesuai.')

    profile = get_or_create_profile(user)
    old_avatar_path = profile.avatar_storage_path
    profile.full_name = ''
    profile.avatar_url = ''
    profile.avatar_storage_path = ''
    profile.phone_number = ''
    profile.province = ''
    profile.city = ''
    profile.institution_name = ''
    profile.email_verified = False
    profile.save(
        update_fields=[
            'full_name',
            'avatar_url',
            'avatar_storage_path',
            'phone_number',
            'province',
            'city',
            'institution_name',
            'email_verified',
            'updated_at',
        ]
    )
    if old_avatar_path:
        from .avatar_service import delete_avatar_storage_file

        transaction.on_commit(lambda: delete_avatar_storage_file(old_avatar_path))

    user.email = f'deleted_{user.pk}_{secrets.token_hex(4)}@deleted.local'
    user.first_name = ''
    user.last_name = ''
    user.is_active = False
    user.save(update_fields=['email', 'first_name', 'last_name', 'is_active'])
    record_audit_log(
        actor=user,
        action=AuditLog.Action.ACCOUNT_DEACTIVATED,
        target_type='User',
        target_id=user.pk,
        summary=f'Akun user #{user.pk} dinonaktifkan dan dianonimkan (UU PDP)',
        before_data={'is_active': True},
        after_data={'is_active': False, 'anonymized': True},
    )
    return user
