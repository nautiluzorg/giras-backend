import json
import os

from django.conf import settings
from django.utils import timezone
from pydantic import BaseModel, Field

from ...models import AIGenerationCandidate, AIGenerationRun
from ..ai_generation import import_candidate_as_draft, validate_generation_candidate
from .prompts import DEFAULT_PROMPT_TEMPLATE_VERSION, build_generation_prompt


class AIProviderError(RuntimeError):
    """Raised when calling or parsing an external AI provider fails."""


class AIProviderConfigurationError(AIProviderError):
    """Raised when AI provider credentials or configuration are missing."""


class GeneratedOptionSchema(BaseModel):
    option_text: str = Field(..., description='Teks pilihan jawaban yang unik tanpa prefix huruf A./B./dst.')
    is_correct: bool = Field(..., description='True jika opsi merupakan jawaban benar atau skor tertinggi.')
    option_score: float | None = Field(
        default=None,
        description='Bobot skor opsi khusus soal berbobot seperti TKP CPNS (1-5); isi null untuk soal biasa.',
    )


class GeneratedQuestionSchema(BaseModel):
    question_text: str = Field(..., description='Teks pertanyaan yang jelas dan tidak ambigu.')
    question_type: str = Field(..., description='Tipe soal sesuai enum aplikasi.')
    difficulty: str = Field(default='MEDIUM', description='Tingkat kesulitan soal.')
    language: str = Field(default='id', description='Kode bahasa singkat, misalnya id atau en.')
    explanation: str = Field(default='', description='Penjelasan singkat kunci jawaban atau pembobotan.')
    expected_answer_text: str = Field(
        default='',
        description='Kunci jawaban ringkas/angka eksak khusus tipe SHORT_ANSWER atau NUMERICAL.',
    )
    options: list[GeneratedOptionSchema] = Field(default_factory=list)


class GeneratedQuestionBatchSchema(BaseModel):
    questions: list[GeneratedQuestionSchema]


def _extract_structured_payload(response) -> dict:
    parsed = getattr(response, 'parsed', None)
    if parsed is not None:
        if isinstance(parsed, BaseModel):
            return parsed.model_dump()
        if isinstance(parsed, dict):
            return parsed

    raw_text = getattr(response, 'text', None)
    if not raw_text:
        raise AIProviderError('Response dari Gemini API kosong.')

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise AIProviderError(f'Response Gemini bukan JSON yang valid: {exc}') from exc

    if not isinstance(data, dict):
        raise AIProviderError('Format response JSON Gemini harus berupa object.')
    return data


def _build_default_client(api_key: str):
    from google import genai

    return genai.Client(api_key=api_key)


def _build_generation_config(system_prompt: str):
    from google.genai import types

    return types.GenerateContentConfig(
        system_instruction=system_prompt,
        response_mime_type='application/json',
        response_schema=GeneratedQuestionBatchSchema,
        temperature=0.4,
    )


def _resolve_api_key() -> str:
    api_key = getattr(settings, 'GEMINI_API_KEY', '') or os.getenv('GEMINI_API_KEY', '')
    if not api_key:
        raise AIProviderConfigurationError(
            'GEMINI_API_KEY belum dikonfigurasi pada environment backend.'
        )
    return api_key


def create_google_ai_generation_run(
    form_input: dict,
    *,
    created_by=None,
    model_name: str | None = None,
    prompt_template_version: str = DEFAULT_PROMPT_TEMPLATE_VERSION,
    require_api_key: bool = True,
) -> tuple[AIGenerationRun, str]:
    """Create a PENDING AIGenerationRun after validating config and building prompts."""
    if require_api_key:
        _resolve_api_key()

    resolved_model = (
        model_name
        or getattr(settings, 'GEMINI_MODEL', '')
        or os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')
    )
    system_prompt, user_prompt, resolved_template_version = build_generation_prompt(
        form_input,
        template_version=prompt_template_version,
    )
    request_payload = {
        'model': resolved_model,
        'prompt_template_version': resolved_template_version,
        'response_mime_type': 'application/json',
        'schema': 'GeneratedQuestionBatchSchema',
        'temperature': 0.4,
    }
    run = AIGenerationRun.objects.create(
        provider=AIGenerationRun.Provider.GOOGLE_AI_STUDIO,
        model_name=resolved_model,
        prompt_template_version=resolved_template_version,
        prompt_text=user_prompt,
        input_context=form_input,
        request_payload=request_payload,
        status=AIGenerationRun.Status.PENDING,
        created_by=created_by,
    )
    return run, system_prompt


def execute_google_ai_generation_run(
    run_id: int,
    *,
    system_prompt: str | None = None,
    auto_import: bool = True,
    client=None,
) -> AIGenerationRun:
    """Execute a previously created AIGenerationRun against Gemini API."""
    run = AIGenerationRun.objects.select_related('created_by').get(pk=run_id)
    run.status = AIGenerationRun.Status.RUNNING
    run.error_message = ''
    run.save(update_fields=['status', 'error_message'])

    try:
        active_client = client
        if active_client is None:
            active_client = _build_default_client(_resolve_api_key())

        resolved_system_prompt = system_prompt
        if resolved_system_prompt is None:
            resolved_system_prompt, _, _ = build_generation_prompt(
                run.input_context or {},
                template_version=run.prompt_template_version or DEFAULT_PROMPT_TEMPLATE_VERSION,
            )

        config = _build_generation_config(resolved_system_prompt)
        response = active_client.models.generate_content(
            model=run.model_name,
            contents=run.prompt_text,
            config=config,
        )
        payload = _extract_structured_payload(response)
        questions = payload.get('questions')
        if not isinstance(questions, list):
            raise AIProviderError('Payload Gemini tidak mengandung list "questions".')

        run.response_payload = payload
        run.provider_request_id = str(getattr(response, 'response_id', '') or '')[:200]
        run.candidate_count = len(questions)
        run.save(update_fields=['response_payload', 'provider_request_id', 'candidate_count'])

        for index, raw_question in enumerate(questions, start=1):
            candidate = AIGenerationCandidate.objects.create(
                generation_run=run,
                candidate_number=index,
                raw_payload=raw_question if isinstance(raw_question, dict) else {'raw': raw_question},
            )
            validate_generation_candidate(candidate)
            if auto_import and candidate.status == AIGenerationCandidate.Status.VALIDATED:
                import_candidate_as_draft(candidate, created_by=run.created_by)

        run.status = AIGenerationRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=['status', 'completed_at'])
    except Exception as exc:
        run.status = AIGenerationRun.Status.FAILED
        run.error_message = str(exc)
        run.completed_at = timezone.now()
        run.save(update_fields=['status', 'error_message', 'completed_at'])
        if isinstance(exc, AIProviderError):
            raise
        raise AIProviderError(f'Gagal menghasilkan soal dari Gemini API: {exc}') from exc

    return run


def run_google_ai_generation(
    form_input: dict,
    *,
    created_by=None,
    model_name: str | None = None,
    prompt_template_version: str = DEFAULT_PROMPT_TEMPLATE_VERSION,
    auto_import: bool = True,
    client=None,
) -> AIGenerationRun:
    """Create and synchronously execute a tracked Gemini structured-output batch."""
    run, system_prompt = create_google_ai_generation_run(
        form_input,
        created_by=created_by,
        model_name=model_name,
        prompt_template_version=prompt_template_version,
        require_api_key=client is None,
    )
    return execute_google_ai_generation_run(
        run.pk,
        system_prompt=system_prompt,
        auto_import=auto_import,
        client=client,
    )
