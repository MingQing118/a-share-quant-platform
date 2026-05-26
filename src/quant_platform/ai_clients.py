from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AIProviderStatus:
    provider: str
    configured: bool
    purpose: str


def ai_status() -> dict:
    providers = [
        AIProviderStatus(
            provider="Claude / Anthropic",
            configured=bool(os.getenv("ANTHROPIC_API_KEY")),
            purpose="政策、公告、新闻情绪分析和第二意见",
        ),
        AIProviderStatus(
            provider="OpenAI",
            configured=bool(os.getenv("OPENAI_API_KEY")),
            purpose="政策、公告、新闻情绪分析和策略解释",
        ),
    ]
    return {
        "providers": [provider.__dict__ for provider in providers],
        "configured": any(provider.configured for provider in providers),
        "privacy_notice": "不要把券商账号、交易密码、身份证号或真实持仓明细发送给第三方模型。",
    }


def local_policy_summary(news_rows: list[dict]) -> dict:
    """Cheap local fallback until a paid model key is configured."""
    if not news_rows:
        return {
            "available": False,
            "summary": "暂无新闻或公告可分析。",
            "sentiment": "中性",
        }
    counts = {"偏利好": 0, "偏利空": 0, "中性": 0}
    for row in news_rows:
        sentiment = row.get("sentiment") or "中性"
        counts[sentiment] = counts.get(sentiment, 0) + 1
    sentiment = max(counts, key=counts.get)
    titles = [row.get("title", "") for row in news_rows[:3] if row.get("title")]
    return {
        "available": True,
        "summary": "；".join(titles) if titles else "新闻标题不足，暂用中性判断。",
        "sentiment": sentiment,
        "source": "本地关键词摘要",
    }

