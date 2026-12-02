import pytest

from app.core.config import Settings
from app.core.errors import ModelFormatError
from app.voice_ai import answer


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"reply":"辛苦了","expression":"relaxed"}', ("辛苦了", "relaxed")),
        ('{"reply":"辛苦了","expression":"unknown"}', ("辛苦了", None)),
        ('{"reply":[],"expression":"relaxed"}', None),
    ],
)
async def test_voice_ai_validates_reply_and_expression(monkeypatch, raw, expected):
    class Provider:
        async def complete(self, messages):
            assert messages[-1].role == "user"
            assert messages[-1].content == "我累了"
            return raw

        async def aclose(self):
            pass

    monkeypatch.setattr("app.voice_ai.OpenAIProvider", lambda settings: Provider())
    if expected is None:
        with pytest.raises(ModelFormatError):
            await answer(Settings(), "我累了")
    else:
        assert await answer(Settings(), "我累了") == expected
