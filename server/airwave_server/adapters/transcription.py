"""Pluggable speech-to-text adapters: `faster-whisper` (MIT), HTTP Whisper sidecar, or disabled."""
from __future__ import annotations

import importlib.util
import json
import os
import threading
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from airwave_server.adapters.base import TranscriberPort, TranscriptionResult


def _is_http_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _sanitize_header_value(val: str) -> str:
    return val.replace("\r", " ").replace("\n", " ").replace('"', "").replace("\\", "").strip()


class NullTranscriberAdapter:
    backend_name = "none"

    @property
    def enabled(self) -> bool:
        return False

    def retranscribe(self, audio_path: Path, language: str = "en") -> TranscriptionResult | None:
        _ = (audio_path, language)
        return None


class HttpWhisperAdapter:
    """Posts audio clips to an OpenAI / faster-whisper-server compatible HTTP endpoint."""

    backend_name = "http_whisper"

    def __init__(self, whisper_url: str) -> None:
        self.whisper_url = whisper_url.strip()

    @property
    def enabled(self) -> bool:
        return _is_http_url(self.whisper_url)

    def retranscribe(self, audio_path: Path, language: str = "en") -> TranscriptionResult | None:
        if not self.enabled or not audio_path.is_file():
            return None

        safe_lang = _sanitize_header_value(language or "en") or "en"
        safe_name = _sanitize_header_value(audio_path.name) or "clip.wav"
        boundary = f"----AirwaveWhisper{uuid.uuid4().hex}"
        audio_bytes = audio_path.read_bytes()
        parts: list[bytes] = [
            (
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="language"\r\n\r\n'
                f"{safe_lang}\r\n"
            ).encode("utf-8"),
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
            + audio_bytes
            + b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
        req = urllib.request.Request(
            self.whisper_url,
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = str(payload.get("text") or "").strip()
        if not text:
            return None
        return TranscriptionResult(
            text=text,
            language=str(payload.get("language") or safe_lang),
            backend=self.backend_name,
        )


class FasterWhisperAdapter:
    """Local in-process shim around `faster-whisper` (MIT / CTranslate2)."""

    backend_name = "faster_whisper"

    def __init__(
        self,
        model_size: str = "base",
        device: str = "cpu",
        compute_type: str = "int8",
        model_factory: Any | None = None,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model_factory = model_factory
        self._model: Any = None
        self._model_lock = threading.Lock()

    @classmethod
    def is_available(cls) -> bool:
        return importlib.util.find_spec("faster_whisper") is not None

    @property
    def enabled(self) -> bool:
        return self._model_factory is not None or self.is_available()

    def _get_model(self) -> Any:
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    if self._model_factory is not None:
                        self._model = self._model_factory(
                            self.model_size,
                            device=self.device,
                            compute_type=self.compute_type,
                        )
                    else:
                        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
                        self._model = WhisperModel(
                            self.model_size,
                            device=self.device,
                            compute_type=self.compute_type,
                        )
        return self._model

    def retranscribe(self, audio_path: Path, language: str = "en") -> TranscriptionResult | None:
        if not audio_path.is_file() or not self.enabled:
            return None
        model = self._get_model()
        segments, info = model.transcribe(str(audio_path), language=language or None, vad_filter=True)
        text = " ".join(str(getattr(seg, "text", "")).strip() for seg in segments).strip()
        if not text:
            return None
        detected_lang = str(getattr(info, "language", "") or language or "en")
        return TranscriptionResult(text=text, language=detected_lang, backend=self.backend_name)


def get_transcriber(preferred: str | None = None) -> TranscriberPort:
    """Resolve STT backend from `preferred` or env vars:
    AIRWAVE_STT_BACKEND=(auto|http_whisper|faster_whisper|none)
    AIRWAVE_WHISPER_URL=http://...
    AIRWAVE_WHISPER_MODEL=small (enables local faster-whisper when installed)
    """
    choice = (preferred or os.environ.get("AIRWAVE_STT_BACKEND", "auto")).strip().lower()
    url = os.environ.get("AIRWAVE_WHISPER_URL", "").strip()
    model = os.environ.get("AIRWAVE_WHISPER_MODEL", "").strip()

    if choice == "none":
        return NullTranscriberAdapter()
    if choice == "http_whisper":
        return HttpWhisperAdapter(url) if url else NullTranscriberAdapter()
    if choice == "faster_whisper":
        if FasterWhisperAdapter.is_available():
            return FasterWhisperAdapter(model_size=model or "base")
        return NullTranscriberAdapter()

    # auto resolution: explicit HTTP sidecar first, then opt-in local faster-whisper model
    if url:
        return HttpWhisperAdapter(url)
    if model and FasterWhisperAdapter.is_available():
        return FasterWhisperAdapter(model_size=model)
    return NullTranscriberAdapter()
