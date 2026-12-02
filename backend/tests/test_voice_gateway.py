import io
import wave
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.voice_gateway import action_for, app


def test_rules():
    assert action_for("你好，小米同学，开心一点。") == "happy"
    assert action_for("小米同学") is None
    assert action_for("不要开心一点") is None


def test_authenticated_pcm_to_transcript(monkeypatch):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)
    monkeypatch.setenv("NOMI_ASR_API_KEY", "fixture-key")
    request_headers = {"Authorization": "Bearer " + token,
                       "Content-Type": "application/octet-stream"}
    pcm = bytes(3200)
    client = TestClient(app)
    assert client.post("/device/voice", content=pcm).status_code == 401
    assert client.post("/device/voice", headers=request_headers,
                       content=bytes(128001)).status_code == 413
    original = httpx.AsyncClient

    def provider(request):
        assert request.headers["authorization"] == "Bearer fixture-key"
        content = request.read()
        start = content.index(b"RIFF")
        with wave.open(io.BytesIO(content[start:]), "rb") as audio:
            assert (audio.getframerate(), audio.getnchannels()) == (16000, 1)
            assert audio.readframes(1600) == pcm
        return httpx.Response(200, json={"text": "小米同学，开心一点。"})

    with patch("app.voice_gateway.httpx.AsyncClient",
               side_effect=lambda **kw: original(transport=httpx.MockTransport(provider), **kw)):
        response = client.post("/device/voice", headers=request_headers, content=pcm)
    assert response.status_code == 200
    assert response.json() == {"text": "小米同学，开心一点。", "action": "happy"}


def test_local_transcription_needs_no_provider_key(monkeypatch):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)
    monkeypatch.delenv("NOMI_ASR_API_KEY", raising=False)
    pcm = bytes(6400)

    def local(audio):
        assert audio == pcm
        return "开心一点"

    monkeypatch.setattr(app.state, "local_asr", local, raising=False)
    with patch("app.voice_gateway.httpx.AsyncClient", side_effect=AssertionError):
        result = TestClient(app).post(
            "/device/voice", content=pcm,
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/octet-stream"},
        )
    assert result.json() == {"text": "开心一点", "action": "happy"}


def test_websocket_transcribes_without_wake_or_commands(monkeypatch, capsys):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)

    class Stream:
        def feed(self, pcm):
            return {
                0: [("临时", "你好世界")],
                1: [("最终", "小米同学开心一点")],
            }[pcm[0]]

        def finish(self):
            return [("最终", "另一句话")]

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    with client.websocket_connect("/device/voice/stream", headers=headers) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(bytes(640))
        socket.send_bytes(b"x")
        assert socket.receive()["code"] == 1003
        assert capsys.readouterr().out.splitlines() == ["[临时] 你好世界"]

    with client.websocket_connect("/device/voice/stream", headers=headers) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(bytes([1]) * 640)
        socket.send_bytes(bytes(640))
        socket.send_text("stop")
        assert socket.receive_text() == "done"
    assert capsys.readouterr().out.splitlines() == [
        "[最终] 小米同学开心一点", "[临时] 你好世界", "[最终] 另一句话",
    ]


def test_websocket_requires_token(monkeypatch):
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", "test-device-token-at-least-24")
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect("/device/voice/stream"):
            raise AssertionError("Unauthenticated WebSocket was accepted")


def test_websocket_commands_require_wake_and_final_result(monkeypatch, capsys):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)
    monkeypatch.setattr(app.state, "stream_commands", True, raising=False)

    async def unexpected_ai(text):
        pytest.fail(f"Direct command should never call AI: {text}")

    monkeypatch.setattr(app.state, "voice_ai", unexpected_ai, raising=False)

    class Stream:
        def feed(self, pcm):
            return {
                0: [("最终", "开心一点")],
                1: [("临时", "小米同学")],
                2: [("最终", "小米同学")],
                3: [("临时", "难过一点")],
            }[pcm[0]]

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    with TestClient(app).websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        for value in (0, 1, 2):
            socket.send_bytes(bytes([value]) * 640)
        assert socket.receive_text() == "wake"
        socket.send_bytes(bytes([3]) * 640)
        socket.send_bytes(bytes(640))
        assert socket.receive_text() == "face:happy"
    assert capsys.readouterr().out.splitlines() == [
        "[最终] 开心一点", "[临时] 小米同学", "[最终] 小米同学",
        "[临时] 难过一点", "[最终] 开心一点",
    ]


def test_voice_ai_runs_only_for_awake_conversation(monkeypatch, capsys):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)
    monkeypatch.setattr(app.state, "stream_commands", True, raising=False)
    calls = []

    async def answer(text):
        calls.append(text)
        return "辛苦了，休息一下吧。", "relaxed"

    class Stream:
        def feed(self, pcm):
            return {
                0: [("最终", "我今天有点累")],
                1: [("最终", "小米同学")],
                2: [("临时", "我今天")],
            }.get(pcm[0], [])

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    monkeypatch.setattr(app.state, "voice_ai", answer, raising=False)
    with TestClient(app).websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        for value in (0, 1):
            socket.send_bytes(bytes([value]) * 640)
        assert socket.receive_text() == "wake"
        for value in (2, 0, 3, 3):
            socket.send_bytes(bytes([value]) * 640)
        assert socket.receive_text() == "show:relaxed"
    assert calls == ["我今天有点累"]
    assert "[AI 回复] 辛苦了，休息一下吧。" in capsys.readouterr().out


def test_catalog_routes_all_thirty_expressions():
    from app.voice_gateway import EXPRESSIONS

    assert len(EXPRESSIONS) == 30
    assert len({row["command"] for row in EXPRESSIONS}) == 30
    for row in EXPRESSIONS:
        assert action_for(row["voices"][0]) == row["command"]
