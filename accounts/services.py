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

from .models import ParticipantProfile

User = get_user_model()


class AccountError(ValueError):
    """Raised when an account registration, verification, or reset operation fails."""


def get_or_create_profile(user) -> ParticipantProfile:
    profile, _ = ParticipantProfile.objects.get_or_create(
        user=user,
        defaults={'full_name': f'{user.first_name} {user.last_name}'.strip()},
    )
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
    province: str = '',
    city: str = '',
    institution_name: str = '',
):
    """Create a public Participant account with UU PDP consent audit and verification email."""
    if not privacy_consent:
        raise AccountError(
            'Anda wajib menyetujui Ketentuan Penggunaan dan Kebijakan Privasi (UU PDP).'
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

    profile = ParticipantProfile.objects.create(
        user=user,
        full_name=full_name.strip(),
        phone_number=phone_number.strip(),
        target_assessment=target_assessment,
        province=province.strip(),
        city=city.strip(),
        institution_name=institution_name.strip(),
        privacy_consent_accepted_at=timezone.now(),
        privacy_policy_version='1.0',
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
    return user


@transaction.atomic
def deactivate_own_account(*, user, password: str):
    """UU PDP right-to-erasure: deactivate account and anonymize personal profile data."""
    if not user.check_password(password):
        raise AccountError('Password konfirmasi tidak sesuai.')

    profile = get_or_create_profile(user)
    profile.full_name = ''
    profile.phone_number = ''
    profile.province = ''
    profile.city = ''
    profile.institution_name = ''
    profile.email_verified = False
    profile.save(
        update_fields=[
            'full_name',
            'phone_number',
            'province',
            'city',
            'institution_name',
            'email_verified',
            'updated_at',
        ]
    )

    user.email = f'deleted_{user.pk}_{secrets.token_hex(4)}@deleted.local'
    user.first_name = ''
    user.last_name = ''
    user.is_active = False
    user.save(update_fields=['email', 'first_name', 'last_name', 'is_active'])
    return user
