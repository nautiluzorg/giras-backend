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
    Question,
    QuestionVersion,
    QuestionVersionOption,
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
) -> dict:
    if auto_publish and not user_has_any_role(user, {ROLE_REVIEWER, ROLE_ADMIN}):
        raise PermissionDenied(
            'Hanya Reviewer atau Admin yang dapat menggunakan opsi auto_publish saat import.'
        )

    parsed_rows = _read_rows_from_upload(uploaded_file)
    if not parsed_rows:
        raise ValidationError({'file': 'Tidak ada baris soal yang ditemukan dalam file.'})

    categories_by_code = {
        cat.code.upper(): cat for cat in AssessmentCategory.objects.filter(is_active=True)
    }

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
                    f'difficulty "{difficulty}" tidak dikenal. Pilihan: EASY, MEDIUM, HARD.'
                )

            category = None
            category_code = row.get('category_code', '').upper()
            if category_code:
                category = categories_by_code.get(category_code)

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
                'question_text': question_text,
                'question_type': qtype,
                'difficulty': difficulty,
                'category': category,
                'explanation': explanation,
                'expected_answer_text': expected_answer_text,
                'numerical_tolerance': numerical_tolerance,
                'options': options,
            })
        except ValueError as exc:
            errors.append({'row': row_num, 'message': str(exc)})

    created_version_ids: list[int] = []
    if not dry_run and valid_payloads:
        with transaction.atomic():
            for idx, item in enumerate(valid_payloads, start=1):
                question = Question.objects.create(
                    exam=None,
                    question_text=item['question_text'],
                    order=idx,
                    question_type=item['question_type'],
                    difficulty=item['difficulty'],
                    explanation=item['explanation'],
                    category=item['category'],
                    author=user,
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
                    category=item['category'],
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
