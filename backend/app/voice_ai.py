"""One-turn terminal reply with a validated device expression."""
import json

from app.adapters.llm.openai import OpenAIProvider
from app.core.config import Settings
from app.core.errors import ModelFormatError
from app.domain.models import ChatMessage
from app.voice_gateway import EXPRESSIONS

LABELS = {row["command"]: row["label"] for row in EXPRESSIONS}
PROMPT = (
    "你是桌面伙伴 NOMI。用中文简短回答。只返回 JSON 对象，包含 reply（中文回复）和 "
    "expression（下列英文表情 ID 之一，或 null）。不能执行工具。可选表情："
    + "、".join(f"{key}={label}" for key, label in LABELS.items())
)


async def answer(settings: Settings, text: str) -> tuple[str, str | None]:
    provider = OpenAIProvider(settings)
    try:
        raw = await provider.complete([ChatMessage("system", PROMPT), ChatMessage("user", text[:500])])
    finally:
        await provider.aclose()
    try:
        data = json.loads(raw)
        raw_reply = data["reply"]
        expression = data["expression"]
        if not isinstance(raw_reply, str):
            raise ValueError
        reply = "".join(char for char in raw_reply if char.isprintable()).strip()
        if not reply:
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise ModelFormatError() from exc
    if not isinstance(expression, str) or expression not in LABELS:
        expression = None
    return reply[:300], expression
