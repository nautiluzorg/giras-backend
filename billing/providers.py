"""Pluggable payment provider adapters for GIRAS Billing.

Default provider is `ManualTransferProvider` (bank transfer / static QRIS + admin approval)
so the platform can launch immediately in Indonesia without requiring a payment gateway account.
When a Midtrans account is ready, set PAYMENT_PROVIDER=midtrans and MIDTRANS_SERVER_KEY in .env.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from abc import ABC, abstractmethod
from urllib.parse import quote

import requests
from django.conf import settings


class PaymentProviderError(Exception):
    """Raised when an external payment provider request fails."""


class BasePaymentProvider(ABC):
    provider_code: str = 'MANUAL'

    @abstractmethod
    def create_payment(self, order) -> dict:
        """Return {'payment_url': str, 'payment_instructions': dict, 'payment_reference': str}."""

    def verify_webhook_signature(self, payload: dict) -> bool:
        return False


class ManualTransferProvider(BasePaymentProvider):
    provider_code = 'MANUAL'

    def create_payment(self, order) -> dict:
        bank_name = getattr(settings, 'PAYMENT_BANK_NAME', 'BCA')
        account_number = getattr(settings, 'PAYMENT_BANK_ACCOUNT_NUMBER', 'Belum dikonfigurasi')
        account_name = getattr(settings, 'PAYMENT_BANK_ACCOUNT_NAME', 'GIRAS Assessment')
        whatsapp_number = getattr(settings, 'PAYMENT_WHATSAPP_NUMBER', '').strip()
        qris_image_url = getattr(settings, 'PAYMENT_QRIS_IMAGE_URL', '').strip()

        whatsapp_url = ''
        if whatsapp_number:
            clean_wa = ''.join(ch for ch in whatsapp_number if ch.isdigit())
            message = (
                f'Halo Admin GIRAS, saya ingin konfirmasi pembayaran '
                f'Invoice {order.invoice_number} untuk paket "{order.package.title}" '
                f'sebesar Rp{order.total_idr:,}.'
            )
            whatsapp_url = f'https://wa.me/{clean_wa}?text={quote(message)}'

        instructions = {
            'mode': 'MANUAL_TRANSFER',
            'bank_name': bank_name,
            'account_number': account_number,
            'account_name': account_name,
            'amount_idr': order.total_idr,
            'qris_image_url': qris_image_url,
            'whatsapp_number': whatsapp_number,
            'whatsapp_url': whatsapp_url,
            'steps': [
                f'Transfer tepat sebesar Rp{order.total_idr:,} ke rekening {bank_name} {account_number} a.n. {account_name}.',
                f'Cantumkan nomor invoice {order.invoice_number} pada berita transfer (opsional).',
                'Masukkan referensi/nama pengirim di halaman Riwayat Pesanan atau kirim bukti transfer melalui WhatsApp Admin.',
                'Akses ujian pada paket otomatis aktif setelah diverifikasi Admin.',
            ],
        }
        return {
            'payment_url': '',
            'payment_reference': '',
            'payment_instructions': instructions,
        }


class MidtransSnapProvider(BasePaymentProvider):
    provider_code = 'MIDTRANS'

    def _get_server_key(self) -> str:
        return getattr(settings, 'MIDTRANS_SERVER_KEY', '').strip()

    def _get_snap_url(self) -> str:
        is_prod = getattr(settings, 'MIDTRANS_IS_PRODUCTION', False)
        if is_prod:
            return 'https://app.midtrans.com/snap/v1/transactions'
        return 'https://app.sandbox.midtrans.com/snap/v1/transactions'

    def create_payment(self, order) -> dict:
        server_key = self._get_server_key()
        if not server_key:
            raise PaymentProviderError(
                'MIDTRANS_SERVER_KEY belum dikonfigurasi. Gunakan PAYMENT_PROVIDER=manual atau lengkapi kredensial Midtrans.'
            )

        auth_token = base64.b64encode(f'{server_key}:'.encode()).decode()
        customer_name = order.user.username
        if hasattr(order.user, 'participant_profile') and order.user.participant_profile.full_name:
            customer_name = order.user.participant_profile.full_name

        payload = {
            'transaction_details': {
                'order_id': order.invoice_number,
                'gross_amount': order.total_idr,
            },
            'item_details': [
                {
                    'id': order.package.code[:50],
                    'price': order.total_idr,
                    'quantity': 1,
                    'name': order.package.title[:50],
                }
            ],
            'customer_details': {
                'first_name': customer_name[:50],
                'email': order.user.email or f'{order.user.username}@giras.local',
            },
        }

        try:
            response = requests.post(
                self._get_snap_url(),
                json=payload,
                headers={
                    'Accept': 'application/json',
                    'Content-Type': 'application/json',
                    'Authorization': f'Basic {auth_token}',
                },
                timeout=15,
            )
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            raise PaymentProviderError(f'Gagal membuat transaksi Midtrans: {exc}') from exc

        return {
            'payment_url': data.get('redirect_url', ''),
            'payment_reference': data.get('token', ''),
            'payment_instructions': {
                'mode': 'MIDTRANS_SNAP',
                'snap_token': data.get('token', ''),
                'redirect_url': data.get('redirect_url', ''),
                'client_key': getattr(settings, 'MIDTRANS_CLIENT_KEY', ''),
                'is_production': getattr(settings, 'MIDTRANS_IS_PRODUCTION', False),
            },
        }

    def verify_webhook_signature(self, payload: dict) -> bool:
        server_key = self._get_server_key()
        if not server_key:
            return False

        order_id = str(payload.get('order_id', ''))
        status_code = str(payload.get('status_code', ''))
        gross_amount = str(payload.get('gross_amount', ''))
        signature_key = str(payload.get('signature_key', ''))
        if not (order_id and status_code and gross_amount and signature_key):
            return False

        raw = f'{order_id}{status_code}{gross_amount}{server_key}'.encode()
        expected = hashlib.sha512(raw).hexdigest()
        return hmac.compare_digest(expected, signature_key)


def get_active_payment_provider() -> BasePaymentProvider:
    configured = getattr(settings, 'PAYMENT_PROVIDER', 'manual').strip().lower()
    if configured == 'midtrans':
        return MidtransSnapProvider()
    return ManualTransferProvider()
