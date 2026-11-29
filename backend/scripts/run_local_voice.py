"""Run the device gateway with the existing Sherpa runtime and model cache."""
import argparse
import getpass
import os
import sys
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path, help="Existing USB ASR pc folder with models/")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "backend"))
    sys.path.insert(0, str(ROOT / "tools/usb_asr"))
    import uvicorn
    from recognizer import ChineseRecognizer
    from setup_model import verify_model

    from app.voice_gateway import app

    recognizer = ChineseRecognizer(verify_model(args.cache))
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
    uvicorn.run(app, host="127.0.0.1", port=8788)


if __name__ == "__main__":
    main()
