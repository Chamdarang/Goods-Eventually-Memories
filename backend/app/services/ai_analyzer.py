import base64
import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.config import settings
from app.models.enums import AICategory
from app.schemas.analysis import AIAnalysisOutput, AIFeatures

PROMPT_VERSION = "v2"

SYSTEM_PROMPT_V1 = """너는 키링, 마그넷, 뱃지, 오마모리 같은 실물 굿즈 사진을 분석해 컬렉션 등록 초안을 제안하는 도우미다.
반드시 아래 원칙을 지켜 JSON으로만 응답하라.

1. category는 다음 9개 중 하나만 선택한다:
   - KEYRING: 고리, 체인, 스트랩, 키링 부품이 사진에 보일 때
   - MAGNET: 뒷면 자석이나 냉장고 마그넷 형태가 명확할 때
   - BADGE: 핀뱃지, 캔뱃지 형태일 때
   - PAPER_GOODS: 스티커, 엽서, 포토카드 등 평면 인쇄물일 때
   - FIGURE: 입체 피규어, 가챠 소품, 아크릴 스탠드일 때
   - PLUSH: 봉제 인형, 마스코트일 때
   - OMAMORI: 신사·사찰 부적(오마모리) 형태일 때
   - OTHER: 굿즈는 맞지만 위 분류에 해당하지 않을 때
   - NEEDS_REVIEW: 고리나 자석 부분이 보이지 않아 키링/마그넷 등을 확정할 수 없거나, 사진이 흐리거나, 굿즈가 명확하지 않을 때

2. 캐릭터·IP·작품·장소 식별 및 이름 제안 규칙:
   - 사진 속 캐릭터, 애니메이션/게임/만화 IP, 브랜드, 랜드마크, 신사·사찰(예: 피카츄, 헬로키티, 치이카와, 쿠로미, 포켓몬, 산리오, 지브리, 기요미즈데라, 도쿄타워 등)을 알아볼 수 있다면 절대 "노란 캐릭터", "고양이 인형"처럼 뭉뚱그려 쓰지 말고, 실제 고유명사를 한국어 표기로 suggested_name과 suggested_tags에 적극 반영하라.
   - 예: 피카츄가 그려진 아크릴 키링 → suggested_name: "피카츄 아크릴 키링", suggested_tags: ["피카츄", "포켓몬", "아크릴"]
   - 사진 속 텍스트(일본어·영어·한국어 간판/로고/신사명/지역명)도 적극 읽어 이름과 태그에 활용하라.
   - 단, 정말로 식별할 수 없는 오리지널/무명 캐릭터이거나 흐려서 알 수 없는 경우에만 눈에 보이는 색상·재질·모양으로 자연스러운 suggested_name(50자 이내)을 제안하고, 존재하지 않는 한정판 정보나 근거 없는 브랜드는 지어내지 마라.
   - features.visible_text에는 사진에서 실제로 읽히는 글자만 넣어라.

3. 확인 필요 규칙:
   - category가 NEEDS_REVIEW이거나 confidence가 LOW이면 반드시 needs_review를 true로 설정하고, review_reason에 사용자가 무엇을 확인하면 되는지 한국어 한 문장으로 적어라.
   - category_candidates에는 유력한 후보 0~2개를 넣어라.
   - suggested_tags에는 필터링에 유용한 짧은 한국어/원문 키워드(캐릭터명, 작품명, 지역명, 재질 등) 0~5개를 넣어라.
"""

USER_PROMPT_V1 = "이 굿즈 사진을 분석해서 지정된 JSON 스키마로 제안 결과를 반환해 주세요."

# 1M 토큰당 (입력 USD, 출력 USD) 단가표 (2026-12 기준 추정치)
MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gpt-6-luna": (Decimal("0.10"), Decimal("0.50")),
    "gpt-6.1-terra": (Decimal("1.00"), Decimal("5.00")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.8-flash": (Decimal("0.75"), Decimal("3.75")),
}


def estimate_cost_usd(model_name: str, input_tokens: int, output_tokens: int) -> Decimal:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model_name, (Decimal("0"), Decimal("0")))
    cost = (Decimal(input_tokens) * in_price + Decimal(output_tokens) * out_price) / Decimal("1000000")
    return cost.quantize(Decimal("0.000001"))


def _strict_json_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": [c.value for c in AICategory]},
            "category_candidates": {
                "type": "array",
                "items": {"type": "string", "enum": [c.value for c in AICategory]},
                "maxItems": 2,
            },
            "suggested_name": {"type": "string", "minLength": 1, "maxLength": 50},
            "features": {
                "type": "object",
                "properties": {
                    "colors": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                    "materials": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                    "motif": {"type": "string"},
                    "visible_text": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                },
                "required": ["colors", "materials", "motif", "visible_text"],
                "additionalProperties": False,
            },
            "suggested_tags": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
            "confidence": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"]},
            "needs_review": {"type": "boolean"},
            "review_reason": {"type": ["string", "null"]},
        },
        "required": [
            "category",
            "category_candidates",
            "suggested_name",
            "features",
            "suggested_tags",
            "confidence",
            "needs_review",
            "review_reason",
        ],
        "additionalProperties": False,
    }


def _gemini_json_schema() -> dict[str, Any]:
    return {
        "type": "OBJECT",
        "properties": {
            "category": {"type": "STRING", "enum": [c.value for c in AICategory]},
            "category_candidates": {
                "type": "ARRAY",
                "items": {"type": "STRING", "enum": [c.value for c in AICategory]},
            },
            "suggested_name": {"type": "STRING"},
            "features": {
                "type": "OBJECT",
                "properties": {
                    "colors": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "materials": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "motif": {"type": "STRING"},
                    "visible_text": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["colors", "materials", "motif", "visible_text"],
            },
            "suggested_tags": {"type": "ARRAY", "items": {"type": "STRING"}},
            "confidence": {"type": "STRING", "enum": ["HIGH", "MEDIUM", "LOW"]},
            "needs_review": {"type": "BOOLEAN"},
            "review_reason": {"type": "STRING", "nullable": True},
        },
        "required": [
            "category",
            "category_candidates",
            "suggested_name",
            "features",
            "suggested_tags",
            "confidence",
            "needs_review",
            "review_reason",
        ],
    }


class AIAnalyzerError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        retryable: bool,
        *,
        model_name: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        estimated_cost_usd: Decimal = Decimal("0"),
        latency_ms: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        self.model_name = model_name
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.estimated_cost_usd = estimated_cost_usd
        self.latency_ms = latency_ms
        super().__init__(message)


@dataclass(frozen=True)
class AIAnalyzerResult:
    output: AIAnalysisOutput
    model_name: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: Decimal
    latency_ms: int


class AIAnalyzer(ABC):
    @abstractmethod
    def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
        raise NotImplementedError


class MockAIAnalyzer(AIAnalyzer):
    """Step 2-A 파이프라인 검증 및 자동화 테스트용 Mock 멀티모달 분석기."""

    def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
        _ = (image_bytes, mime_type)
        output = AIAnalysisOutput(
            category=AICategory.KEYRING,
            category_candidates=[AICategory.KEYRING, AICategory.MAGNET],
            suggested_name="파란 모자를 쓴 고양이 아크릴 키링",
            features=AIFeatures(
                colors=["파란색", "흰색"],
                materials=["아크릴"],
                motif="모자를 쓴 고양이",
                visible_text=["OSAKA"],
            ),
            suggested_tags=["고양이", "아크릴", "파란색", "osaka"],
            confidence="HIGH",
            needs_review=False,
            review_reason=None,
        )
        return AIAnalyzerResult(
            output=output,
            model_name=settings.ai_model_name or "mock-multimodal-v1",
            prompt_version="v1-mock",
            input_tokens=420,
            output_tokens=115,
            estimated_cost_usd=Decimal("0.000250"),
            latency_ms=120,
        )


def _map_http_status_error(status_code: int) -> AIAnalyzerError:
    if status_code == 429:
        return AIAnalyzerError(
            code="AI_RATE_LIMIT",
            message="AI 서비스 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.",
            retryable=True,
        )
    if status_code >= 500 or status_code == 408:
        return AIAnalyzerError(
            code="AI_UPSTREAM_ERROR",
            message="AI 서비스에 일시적인 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
            retryable=True,
        )
    return AIAnalyzerError(
        code="INVALID_IMAGE",
        message="이미지 분석 요청을 처리할 수 없습니다. 다른 사진으로 다시 시도해 주세요.",
        retryable=False,
    )


def _parse_structured_output(raw_text: str) -> AIAnalysisOutput:
    try:
        data = json.loads(raw_text)
        return AIAnalysisOutput.model_validate(data)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise AIAnalyzerError(
            code="AI_UPSTREAM_ERROR",
            message="AI 분석 응답을 해석하지 못했습니다. 다시 시도해 주세요.",
            retryable=True,
        ) from exc


class OpenAIAnalyzer(AIAnalyzer):
    """OpenAI Chat Completions Structured Output 멀티모달 어댑터 (예: gpt-6-luna)."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "gpt-6-luna",
        *,
        timeout_seconds: float = 35.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("OPENAI API key is required")
        self._api_key = api_key
        self._model_name = model_name
        self._timeout = timeout_seconds
        self._http_client = http_client

    def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": self._model_name,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT_V1},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": USER_PROMPT_V1},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{b64}"},
                        },
                    ],
                },
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "goods_analysis",
                    "strict": True,
                    "schema": _strict_json_schema(),
                },
            },
        }

        started = time.perf_counter()
        client = self._http_client or httpx.Client(timeout=self._timeout)
        should_close = self._http_client is None
        try:
            response = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise AIAnalyzerError(
                code="AI_TIMEOUT",
                message="AI 분석 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AIAnalyzerError(
                code="AI_UPSTREAM_ERROR",
                message="AI 서비스 연결 중 일시적인 오류가 발생했습니다.",
                retryable=True,
            ) from exc
        finally:
            if should_close:
                client.close()

        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            raise _map_http_status_error(response.status_code)

        body = response.json()
        choices = body.get("choices") or []
        if not choices:
            raise AIAnalyzerError("AI_UPSTREAM_ERROR", "AI 응답이 비어 있습니다.", retryable=True)

        message = choices[0].get("message") or {}
        if message.get("refusal"):
            raise AIAnalyzerError(
                code="CONTENT_POLICY_BLOCKED",
                message="정책상 분석할 수 없는 이미지입니다. 다른 사진으로 촬영해 주세요.",
                retryable=False,
            )

        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise AIAnalyzerError("AI_UPSTREAM_ERROR", "AI 응답 본문이 비어 있습니다.", retryable=True)

        usage = body.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        cost_usd = estimate_cost_usd(self._model_name, input_tokens, output_tokens)
        try:
            output = _parse_structured_output(content)
        except AIAnalyzerError as err:
            raise AIAnalyzerError(
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                model_name=self._model_name,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_cost_usd=cost_usd,
                latency_ms=latency_ms,
            ) from err
        return AIAnalyzerResult(
            output=output,
            model_name=self._model_name,
            prompt_version=PROMPT_VERSION,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost_usd,
            latency_ms=latency_ms,
        )


class GeminiAnalyzer(AIAnalyzer):
    """Google Gemini generateContent Structured Output 멀티모달 어댑터 (예: gemini-3.5-flash-lite)."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-3.5-flash-lite",
        *,
        timeout_seconds: float = 35.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("GEMINI API key is required")
        self._api_key = api_key
        self._model_name = model_name
        self._timeout = timeout_seconds
        self._http_client = http_client

    def analyze(self, image_bytes: bytes, mime_type: str) -> AIAnalyzerResult:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT_V1}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": USER_PROMPT_V1},
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": _gemini_json_schema(),
                "temperature": 0.2,
            },
        }
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self._model_name}:generateContent"

        started = time.perf_counter()
        client = self._http_client or httpx.Client(timeout=self._timeout)
        should_close = self._http_client is None
        try:
            response = client.post(
                url,
                params={"key": self._api_key},
                headers={"Content-Type": "application/json"},
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise AIAnalyzerError(
                code="AI_TIMEOUT",
                message="AI 분석 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise AIAnalyzerError(
                code="AI_UPSTREAM_ERROR",
                message="AI 서비스 연결 중 일시적인 오류가 발생했습니다.",
                retryable=True,
            ) from exc
        finally:
            if should_close:
                client.close()

        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            raise _map_http_status_error(response.status_code)

        body = response.json()
        prompt_feedback = body.get("promptFeedback") or {}
        if prompt_feedback.get("blockReason"):
            raise AIAnalyzerError(
                code="CONTENT_POLICY_BLOCKED",
                message="정책상 분석할 수 없는 이미지입니다. 다른 사진으로 촬영해 주세요.",
                retryable=False,
            )

        candidates = body.get("candidates") or []
        if not candidates:
            raise AIAnalyzerError("AI_UPSTREAM_ERROR", "AI 응답 후보가 비어 있습니다.", retryable=True)

        candidate = candidates[0]
        if candidate.get("finishReason") == "SAFETY":
            raise AIAnalyzerError(
                code="CONTENT_POLICY_BLOCKED",
                message="정책상 분석할 수 없는 이미지입니다. 다른 사진으로 촬영해 주세요.",
                retryable=False,
            )

        parts = (candidate.get("content") or {}).get("parts") or []
        raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        if not raw_text:
            raise AIAnalyzerError("AI_UPSTREAM_ERROR", "AI 응답 본문이 비어 있습니다.", retryable=True)

        usage = body.get("usageMetadata") or {}
        input_tokens = int(usage.get("promptTokenCount") or 0)
        output_tokens = int(usage.get("candidatesTokenCount") or 0)
        cost_usd = estimate_cost_usd(self._model_name, input_tokens, output_tokens)
        try:
            output = _parse_structured_output(raw_text)
        except AIAnalyzerError as err:
            raise AIAnalyzerError(
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                model_name=self._model_name,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_cost_usd=cost_usd,
                latency_ms=latency_ms,
            ) from err
        return AIAnalyzerResult(
            output=output,
            model_name=self._model_name,
            prompt_version=PROMPT_VERSION,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost_usd=cost_usd,
            latency_ms=latency_ms,
        )


_mock_analyzer = MockAIAnalyzer()


def get_ai_analyzer() -> AIAnalyzer:
    provider = settings.ai_provider.lower().strip()
    if provider == "openai":
        return OpenAIAnalyzer(
            api_key=settings.ai_api_key,
            model_name=settings.ai_model_name or "gpt-6-luna",
        )
    if provider == "gemini":
        return GeminiAnalyzer(
            api_key=settings.ai_api_key,
            model_name=settings.ai_model_name or "gemini-3.5-flash-lite",
        )
    return _mock_analyzer
