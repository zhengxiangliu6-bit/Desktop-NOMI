"""Run the device gateway with the existing Sherpa runtime and model cache."""
import argparse
import getpass
from ipaddress import IPv4Address, IPv4Network
import os
import sys
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, help="Existing USB ASR pc folder with models/")
    parser.add_argument("--lan-ip", type=IPv4Address, help="Bind to this private IPv4 address")
    parser.add_argument("--commands", action="store_true", help="Enable wake phrase and expression commands")
    args = parser.parse_args()
    if args.lan_ip and not any(
        args.lan_ip in IPv4Network(network)
        for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        parser.error("--lan-ip requires an RFC1918 private IPv4 address")
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT / "tools/usb_asr"))
    import uvicorn
    from recognizer import ChineseRecognizer
    from setup_model import verify_model

    from app.voice_gateway import app

    model = verify_model(args.cache)
    recognizer = ChineseRecognizer(model)
    streaming = ChineseRecognizer(model)
    sys.stdout.reconfigure(encoding="utf-8")
    token = getpass.getpass("Device token: ").strip()
    if len(token) < 24:
        parser.error("Device token must be at least 24 characters")
    os.environ["NOMI_DEVICE_TOKEN"] = token
    lock = Lock()

    def transcribe(pcm):
        with lock:
            recognizer.new_stream()
            events = []
            for offset in range(0, len(pcm), 640):
                events.extend(recognizer.feed(pcm[offset:offset + 640]))
            events.extend(recognizer.finish())
        return " ".join(text for kind, text in events if kind == "最终")

    app.state.local_asr = transcribe
    def open_local_stream():
        streaming.new_stream()
        return streaming

    app.state.open_local_stream = open_local_stream
    app.state.stream_commands = args.commands
    mode = "实时转录与表情指令。说「小米同学」唤醒。" if args.commands else "纯转录。板子联网后直接说话。"
    print(f"[就绪] Wi-Fi {mode}", flush=True)
    uvicorn.run(app, host=str(args.lan_ip or "127.0.0.1"), port=8788, ws="websockets",
                ws_max_size=1024, ws_max_queue=16)


if __name__ == "__main__":
    main()
