"""Bulk import service for Question + QuestionVersion + Options from CSV or Excel (.xlsx)."""

from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation

from django.db import transaction
from openpyxl import load_workbook
from rest_framework.exceptions import PermissionDenied, ValidationError

from config.permissions import ROLE_ADMIN, ROLE_REVIEWER, user_has_any_role

from .models import (
    AssessmentCategory,
    ContentVisibility,
    EducationLevel,
    Question,
    QuestionAuditLog,
    QuestionBankItem,
    QuestionSource,
    QuestionStatusHistory,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Topic,
)

TEMPLATE_HEADERS = [
    'question_text',
    'question_type',
    'difficulty',
    'category_code',
    'option_a',
    'option_b',
    'option_c',
    'option_d',
    'option_e',
    'correct_options',
    'score_a',
    'score_b',
    'score_c',
    'score_d',
    'score_e',
    'expected_answer_text',
    'numerical_tolerance',
    'explanation',
    'question_code',
    'education_level_code',
    'subject_code',
    'topic_code',
    'source_name',
    'estimated_time_seconds',
]

TEMPLATE_SAMPLE_ROWS = [
    [
        'Semboyan Bhinneka Tunggal Ika berasal dari kitab Sutasoma karangan...',
        'SINGLE_CHOICE',
        'EASY',
        'CPNS',
        'Mpu Prapanca',
        'Mpu Tantular',
        'Mpu Sedah',
        'Mpu Panuluh',
        'Mpu Gandring',
        'B',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        'Kitab Sutasoma dikarang oleh Mpu Tantular pada masa Kerajaan Majapahit.',
        '',
        'UMUM',
        '',
        '',
        'Tim Konten Internal GIRAS',
        '60',
    ],
    [
        'Seorang warga datang menjelang loket tutup dengan berkas kurang lengkap. Sikap Anda...',
        'SINGLE_CHOICE',
        'MEDIUM',
        'CPNS',
        'Menyambut ramah dan membantu menyiapkan daftar berkas untuk besok',
        'Menerima berkas sementara dan meminta dilengkapi besok',
        'Meminta warga datang lagi besok pagi',
        'Mengalihkan ke rekan kerja lain',
        'Menolak langsung karena loket mau tutup',
        'A',
        '5',
        '4',
        '3',
        '2',
        '1',
        '',
        '',
        'Pelayanan publik prima (TKP poin 5) mengutamakan empati dan solusi konkret.',
        '',
        'UMUM',
        '',
        '',
        'Tim Konten Internal GIRAS',
        '60',
    ],
    [
        'Jika $2x + 6 = 18$, berapakah nilai $x$?',
        'NUMERICAL',
        'EASY',
        'UTBK',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '',
        '6',
        '0.01',
        '$2x = 12 \\Rightarrow x = 6$.',
        '',
        'SMA_SMK',
        '',
        '',
        'Tim Konten Internal GIRAS',
        '90',
    ],
]

VALID_QUESTION_TYPES = {choice[0] for choice in Question.QuestionType.choices}
VALID_DIFFICULTIES = {choice[0] for choice in Question.Difficulty.choices}
OPTION_LETTERS = ('A', 'B', 'C', 'D', 'E')


def generate_import_template_csv() -> str:
    """Return a UTF-8 BOM CSV string ready to open cleanly in Microsoft Excel Indonesia."""
    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(TEMPLATE_HEADERS)
    for row in TEMPLATE_SAMPLE_ROWS:
        writer.writerow(row)
    return buffer.getvalue()


def _normalize_cell(value) -> str:
    if value is None:
        return ''
    return str(value).strip()


def _parse_decimal(raw: str, field_name: str) -> Decimal | None:
    if not raw:
        return None
    try:
        return Decimal(raw.replace(',', '.'))
    except InvalidOperation as exc:
        raise ValueError(f'Nilai desimal tidak valid pada kolom {field_name}: "{raw}".') from exc


def _read_rows_from_upload(uploaded_file) -> list[tuple[int, dict[str, str]]]:
    filename = (getattr(uploaded_file, 'name', '') or '').lower()
    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise ValidationError({'file': 'File upload kosong.'})

    if filename.endswith('.xlsx'):
        try:
            wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            ws = wb.active
            row_iter = ws.iter_rows(values_only=True)
            header_row = next(row_iter, None)
            if not header_row:
                raise ValidationError({'file': 'Worksheet Excel kosong.'})
            headers = [_normalize_cell(col).lower() for col in header_row]
            rows: list[tuple[int, dict[str, str]]] = []
            for row_num, values in enumerate(row_iter, start=2):
                record = {
                    headers[idx]: _normalize_cell(values[idx] if idx < len(values) else '')
                    for idx in range(len(headers))
                    if headers[idx]
                }
                if any(record.values()):
                    rows.append((row_num, record))
            wb.close()
            return rows
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError({'file': f'Gagal membaca file Excel (.xlsx): {exc}'}) from exc

    if filename.endswith('.csv') or not filename:
        try:
            text = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = raw_bytes.decode('latin-1')
            except UnicodeDecodeError as exc:
                raise ValidationError({'file': 'Encoding CSV tidak dikenali. Gunakan UTF-8.'}) from exc

        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValidationError({'file': 'Header CSV tidak ditemukan.'})
        rows = []
        for row_num, raw_row in enumerate(reader, start=2):
            record = {
                (k or '').strip().lower(): _normalize_cell(v)
                for k, v in raw_row.items()
                if k and k.strip()
            }
            if any(record.values()):
                rows.append((row_num, record))
        return rows

    raise ValidationError({'file': 'Format file harus .csv atau .xlsx.'})


def bulk_import_questions(
    *,
    uploaded_file,
    user,
    auto_publish: bool = False,
    dry_run: bool = False,
    organization=None,
    visibility: str | None = None,
    question_bank=None,
    allow_auto_publish: bool = False,
) -> dict:
    if (
        auto_publish
        and not allow_auto_publish
        and not user_has_any_role(user, {ROLE_REVIEWER, ROLE_ADMIN})
    ):
        raise PermissionDenied(
            'Hanya Reviewer atau Admin yang dapat menggunakan opsi auto_publish saat import.'
        )

    if question_bank is not None and organization is not None:
        if question_bank.organization_id != organization.id:
            raise ValidationError(
                {'question_bank_id': 'Bank soal tidak berasal dari organisasi ini.'}
            )

    resolved_visibility = visibility or (
        ContentVisibility.ORG_PRIVATE
        if organization is not None
        else ContentVisibility.PLATFORM_PUBLIC
    )

    parsed_rows = _read_rows_from_upload(uploaded_file)
    if not parsed_rows:
        raise ValidationError({'file': 'Tidak ada baris soal yang ditemukan dalam file.'})

    categories_by_code = {
        cat.code.upper(): cat for cat in AssessmentCategory.objects.filter(is_active=True)
    }
    levels_by_code = {
        lvl.code.upper(): lvl for lvl in EducationLevel.objects.filter(is_active=True)
    }
    subjects_by_code = {
        subj.code.upper(): subj for subj in Subject.objects.filter(is_active=True)
    }
    topics_by_subject_and_code: dict[tuple[int, str], Topic] = {}
    topics_by_code: dict[str, Topic] = {}
    for top in Topic.objects.filter(is_active=True):
        topics_by_subject_and_code[(top.subject_id, top.code.upper())] = top
        topics_by_code.setdefault(top.code.upper(), top)

    existing_question_codes = set(Question.objects.values_list('code', flat=True))
    seen_import_codes: set[str] = set()

    target_status = (
        QuestionVersion.WorkflowStatus.PUBLISHED
        if auto_publish
        else QuestionVersion.WorkflowStatus.DRAFT
    )

    errors: list[dict] = []
    valid_payloads: list[dict] = []

    for row_num, row in parsed_rows:
        try:
            question_text = row.get('question_text', '').strip()
            if not question_text:
                raise ValueError('Kolom question_text wajib diisi.')

            qtype = (row.get('question_type') or Question.QuestionType.SINGLE_CHOICE).upper()
            if qtype not in VALID_QUESTION_TYPES:
                raise ValueError(
                    f'question_type "{qtype}" tidak dikenal. Pilihan: {", ".join(sorted(VALID_QUESTION_TYPES))}.'
                )

            difficulty = (row.get('difficulty') or Question.Difficulty.MEDIUM).upper()
            if difficulty not in VALID_DIFFICULTIES:
                raise ValueError(
                    f'difficulty "{difficulty}" tidak dikenal. Pilihan: {", ".join(sorted(VALID_DIFFICULTIES))}.'
                )

            category = None
            category_code = row.get('category_code', '').upper()
            if category_code:
                category = categories_by_code.get(category_code)

            education_level = None
            level_code = row.get('education_level_code', '').upper()
            if level_code:
                education_level = levels_by_code.get(level_code)

            subject = None
            subject_code = row.get('subject_code', '').upper()
            if subject_code:
                subject = subjects_by_code.get(subject_code)

            topic = None
            topic_code = row.get('topic_code', '').upper()
            if topic_code:
                if subject is not None:
                    topic = topics_by_subject_and_code.get((subject.id, topic_code))
                if topic is None:
                    topic = topics_by_code.get(topic_code)

            question_code = row.get('question_code', '').strip().upper()
            if question_code:
                if question_code in existing_question_codes or question_code in seen_import_codes:
                    raise ValueError(f'question_code "{question_code}" sudah digunakan atau duplikat.')
                seen_import_codes.add(question_code)

            source_name = row.get('source_name', '').strip()

            estimated_time_raw = row.get('estimated_time_seconds', '').strip()
            estimated_time_seconds = None
            if estimated_time_raw:
                if not estimated_time_raw.isdigit() or int(estimated_time_raw) < 1:
                    raise ValueError(
                        f'estimated_time_seconds tidak valid: "{estimated_time_raw}".'
                    )
                estimated_time_seconds = int(estimated_time_raw)

            explanation = row.get('explanation', '')
            expected_answer_text = row.get('expected_answer_text', '')
            numerical_tolerance = _parse_decimal(
                row.get('numerical_tolerance', ''),
                'numerical_tolerance',
            )

            correct_raw = row.get('correct_options', '').upper()
            correct_letters = {
                token.strip()
                for token in correct_raw.replace(';', ',').split(',')
                if token.strip()
            }

            options: list[dict] = []
            for letter in OPTION_LETTERS:
                opt_text = row.get(f'option_{letter.lower()}', '')
                if not opt_text:
                    continue
                opt_score = _parse_decimal(
                    row.get(f'score_{letter.lower()}', ''),
                    f'score_{letter.lower()}',
                )
                options.append({
                    'letter': letter,
                    'text': opt_text,
                    'is_correct': letter in correct_letters,
                    'option_score': opt_score,
                })

            is_choice = qtype in {
                Question.QuestionType.SINGLE_CHOICE,
                Question.QuestionType.MULTIPLE_CHOICE,
                Question.QuestionType.TRUE_FALSE,
            }
            if is_choice:
                if len(options) < 2:
                    raise ValueError(f'Soal tipe {qtype} minimal harus memiliki 2 opsi (option_a, option_b).')
                has_correct_or_score = any(
                    opt['is_correct'] or opt['option_score'] is not None for opt in options
                )
                if not has_correct_or_score:
                    raise ValueError(
                        'Tentukan minimal 1 jawaban benar pada correct_options (mis. A) atau bobot score_a..score_e.'
                    )

            valid_payloads.append({
                'row': row_num,
                'question_code': question_code,
                'question_text': question_text,
                'question_type': qtype,
                'difficulty': difficulty,
                'category': category,
                'education_level': education_level,
                'subject': subject,
                'topic': topic,
                'source_name': source_name,
                'estimated_time_seconds': estimated_time_seconds,
                'explanation': explanation,
                'expected_answer_text': expected_answer_text,
                'numerical_tolerance': numerical_tolerance,
                'options': options,
            })
        except ValueError as exc:
            errors.append({'row': row_num, 'message': str(exc)})

    created_version_ids: list[int] = []
    if not dry_run and valid_payloads:
        upload_name = (getattr(uploaded_file, 'name', '') or 'upload')[:150]
        source_cache: dict[str, QuestionSource] = {}
        with transaction.atomic():
            for idx, item in enumerate(valid_payloads, start=1):
                source = None
                if item['source_name']:
                    cache_key = item['source_name'].casefold()
                    if cache_key not in source_cache:
                        source_cache[cache_key], _ = QuestionSource.objects.get_or_create(
                            source_type=QuestionSource.SourceType.IMPORT,
                            name=item['source_name'][:200],
                        )
                    source = source_cache[cache_key]

                question = Question.objects.create(
                    exam=None,
                    code=item['question_code'],
                    organization=organization,
                    visibility=resolved_visibility,
                    question_text=item['question_text'],
                    order=idx,
                    question_type=item['question_type'],
                    difficulty=item['difficulty'],
                    estimated_time_seconds=item['estimated_time_seconds'],
                    explanation=item['explanation'],
                    category=item['category'],
                    education_level=item['education_level'],
                    subject=item['subject'],
                    topic=item['topic'],
                    source=source,
                    author=user,
                )
                if question_bank is not None:
                    QuestionBankItem.objects.get_or_create(
                        bank=question_bank,
                        question=question,
                        defaults={'added_by': user},
                    )
                version = QuestionVersion.objects.create(
                    question=question,
                    version_number=1,
                    workflow_status=target_status,
                    question_text=item['question_text'],
                    explanation=item['explanation'],
                    expected_answer_text=item['expected_answer_text'],
                    numerical_tolerance=item['numerical_tolerance'],
                    question_type=item['question_type'],
                    difficulty=item['difficulty'],
                    estimated_time_seconds=item['estimated_time_seconds'],
                    category=item['category'],
                    education_level=item['education_level'],
                    subject=item['subject'],
                    topic=item['topic'],
                    source=source,
                    author=user,
                )
                if item['options']:
                    QuestionVersionOption.objects.bulk_create([
                        QuestionVersionOption(
                            version=version,
                            option_text=opt['text'],
                            order=opt_order,
                            is_correct=opt['is_correct'],
                            option_score=opt['option_score'],
                        )
                        for opt_order, opt in enumerate(item['options'], start=1)
                    ])
                QuestionStatusHistory.objects.create(
                    version=version,
                    from_status='',
                    to_status=target_status,
                    changed_by=user,
                    comment=f'Bulk imported from {upload_name} (row {item["row"]}).',
                )
                QuestionAuditLog.objects.create(
                    question=question,
                    version=version,
                    actor=user,
                    action=QuestionAuditLog.Action.IMPORTED,
                    details=f'Bulk imported from {upload_name} (row {item["row"]}) as {target_status}.',
                )
                created_version_ids.append(version.id)

    return {
        'total_rows': len(parsed_rows),
        'valid_rows': len(valid_payloads),
        'created_count': len(created_version_ids),
        'failed_count': len(errors),
        'workflow_status': target_status,
        'dry_run': dry_run,
        'created_version_ids': created_version_ids,
        'errors': errors,
    }
