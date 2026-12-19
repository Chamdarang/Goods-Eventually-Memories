import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest

from app.models.enums import AICategory
from app.services.ai_analyzer import AIAnalyzerError, GeminiAnalyzer, OpenAIAnalyzer
from app.services.rate_limit import (
    consume_openai_web_search_monthly_quota,
    consume_vision_monthly_quota,
    get_openai_web_search_monthly_quota,
    get_redis_client,
    get_vision_monthly_quota,
)
from app.services.vision_web_search import (
    GoogleVisionWebDetector,
    WebSearchEnricher,
    WebSearchHints,
)

SAMPLE_AI_JSON = {
    "category": "NEEDS_REVIEW",
    "category_candidates": ["KEYRING", "MAGNET"],
    "suggested_name": "파란 모자 고양이 아크릴 굿즈",
    "suggested_place": "오사카",
    "subject_bbox": [200, 150, 800, 850],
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
    assert res.output.suggested_place == "오사카"
    assert res.output.subject_bbox == [200, 150, 800, 850]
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


def test_google_vision_web_detector_parses_hints_and_strips_html() -> None:
    captured_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(
            200,
            json={
                "responses": [
                    {
                        "webDetection": {
                            "bestGuessLabels": [
                                {"label": "bandai hobby center id keyring"},
                                {"label": "Bandai Hobby Center ID Keyring"},  # 중복 제거
                            ],
                            "webEntities": [
                                {"description": "Low Score Noise", "score": 0.2},
                                {"description": "Bandai Hobby Center", "score": 0.94},
                                {"description": "Gunpla", "score": 0.61},
                                {"description": "bandai hobby center", "score": 0.55},  # 중복 제거
                            ],
                            "pagesWithMatchingImages": [
                                {
                                    "url": "https://example.com/1",
                                    "pageTitle": "<b>バンダイ</b>ホビーセンター &lt;1/144&gt; &amp; デザイナーIDキーホルダー",
                                }
                            ],
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    detector = GoogleVisionWebDetector(
        api_key="vision-secret-key",
        monthly_limit=950,
        http_client=client,
        quota_consumer=lambda limit: (True, 1, limit),
    )

    hints = detector.detect(b"img-bytes")
    assert hints is not None
    assert captured_headers.get("x-goog-api-key") == "vision-secret-key"
    assert hints.best_guess_labels == ("bandai hobby center id keyring",)
    assert hints.web_entities == ("Bandai Hobby Center", "Gunpla")
    assert hints.matching_page_titles == ("バンダイ ホビーセンター <1/144> & デザイナーIDキーホルダー",)

    prompt_block = hints.to_prompt_context()
    assert "Bandai Hobby Center" in prompt_block
    assert "<b>" not in prompt_block
    assert "デザイナーIDキーホルダー" in prompt_block


def test_google_vision_web_detector_enforces_hard_cap_and_fail_closed() -> None:
    called = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(200, json={"responses": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))

    # 1) 월간 무료 한도 도달 → HTTP 요청 0회
    capped = GoogleVisionWebDetector(
        api_key="vision-key",
        monthly_limit=950,
        http_client=client,
        quota_consumer=lambda limit: (False, limit, limit),
    )
    assert capped.detect(b"img") is None
    assert called == 0

    # 2) Redis 장애(Fail-Closed, used=-1) → HTTP 요청 0회
    redis_down = GoogleVisionWebDetector(
        api_key="vision-key",
        monthly_limit=950,
        http_client=client,
        quota_consumer=lambda limit: (False, -1, limit),
    )
    assert redis_down.detect(b"img") is None
    assert called == 0

    # 3) Vision API 500 오류 → 예외 전파 없이 None 폴백
    err_client = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(500)))
    err_detector = GoogleVisionWebDetector(
        api_key="vision-key",
        monthly_limit=950,
        http_client=err_client,
        quota_consumer=lambda limit: (True, 2, limit),
    )
    assert err_detector.detect(b"img") is None


def test_llm_analyzers_inject_web_hints_and_fallback_cleanly() -> None:
    class StubEnricher(WebSearchEnricher):
        def detect(self, image_bytes: bytes) -> WebSearchHints | None:
            _ = image_bytes
            return WebSearchHints(
                best_guess_labels=("bandai hobby center keyring",),
                web_entities=("Bandai Hobby Center",),
                matching_page_titles=("반다이 하비센터 디자이너 ID 키링",),
            )

    class BrokenEnricher(WebSearchEnricher):
        def detect(self, image_bytes: bytes) -> WebSearchHints | None:
            _ = image_bytes
            raise RuntimeError("unexpected enricher bug")

    seen_openai_prompt = ""

    def openai_handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_openai_prompt
        body = json.loads(request.content.decode("utf-8"))
        seen_openai_prompt = body["messages"][1]["content"][0]["text"]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    openai_client = httpx.Client(transport=httpx.MockTransport(openai_handler))
    openai_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=openai_client,
        web_enricher=StubEnricher(),
    )
    res_openai = openai_analyzer.analyze(b"img", "image/webp")
    assert res_openai.prompt_version == "v2+vision"
    assert "반다이 하비센터 디자이너 ID 키링" in seen_openai_prompt

    # Enricher에서 예기치 않은 예외가 나도 LLM 단독 분석으로 정상 폴백
    fallback_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=openai_client,
        web_enricher=BrokenEnricher(),
    )
    res_fallback = fallback_analyzer.analyze(b"img", "image/webp")
    assert res_fallback.prompt_version == "v2"
    assert "역이미지 검색 참고 힌트" not in seen_openai_prompt

    # Gemini도 동일하게 힌트 주입
    seen_gemini_prompt = ""

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_gemini_prompt
        body = json.loads(request.content.decode("utf-8"))
        seen_gemini_prompt = body["contents"][0]["parts"][0]["text"]
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 50},
            },
        )

    gemini_client = httpx.Client(transport=httpx.MockTransport(gemini_handler))
    gemini_analyzer = GeminiAnalyzer(
        api_key="test-key",
        model_name="gemini-3.5-flash-lite",
        http_client=gemini_client,
        web_enricher=StubEnricher(),
    )
    res_gemini = gemini_analyzer.analyze(b"img", "image/webp")
    assert res_gemini.prompt_version == "v2+vision"
    assert "Bandai Hobby Center" in seen_gemini_prompt


def test_vision_monthly_quota_redis_hard_cap() -> None:
    test_now = datetime(2099, 1, 15, 12, 0, tzinfo=timezone.utc)
    redis_key = "quota:google_vision:monthly:2099-01"
    redis_client = get_redis_client()
    redis_client.delete(redis_key)
    try:
        assert consume_vision_monthly_quota(limit=2, now=test_now) == (True, 1, 2)
        assert consume_vision_monthly_quota(limit=2, now=test_now) == (True, 2, 2)
        # 3번째 호출은 한도 초과로 차단되고 카운터도 증가하지 않아야 함
        assert consume_vision_monthly_quota(limit=2, now=test_now) == (False, 2, 2)

        status = get_vision_monthly_quota(limit=2, now=test_now)
        assert status is not None
        assert status["month"] == "2099-01"
        assert status["monthly_limit"] == 2
        assert status["monthly_used"] == 2
        assert status["monthly_remaining"] == 0
    finally:
        redis_client.delete(redis_key)
        redis_client.close()


def test_openai_responses_web_search_and_fallback() -> None:
    called_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_urls.append(str(request.url))
        body = json.loads(request.content.decode("utf-8"))
        if str(request.url).endswith("/v1/responses"):
            assert body["tools"] == [{"type": "web_search"}]
            assert body["max_tool_calls"] == 2
            assert body["text"]["format"]["type"] == "json_schema"
            assert body["text"]["format"]["strict"] is True
            return httpx.Response(
                200,
                json={
                    "output": [
                        {"type": "web_search_call", "id": "ws_1", "status": "completed"},
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            **SAMPLE_AI_JSON,
                                            "suggested_name": "반다이 하비센터 디자이너 ID 키링",
                                            "suggested_place": "시즈오카 반다이 하비센터 BHCPDII 뮤지엄",
                                        },
                                        ensure_ascii=False,
                                    ),
                                }
                            ],
                        },
                    ],
                    "usage": {"input_tokens": 1000, "output_tokens": 200},
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=client,
        web_search_enabled=True,
        web_search_monthly_limit=200,
        web_search_quota_consumer=lambda limit: (True, 1, limit),
    )
    res = analyzer.analyze(b"img", "image/webp")
    assert called_urls == ["https://api.openai.com/v1/responses"]
    assert res.prompt_version == "v2+web"
    assert res.output.suggested_place == "시즈오카 반다이 하비센터 BHCPDII 뮤지엄"
    # 토큰 비용 0.000200 + web_search 1회 0.010000 = 0.010200
    assert res.estimated_cost_usd == Decimal("0.010200")

    # 한도 초과 시 /v1/chat/completions로 자동 폴백
    called_urls.clear()
    capped_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=client,
        web_search_enabled=True,
        web_search_monthly_limit=200,
        web_search_quota_consumer=lambda limit: (False, limit, limit),
    )
    res_capped = capped_analyzer.analyze(b"img", "image/webp")
    assert called_urls == ["https://api.openai.com/v1/chat/completions"]
    assert res_capped.prompt_version == "v2"

    # Responses API 400 미지원 시 /v1/chat/completions로 안전 폴백
    fallback_urls: list[str] = []

    def fallback_handler(request: httpx.Request) -> httpx.Response:
        fallback_urls.append(str(request.url))
        if str(request.url).endswith("/v1/responses"):
            return httpx.Response(400, json={"error": {"message": "unsupported"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 100},
            },
        )

    fb_client = httpx.Client(transport=httpx.MockTransport(fallback_handler))
    fb_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=fb_client,
        web_search_enabled=True,
        web_search_monthly_limit=200,
        web_search_quota_consumer=lambda limit: (True, 2, limit),
    )
    res_fb = fb_analyzer.analyze(b"img", "image/webp")
    assert fallback_urls == [
        "https://api.openai.com/v1/responses",
        "https://api.openai.com/v1/chat/completions",
    ]
    assert res_fb.prompt_version == "v2"

    # 다중 web_search_call(2회) 시 추가 호출 수(1회)가 카운터에 반영되어야 함
    extra_recorded: list[int] = []
    multi_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "output": [
                        {"type": "web_search_call", "id": "ws_1", "status": "completed"},
                        {"type": "web_search_call", "id": "ws_2", "status": "completed"},
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {"type": "output_text", "text": json.dumps(SAMPLE_AI_JSON, ensure_ascii=False)}
                            ],
                        },
                    ],
                    "usage": {"input_tokens": 1000, "output_tokens": 200},
                },
            )
        )
    )
    multi_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=multi_client,
        web_search_enabled=True,
        web_search_monthly_limit=200,
        web_search_quota_consumer=lambda limit: (True, 1, limit),
        web_search_extra_recorder=lambda extra: extra_recorded.append(extra),
    )
    res_multi = multi_analyzer.analyze(b"img", "image/webp")
    assert extra_recorded == [1]
    assert res_multi.estimated_cost_usd == Decimal("0.020200")

    # Responses API content_filter 차단 시 비재시도 CONTENT_POLICY_BLOCKED 반환
    filter_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "status": "incomplete",
                    "incomplete_details": {"reason": "content_filter"},
                    "output": [],
                },
            )
        )
    )
    filter_analyzer = OpenAIAnalyzer(
        api_key="test-key",
        model_name="gpt-6-luna",
        http_client=filter_client,
        web_search_enabled=True,
        web_search_monthly_limit=200,
        web_search_quota_consumer=lambda limit: (True, 1, limit),
    )
    with pytest.raises(AIAnalyzerError) as exc_filter:
        filter_analyzer.analyze(b"img", "image/webp")
    assert exc_filter.value.code == "CONTENT_POLICY_BLOCKED"
    assert exc_filter.value.retryable is False


def test_openai_web_search_monthly_quota_redis_hard_cap() -> None:
    test_now = datetime(2099, 2, 10, 12, 0, tzinfo=timezone.utc)
    redis_key = "quota:openai_web_search:monthly:2099-02"
    redis_client = get_redis_client()
    redis_client.delete(redis_key)
    try:
        assert consume_openai_web_search_monthly_quota(limit=1, now=test_now) == (True, 1, 1)
        assert consume_openai_web_search_monthly_quota(limit=1, now=test_now) == (False, 1, 1)

        status = get_openai_web_search_monthly_quota(limit=1, now=test_now)
        assert status is not None
        assert status["month"] == "2099-02"
        assert status["monthly_used"] == 1
        assert status["monthly_remaining"] == 0
    finally:
        redis_client.delete(redis_key)
        redis_client.close()
