"""Shared helpers for the Phase 1 verify scripts.

The API key is read from the environment or the gitignored `.env` file and is
never printed. Every string that goes to stdout or to a results file passes
through `redact()`, which masks the key if it ever appears.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import io
import json
import os
from pathlib import Path
import statistics
import sys
import time
from typing import Any
import wave
from xml.sax.saxutils import escape as xml_escape

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = Path(__file__).resolve().parent / "out"
USER_AGENT = "mai-speech-verify/0.1"

STT_API_VERSION = "2025-10-15"
TEST_SENTENCE_CS = "Rozsviť světlo v obýváku a nastav topení na dvacet dva stupňů."

# Response headers that are safe and useful to record. Request headers are
# never recorded (they carry the key).
SAFE_RESPONSE_HEADERS = {
    "content-type",
    "content-length",
    "apim-request-id",
    "x-requestid",
    "x-ms-request-id",
    "x-ms-error-code",
    "retry-after",
    "retry-after-ms",
    "x-ratelimit-remaining-requests",
    "transfer-encoding",
}

_SECRETS: list[str] = []


def redact(text: str) -> str:
    """Mask any known secret in text."""
    for secret in _SECRETS:
        if secret:
            text = text.replace(secret, "***REDACTED***")
    return text


def rprint(*parts: Any) -> None:
    """Print with redaction."""
    print(redact(" ".join(str(p) for p in parts)))
    sys.stdout.flush()


@dataclass
class Config:
    key: str
    region: str
    endpoint: str

    @property
    def regional_tts_base(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com"

    @property
    def regional_api_base(self) -> str:
        return f"https://{self.region}.api.cognitive.microsoft.com"

    @property
    def alt_endpoint(self) -> str | None:
        """The same resource on the other custom-domain suffix, if any."""
        a, b = ".services.ai.azure.com", ".cognitiveservices.azure.com"
        if self.endpoint.endswith(a):
            return self.endpoint[: -len(a)] + b
        if self.endpoint.endswith(b):
            return self.endpoint[: -len(b)] + a
        return None


def _load_dotenv() -> dict[str, str]:
    values: dict[str, str] = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def get_config() -> Config:
    env = _load_dotenv()
    for k in ("AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION", "AZURE_SPEECH_ENDPOINT"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    key = env.get("AZURE_SPEECH_KEY", "")
    if not key:
        raise SystemExit("AZURE_SPEECH_KEY is not set. Copy .env.example to .env and fill it in.")
    endpoint = env.get("AZURE_SPEECH_ENDPOINT", "").rstrip("/")
    if not endpoint:
        raise SystemExit("AZURE_SPEECH_ENDPOINT is not set (see .env.example).")
    _SECRETS.append(key)
    return Config(
        key=key,
        region=env.get("AZURE_SPEECH_REGION") or "northeurope",
        endpoint=endpoint,
    )


# A syntactically plausible key that is certainly wrong, for 401 capture.
BAD_KEY = "0" * 32


@dataclass
class Result:
    name: str
    method: str
    url: str
    status: int | None = None
    ok: bool = False
    headers_ms: float | None = None
    ttfb_ms: float | None = None
    total_ms: float | None = None
    size: int | None = None
    content_type: str | None = None
    response_headers: dict[str, str] = field(default_factory=dict)
    body_text: str | None = None
    body_json: Any = None
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    def short(self) -> str:
        bits = [f"[{self.status if self.status is not None else 'ERR'}]", self.name]
        if self.ttfb_ms is not None:
            bits.append(f"ttfb={self.ttfb_ms:.0f}ms")
        if self.total_ms is not None:
            bits.append(f"total={self.total_ms:.0f}ms")
        if self.size is not None:
            bits.append(f"bytes={self.size}")
        if self.error:
            bits.append(f"error={self.error}")
        return " ".join(bits)


async def timed_request(
    session: aiohttp.ClientSession,
    name: str,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    data: Any = None,
    timeout: float = 60,
    keep_body_text: bool | None = None,
) -> tuple[Result, bytes]:
    """Send a request, measure headers/first-byte/total time, return result+body.

    The body is decoded into body_text/body_json for non-audio responses
    (JSON, text, or any non-2xx), so error shapes are captured.
    """
    res = Result(name=name, method=method, url=url)
    body = b""
    t0 = time.perf_counter()
    try:
        async with session.request(
            method,
            url,
            headers=headers,
            data=data() if callable(data) else data,
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            t_headers = time.perf_counter()
            first = await resp.content.readany()
            t_first = time.perf_counter()
            chunks = [first]
            while True:
                chunk = await resp.content.readany()
                if not chunk:
                    break
                chunks.append(chunk)
            t_end = time.perf_counter()
            body = b"".join(chunks)
            res.status = resp.status
            res.ok = 200 <= resp.status < 300
            res.headers_ms = (t_headers - t0) * 1000
            res.ttfb_ms = (t_first - t0) * 1000
            res.total_ms = (t_end - t0) * 1000
            res.size = len(body)
            res.content_type = resp.headers.get("Content-Type")
            res.response_headers = {
                k: redact(v) for k, v in resp.headers.items() if k.lower() in SAFE_RESPONSE_HEADERS
            }
            ctype = (res.content_type or "").lower()
            textual = "json" in ctype or "text" in ctype or "xml" in ctype
            if keep_body_text is None:
                keep_body_text = textual or not res.ok
            if keep_body_text and body:
                text = body.decode("utf-8", errors="replace")
                res.body_text = redact(text[:4000])
                try:
                    res.body_json = json.loads(text)
                except ValueError:
                    pass
    except (aiohttp.ClientError, TimeoutError) as err:
        res.error = redact(f"{type(err).__name__}: {err}")
        res.total_ms = (time.perf_counter() - t0) * 1000
    return res, body


def describe_structure(obj: Any, prefix: str = "$") -> list[str]:
    """Return the key paths and value types of a JSON value, lists collapsed."""
    lines: list[str] = []
    if isinstance(obj, dict):
        lines.append(f"{prefix}: object")
        for k, v in obj.items():
            lines.extend(describe_structure(v, f"{prefix}.{k}"))
    elif isinstance(obj, list):
        lines.append(f"{prefix}: array[{len(obj)}]")
        if obj:
            lines.extend(describe_structure(obj[0], f"{prefix}[0]"))
    else:
        tname = type(obj).__name__
        sample = repr(obj)
        if len(sample) > 60:
            sample = sample[:57] + "..."
        lines.append(f"{prefix}: {tname} = {sample}")
    return lines


def build_ssml(
    text: str,
    voice: str,
    *,
    lang: str = "cs-CZ",
    style: str | None = None,
    rate: str | None = None,
) -> str:
    body = xml_escape(text)
    if rate:
        body = f'<prosody rate="{xml_escape(rate)}">{body}</prosody>'
    if style:
        body = f'<mstts:express-as style="{xml_escape(style)}">{body}</mstts:express-as>'
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xmlns:mstts="http://www.w3.org/2001/mstts" '
        f'xml:lang="{lang}"><voice name="{xml_escape(voice)}">{body}</voice></speak>'
    )


def tts_headers(key: str, output_format: str) -> dict[str, str]:
    return {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": output_format,
        "User-Agent": USER_AGENT,
    }


async def synthesize(
    session: aiohttp.ClientSession,
    cfg: Config,
    text: str,
    *,
    voice: str = "cs-CZ-Harper:MAI-Voice-2.1-Flash",
    output_format: str = "riff-16khz-16bit-mono-pcm",
    name: str = "tts",
    base: str | None = None,
) -> tuple[Result, bytes]:
    url = f"{base or cfg.regional_tts_base}/cognitiveservices/v1"
    return await timed_request(
        session,
        name,
        "POST",
        url,
        headers=tts_headers(cfg.key, output_format),
        data=build_ssml(text, voice).encode("utf-8"),
    )


def wav_info(data: bytes) -> dict[str, Any]:
    with wave.open(io.BytesIO(data), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return {
            "channels": wf.getnchannels(),
            "sample_width_bytes": wf.getsampwidth(),
            "sample_rate": rate,
            "frames": frames,
            "duration_s": round(frames / rate, 3) if rate else None,
        }


def pcm_to_wav(pcm: bytes, rate: int = 16000, width: int = 2, channels: int = 1) -> bytes:
    """Wrap raw PCM in a WAV header in memory, exactly as the HA STT entity does."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(width)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm(data: bytes) -> bytes:
    with wave.open(io.BytesIO(data), "rb") as wf:
        return wf.readframes(wf.getnframes())


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def save_results(filename: str, payload: Any) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / filename

    def default(o: Any) -> Any:
        if isinstance(o, Result):
            return asdict(o)
        raise TypeError(type(o))

    path.write_text(redact(json.dumps(payload, default=default, ensure_ascii=False, indent=2)))
    return path


def make_session() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(headers={"User-Agent": USER_AGENT})


Factory = Callable[[], Any]
