from collections import Counter
import json
import os

from assetflow.core import InputError, Result


def render(result: Result, provider: str) -> tuple[str, str]:
    if provider == "template":
        return result.narrative, "template"

    if not os.getenv("ANTHROPIC_API_KEY") or not os.getenv("ASSETFLOW_CLAUDE_MODEL"):
        raise InputError("--llm claude에는 ANTHROPIC_API_KEY와 ASSETFLOW_CLAUDE_MODEL이 필요합니다.")
    try:
        from anthropic import Anthropic, APIError
    except ImportError as exc:
        raise InputError("Claude 사용 전 requirements-agent.txt의 의존성을 설치해 주세요.") from exc

    metrics = {name: value for name, value in result.metrics.items()
               if name.endswith(("_count", "_qty"))}
    context = {"metrics": metrics, "issue_types": dict(Counter(issue.code for issue in result.issues))}
    try:
        with Anthropic(timeout=20.0, max_retries=0) as client:
            message = client.messages.create(
                model=os.environ["ASSETFLOW_CLAUDE_MODEL"],
                max_tokens=450,
                system=(
                    "자산운용 업무의 내부 검토용 초안 문장을 작성한다. 제공된 집계와 검증 유형만 사용한다. "
                    "수치나 투자 판단을 추가하거나, 문서를 승인 또는 발송했다고 쓰지 않는다. "
                    "한국어 2~4문장으로 작성하고 검토자가 확인할 항목을 짚는다."
                ),
                messages=[{"role": "user", "content": result.purpose + "\n" + json.dumps(context)}],
            )
    except APIError as exc:
        raise InputError(f"Claude API 호출 실패 ({type(exc).__name__}). 연결·모델 설정을 확인해 주세요.") from exc
    text = "\n".join(block.text for block in message.content if block.type == "text").strip()
    if not text:
        raise InputError("Claude API 응답에 사용할 본문이 없습니다.")
    return result.narrative + "\n[Claude 보조 초안 | 담당자 확인용]\n" + text, "template+claude"
