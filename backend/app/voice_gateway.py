"""Dedicated device gateway. Run separately from the browser/chat application."""
import asyncio
import hmac
import logging
import io
import os
import re
import wave

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger("uvicorn.error")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
COMMANDS = {
    "开心一点": "happy", "难过一点": "sad", "眨一下眼": "blink",
    "好奇一点": "curious", "思考一下": "thinking", "认真听讲": "listening",
    "说话表情": "speaking", "回到待机": "idle", "休息一下": "idle",
    "生气一下": "angry", "惊讶一下": "surprised", "困倦一下": "sleepy",
    "单眼眨眼": "wink", "喜欢表情": "love", "疑惑一下": "confused",
}
MAX_BYTES = 16000 * 2 * 4
WAKE_PREFIXES = ("你好小米同学", "小米同学")


def action_for(transcript: str) -> str | None:
    words = re.sub(r"[\s，。！？,.!?、]+", "", transcript)
    for prefix in WAKE_PREFIXES:
        if words.startswith(prefix):
            words = words[len(prefix):]
            break
    return COMMANDS.get(words)


@app.post("/device/voice")
async def voice(request: Request):
    token = os.getenv("NOMI_DEVICE_TOKEN", "")
    local_asr = getattr(request.app.state, "local_asr", None)
    key = os.getenv("NOMI_ASR_API_KEY", "")
    auth = request.headers.get("authorization", "").encode()
    if len(token) < 24 or (local_asr is None and not key):
        raise HTTPException(503, "Voice gateway is not configured")
    if not hmac.compare_digest(auth, f"Bearer {token}".encode()):
        raise HTTPException(401, "Unauthorized")
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Expected PCM16LE mono at 16 kHz")
    pcm = bytearray()
    async for chunk in request.stream():
        if len(pcm) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Audio exceeds four seconds")
        pcm.extend(chunk)
    if len(pcm) < 3200 or len(pcm) % 2:
        raise HTTPException(422, "Invalid PCM length")
    if local_asr is not None:
        try:
            transcript = await run_in_threadpool(local_asr, pcm)
        except Exception:
            raise HTTPException(502, "Local transcription failed") from None
        return {"text": transcript[:180], "action": action_for(transcript)}
    wav = io.BytesIO()
    with wave.open(wav, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    url = os.getenv("NOMI_ASR_URL", "https://api.openai.com/v1/audio/transcriptions")
    if not url.startswith("https://"):
        raise HTTPException(503, "ASR requires HTTPS")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, headers={"Authorization": f"Bearer {key}"},
                files={"file": ("speech.wav", wav.getvalue(), "audio/wav")},
                data={"model": os.getenv("NOMI_ASR_MODEL", "gpt-4o-mini-transcribe"),
                      "language": "zh"})
            response.raise_for_status()
            transcript = response.json()["text"]
            if not isinstance(transcript, str):
                raise ValueError("Invalid transcript")
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Speech provider failed") from None
    return {"text": transcript[:180], "action": action_for(transcript)}


@app.websocket("/device/voice/stream")
async def voice_stream(socket: WebSocket):
    token = os.getenv("NOMI_DEVICE_TOKEN", "")
    factory = getattr(socket.app.state, "open_local_stream", None)
    auth = socket.headers.get("authorization", "").encode()
    if len(token) < 24 or not hmac.compare_digest(auth, f"Bearer {token}".encode()):
        await socket.close(code=1008)
        return
    if factory is None or getattr(socket.app.state, "stream_active", False):
        await socket.close(code=1013)
        return
    socket.app.state.stream_active = True

    def publish(events):
        for kind, transcript in events:
            if kind in ("临时", "最终") and transcript:
                text = "".join(char for char in transcript if char.isprintable())
                if text.strip():
                    print(f"[{kind}] {text}", flush=True)

    received = 0
    reason = "error"
    try:
        await socket.accept()
        recognizer = await run_in_threadpool(factory)
        await socket.send_text("ready")
        limit = 16000 * 2 * 120
        while limit > 0:
            message = await asyncio.wait_for(socket.receive(), timeout=5)
            if message["type"] == "websocket.disconnect":
                reason = f"peer closed ({message.get('code')})"
                return
            if message.get("text") == "stop":
                break
            pcm = message.get("bytes")
            if pcm is None or len(pcm) != 640:
                reason = "invalid audio frame"
                await socket.close(code=1003)
                return
            received += 1
            if received == 1:
                logger.info("[音频] 已收到板载麦克风首帧")
            limit -= len(pcm)
            publish(await run_in_threadpool(recognizer.feed, pcm))
        publish(await run_in_threadpool(recognizer.finish))
        await socket.send_text("done")
        reason = "completed"
        await socket.close()
    except WebSocketDisconnect as exc:
        reason = f"peer closed ({exc.code})"
    except TimeoutError:
        reason = "no audio for 5s"
        await socket.close(code=1008)
    except Exception:
        print("[异常] 流式识别失败", flush=True)
        await socket.close(code=1011)
    finally:
        socket.app.state.stream_active = False
        logger.info("[音频] 会话结束，收到 %d 帧（%.2f 秒）；%s", received, received / 50, reason)
