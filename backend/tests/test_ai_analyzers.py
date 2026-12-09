import json
from decimal import Decimal

import httpx
import pytest

from app.models.enums import AICategory
from app.services.ai_analyzer import AIAnalyzerError, GeminiAnalyzer, OpenAIAnalyzer

SAMPLE_AI_JSON = {
    "category": "NEEDS_REVIEW",
    "category_candidates": ["KEYRING", "MAGNET"],
    "suggested_name": "파란 모자 고양이 아크릴 굿즈",
    "features": {
        "colors": ["파란색", "흰색"],
        "materials": ["아크릴"],
        "motif": "모자를 쓴 고양이",
        "visible_text": ["OSAKA"],
    },
    "suggested_tags": ["고양이", "아크릴", "OSAKA"],
    "confidence": "LOW",
    "needs_review": False,  # Validator가 True로 강제 보정해야 함
    "review_reason": "",
}


def test_openai_analyzer_parses_structured_output_and_estimates_cost() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    analyzer = OpenAIAnalyzer(api_key="test-key", model_name="gpt-6-luna", http_client=client)
    res = analyzer.analyze(b"fake-bytes", "image/webp")

    assert res.model_name == "gpt-6-luna"
    assert res.output.category == AICategory.NEEDS_REVIEW
    assert res.output.needs_review is True
    assert bool(res.output.review_reason)
    assert res.input_tokens == 1000
    assert res.output_tokens == 200
    # 1000 * 0.10 / 1M + 200 * 0.50 / 1M = 0.000200
    assert res.estimated_cost_usd == Decimal("0.000200")


def test_openai_analyzer_maps_rate_limit_and_refusal() -> None:
    rate_limit_client = httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(429, json={"error": "rate_limit"}))
    )
    analyzer = OpenAIAnalyzer(api_key="test-key", http_client=rate_limit_client)
    with pytest.raises(AIAnalyzerError) as exc_info:
        analyzer.analyze(b"img", "image/webp")
    assert exc_info.value.code == "AI_RATE_LIMIT"
    assert exc_info.value.retryable is True

    refusal_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"choices": [{"message": {"refusal": "policy"}}]})
        )
    )
    analyzer2 = OpenAIAnalyzer(api_key="test-key", http_client=refusal_client)
    with pytest.raises(AIAnalyzerError) as exc_info2:
        analyzer2.analyze(b"img", "image/webp")
    assert exc_info2.value.code == "CONTENT_POLICY_BLOCKED"
    assert exc_info2.value.retryable is False


def test_gemini_analyzer_parses_structured_output_and_safety_block() -> None:
    def ok_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}]
                        },
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 100},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(ok_handler))
    analyzer = GeminiAnalyzer(
        api_key="test-key", model_name="gemini-3.5-flash-lite", http_client=client
    )
    res = analyzer.analyze(b"fake-bytes", "image/webp")

    assert res.model_name == "gemini-3.5-flash-lite"
    assert res.output.needs_review is True
    assert res.input_tokens == 500
    assert res.output_tokens == 100
    # 500 * 0.30 / 1M + 100 * 2.50 / 1M = 0.000400
    assert res.estimated_cost_usd == Decimal("0.000400")

    safety_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]})
        )
    )
    analyzer2 = GeminiAnalyzer(api_key="test-key", http_client=safety_client)
    with pytest.raises(AIAnalyzerError) as exc_info:
        analyzer2.analyze(b"img", "image/webp")
    assert exc_info.value.code == "CONTENT_POLICY_BLOCKED"
    assert exc_info.value.retryable is False
