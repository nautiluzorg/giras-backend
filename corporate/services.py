"""Corporate recruitment services: candidate CSV import & lifecycle helpers (Task 3.1)."""

from __future__ import annotations

import csv
import io

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction

from accounts.audit import record_audit_log
from accounts.models import AuditLog

from .models import CandidateApplication, JobRequisition

User = get_user_model()

MAX_CANDIDATE_IMPORT_ROWS = 1000
CANDIDATE_IMPORT_HEADERS = (
    'full_name',
    'email',
    'phone_number',
    'candidate_code',
    'source',
    'notes',
)


class CorporateError(ValueError):
    """Raised when a corporate recruitment domain operation fails."""


def generate_candidate_import_template_csv() -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(CANDIDATE_IMPORT_HEADERS)
    writer.writerow([
        'Andi Pratama',
        'andi.pratama@example.com',
        '081234567890',
        'CAND-001',
        'Job Portal',
        'Lulusan D3 Teknik Mesin',
    ])
    writer.writerow([
        'Siti Nurhaliza',
        'siti.nur@example.com',
        '082198765432',
        'CAND-002',
        'Referral',
        'Pengalaman 2 tahun QA',
    ])
    return '\ufeff' + output.getvalue()


def bulk_import_candidates_csv(
    requisition: JobRequisition,
    uploaded_file,
    *,
    actor=None,
    dry_run: bool = False,
    request=None,
) -> dict:
    """Import or update CandidateApplication rows for a JobRequisition from UTF-8 CSV."""
    try:
        raw_bytes = uploaded_file.read()
        decoded = raw_bytes.decode('utf-8-sig')
    except Exception as exc:
        raise CorporateError(f'File CSV tidak dapat dibaca sebagai UTF-8: {exc}') from exc

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        raise CorporateError('File CSV kosong atau tidak memiliki baris header.')

    normalized_headers = {h.strip().lower() for h in reader.fieldnames if h}
    if not {'full_name', 'email'}.issubset(normalized_headers):
        raise CorporateError('Header CSV wajib memuat kolom minimal: full_name, email.')

    rows = list(reader)
    if len(rows) > MAX_CANDIDATE_IMPORT_ROWS:
        raise CorporateError(
            f'Maksimum {MAX_CANDIDATE_IMPORT_ROWS} baris per file import kandidat.'
        )

    first_stage = requisition.stages.order_by('stage_order', 'id').first()
    existing_by_email = {
        app.email.lower(): app
        for app in CandidateApplication.objects.filter(requisition=requisition)
    }
    users_by_email = {
        u.email.lower(): u
        for u in User.objects.filter(is_active=True).exclude(email='')
    }

    seen_in_file: set[str] = set()
    valid_entries: list[dict] = []
    errors: list[dict] = []

    for row_idx, raw_row in enumerate(rows, start=2):
        row = {
            (k.strip().lower() if k else ''): (v.strip() if isinstance(v, str) else '')
            for k, v in raw_row.items()
        }
        full_name = row.get('full_name', '')
        email = row.get('email', '').lower()
        phone_number = row.get('phone_number', '')[:40]
        candidate_code = row.get('candidate_code', '')[:64]
        source = row.get('source', '')[:80]
        hr_notes = row.get('notes', '')

        if not full_name:
            errors.append({'row': row_idx, 'message': 'Kolom full_name wajib diisi.'})
            continue
        if not email:
            errors.append({'row': row_idx, 'message': 'Kolom email wajib diisi.'})
            continue
        try:
            validate_email(email)
        except DjangoValidationError:
            errors.append({'row': row_idx, 'message': f'Format email tidak valid: {email}.'})
            continue

        if email in seen_in_file:
            errors.append({'row': row_idx, 'message': f'Email duplikat dalam file CSV: {email}.'})
            continue
        seen_in_file.add(email)

        valid_entries.append({
            'row': row_idx,
            'full_name': full_name[:150],
            'email': email,
            'phone_number': phone_number,
            'candidate_code': candidate_code,
            'source': source,
            'hr_notes': hr_notes,
            'is_existing': email in existing_by_email,
        })

    created_count = 0
    updated_count = 0

    if not dry_run and valid_entries:
        with transaction.atomic():
            for entry in valid_entries:
                email = entry['email']
                matched_user = users_by_email.get(email)
                existing = existing_by_email.get(email)
                if existing is not None:
                    existing.full_name = entry['full_name']
                    if entry['phone_number']:
                        existing.phone_number = entry['phone_number']
                    if entry['candidate_code']:
                        existing.candidate_code = entry['candidate_code']
                    if entry['source']:
                        existing.source = entry['source']
                    if entry['hr_notes']:
                        existing.hr_notes = entry['hr_notes']
                    if existing.user_id is None and matched_user is not None:
                        existing.user = matched_user
                    existing.save()
                    updated_count += 1
                else:
                    CandidateApplication.objects.create(
                        organization=requisition.organization,
                        requisition=requisition,
                        user=matched_user,
                        full_name=entry['full_name'],
                        email=email,
                        phone_number=entry['phone_number'],
                        candidate_code=entry['candidate_code'],
                        source=entry['source'],
                        hr_notes=entry['hr_notes'],
                        current_stage=first_stage,
                        status=CandidateApplication.Status.APPLIED,
                    )
                    created_count += 1

        record_audit_log(
            actor=actor,
            action=AuditLog.Action.CANDIDATES_IMPORTED,
            target_type='JobRequisition',
            target_id=requisition.pk,
            summary=(
                f'Import CSV kandidat untuk {requisition.code}: '
                f'{created_count} baru, {updated_count} diperbarui'
            ),
            after_data={
                'organization_id': requisition.organization_id,
                'requisition_id': requisition.pk,
                'created_count': created_count,
                'updated_count': updated_count,
                'failed_count': len(errors),
            },
            request=request,
        )
    else:
        created_count = sum(1 for e in valid_entries if not e['is_existing'])
        updated_count = sum(1 for e in valid_entries if e['is_existing'])

    return {
        'total_rows': len(rows),
        'valid_rows': len(valid_entries),
        'created_count': created_count,
        'updated_count': updated_count,
        'failed_count': len(errors),
        'dry_run': dry_run,
        'errors': errors,
    }
