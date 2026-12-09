"""실제 굿즈 사진으로 멀티모달 AI 모델(OpenAI / Gemini)의 정확도·비용·지연시간을 비교 측정하는 스크립트.

사용 예시:
  cd backend
  $env:OPENAI_API_KEY="sk-..."
  $env:GEMINI_API_KEY="AIza..."
  .\.venv\Scripts\python.exe scripts/benchmark_models.py --images-dir ./eval_images --models openai:gpt-6-luna gemini:gemini-3.5-flash-lite gemini:gemini-3.8-flash
"""

import argparse
import json
import os
import sys
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from statistics import mean

from PIL import Image, ImageOps

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.ai_analyzer import AIAnalyzer, AIAnalyzerError, GeminiAnalyzer, OpenAIAnalyzer

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def resize_to_1024_webp(image_path: Path) -> bytes:
    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="WEBP", quality=85)
        return buf.getvalue()


def build_analyzer(spec: str) -> tuple[str, AIAnalyzer]:
    provider, _, model_name = spec.partition(":")
    provider = provider.lower().strip()
    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY 환경변수가 필요합니다.")
        model = model_name or "gpt-6-luna"
        return f"openai:{model}", OpenAIAnalyzer(api_key=api_key, model_name=model)
    if provider == "gemini":
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY 환경변수가 필요합니다.")
        model = model_name or "gemini-3.5-flash-lite"
        return f"gemini:{model}", GeminiAnalyzer(api_key=api_key, model_name=model)
    raise ValueError(f"지원하지 않는 모델 스펙입니다: {spec}")


def main() -> None:
    parser = argparse.ArgumentParser(description="GEM 멀티모달 모델 비교 벤치마크")
    parser.add_argument("--images-dir", type=Path, required=True, help="테스트 굿즈 사진 폴더")
    parser.add_argument(
        "--labels",
        type=Path,
        default=None,
        help="선택: 파일명 -> 정답 category 매핑 JSON (예: {\"01.jpg\": \"KEYRING\"})",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=["openai:gpt-6-luna", "gemini:gemini-3.5-flash-lite"],
        help="비교할 provider:model 목록",
    )
    parser.add_argument("--output", type=Path, default=None, help="상세 JSON 결과 저장 경로")
    args = parser.parse_args()

    image_files = sorted(
        p for p in args.images_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    )
    if not image_files:
        raise SystemExit(f"이미지를 찾을 수 없습니다: {args.images_dir}")

    labels: dict[str, str] = {}
    if args.labels and args.labels.exists():
        labels = json.loads(args.labels.read_text(encoding="utf-8"))

    prepared = [(p.name, resize_to_1024_webp(p)) for p in image_files]
    analyzers = [build_analyzer(spec) for spec in args.models]

    all_results: dict[str, list[dict[str, object]]] = {}
    summary_rows: list[str] = []

    for label, analyzer in analyzers:
        rows: list[dict[str, object]] = []
        latencies: list[int] = []
        costs: list[Decimal] = []
        in_toks: list[int] = []
        out_toks: list[int] = []
        ok_count = 0
        correct_count = 0
        labeled_count = 0

        for filename, data in prepared:
            try:
                res = analyzer.analyze(data, "image/webp")
                ok_count += 1
                latencies.append(res.latency_ms)
                costs.append(res.estimated_cost_usd)
                in_toks.append(res.input_tokens)
                out_toks.append(res.output_tokens)
                expected = labels.get(filename)
                is_correct = None
                if expected:
                    labeled_count += 1
                    is_correct = res.output.category.value == expected
                    if is_correct:
                        correct_count += 1
                rows.append(
                    {
                        "file": filename,
                        "ok": True,
                        "category": res.output.category.value,
                        "expected": expected,
                        "correct": is_correct,
                        "suggested_name": res.output.suggested_name,
                        "needs_review": res.output.needs_review,
                        "tags": res.output.suggested_tags,
                        "latency_ms": res.latency_ms,
                        "input_tokens": res.input_tokens,
                        "output_tokens": res.output_tokens,
                        "cost_usd": str(res.estimated_cost_usd),
                    }
                )
            except AIAnalyzerError as err:
                rows.append({"file": filename, "ok": False, "error_code": err.code, "message": err.message})

        all_results[label] = rows
        acc_str = f"{correct_count}/{labeled_count} ({correct_count/labeled_count*100:.1f}%)" if labeled_count else "-"
        avg_lat = f"{mean(latencies):.0f}ms" if latencies else "-"
        avg_cost = f"${(sum(costs) / len(costs)):.6f}" if costs else "-"
        avg_tok = f"{mean(in_toks):.0f} / {mean(out_toks):.0f}" if in_toks else "-"
        summary_rows.append(
            f"| `{label}` | {ok_count}/{len(prepared)} | {acc_str} | {avg_lat} | {avg_tok} | {avg_cost} |"
        )

    print("\n### 모델 비교 요약")
    print("| 모델 | 스키마 성공 | 분류 정확도 | 평균 지연 | 평균 토큰(입력/출력) | 장당 평균 비용 |")
    print("|---|---|---|---|---|---|")
    for line in summary_rows:
        print(line)

    if args.output:
        args.output.write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n상세 결과 저장 완료: {args.output}")


if __name__ == "__main__":
    main()
