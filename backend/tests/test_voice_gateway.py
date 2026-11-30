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


def test_websocket_prints_partial_before_stop(monkeypatch, capsys):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)

    class Stream:
        def feed(self, pcm):
            return {
                0: [("最终", "未唤醒的话")],
                1: [("最终", "小米同学")],
                2: [("临时", "你好世界")],
            }[pcm[0]]

        def finish(self):
            return [("最终", "你好世界")]

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    client = TestClient(app)
    with client.websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(bytes(640))
        socket.send_bytes(bytes([1]) * 640)
        assert socket.receive_text() == "wake"
        assert "未唤醒的话" not in capsys.readouterr().out
        socket.send_bytes(bytes([2]) * 640)
        socket.send_bytes(b"x")
        assert socket.receive()["code"] == 1003
        assert "[临时] 你好世界" in capsys.readouterr().out

    with client.websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(bytes([1]) * 640)
        assert socket.receive_text() == "wake"
        socket.send_bytes(bytes([2]) * 640)
        socket.send_text("stop")
        assert socket.receive_text() == "done"
        assert "[最终] 你好世界" in capsys.readouterr().out


def test_websocket_requires_token_and_only_final_triggers_action(monkeypatch, capsys):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)

    class Stream:
        def feed(self, pcm):
            if any(pcm):
                return [("最终", "小米同学开心一点")]
            return [("临时", "小米同学开心一点")]

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    client = TestClient(app)

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/device/voice/stream"):
            raise AssertionError("Unauthenticated WebSocket was accepted")
    with client.websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(bytes(640))
        socket.send_bytes(b"\x01" * 640)
        assert socket.receive_text() == "wake"
        assert socket.receive_text() == "face:happy"
    assert capsys.readouterr().out.splitlines() == [
        "[唤醒] 小米同学", "[最终] 小米同学开心一点"
    ]


def test_websocket_returns_to_standby_after_inactivity(monkeypatch):
    token = "test-device-token-at-least-24"
    monkeypatch.setenv("NOMI_DEVICE_TOKEN", token)
    monkeypatch.setattr("app.voice_gateway.LISTEN_SECONDS", 0)

    class Stream:
        def feed(self, pcm):
            return [("最终", "小米同学")] if any(pcm) else []

    monkeypatch.setattr(app.state, "open_local_stream", Stream, raising=False)
    with TestClient(app).websocket_connect(
        "/device/voice/stream", headers={"Authorization": f"Bearer {token}"}
    ) as socket:
        assert socket.receive_text() == "ready"
        socket.send_bytes(b"\x01" * 640)
        assert socket.receive_text() == "wake"
        socket.send_bytes(bytes(640))
        assert socket.receive_text() == "idle"
