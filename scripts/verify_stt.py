# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp>=3.9"]
# ///
"""Phase 1: verify MAI-Transcribe speech-to-text against the real Azure resource.

Run:  uv run scripts/verify_stt.py

1. Generates Czech test audio with MAI-Voice (riff-16khz-16bit-mono-pcm).
2. Re-wraps the raw PCM with the `wave` module, the same way the HA entity will.
3. Calls the fast-transcription endpoint with enhancedMode (MAI-Transcribe) in
   several variants and captures response structure, latency and error shapes.

Writes scripts/out/stt_results.json (gitignored). Never prints the API key.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from _common import (
    BAD_KEY,
    OUT_DIR,
    STT_API_VERSION,
    TEST_SENTENCE_CS,
    USER_AGENT,
    Config,
    Result,
    describe_structure,
    get_config,
    make_session,
    median,
    pcm_to_wav,
    rprint,
    save_results,
    synthesize,
    timed_request,
    wav_info,
    wav_to_pcm,
)
import aiohttp

DEFAULT_MODEL = "MAI-Transcribe-2.5"


def transcribe_url(base: str, api_version: str = STT_API_VERSION) -> str:
    return f"{base}/speechtotext/transcriptions:transcribe?api-version={api_version}"


_DEFAULT_LOCALES = ("cs",)


def definition(
    *,
    locales: list[str] | tuple[str, ...] | None = _DEFAULT_LOCALES,
    model: str | None = DEFAULT_MODEL,
    **extra: Any,
) -> dict[str, Any]:
    d: dict[str, Any] = {}
    if locales is not None:
        d["locales"] = list(locales)
    if model is not None:
        d["enhancedMode"] = {"enabled": True, "model": model}
    d.update(extra)
    return d


async def transcribe(
    session: aiohttp.ClientSession,
    cfg: Config,
    name: str,
    audio: bytes,
    defn: dict[str, Any] | None,
    *,
    base: str | None = None,
    key: str | None = None,
    api_version: str = STT_API_VERSION,
    filename: str = "audio.wav",
    audio_content_type: str = "audio/wav",
) -> tuple[Result, bytes]:
    def form() -> aiohttp.FormData:
        fd = aiohttp.FormData()
        fd.add_field("audio", audio, filename=filename, content_type=audio_content_type)
        if defn is not None:
            fd.add_field("definition", json.dumps(defn))
        return fd

    return await timed_request(
        session,
        name,
        "POST",
        transcribe_url(base or cfg.endpoint, api_version),
        headers={"Ocp-Apim-Subscription-Key": key or cfg.key, "User-Agent": USER_AGENT},
        data=form,
        timeout=60,
    )


def extract_text(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    combined = payload.get("combinedPhrases")
    if isinstance(combined, list) and combined:
        return combined[0].get("text")
    return None


async def main() -> int:
    cfg = get_config()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rprint(f"Region: {cfg.region}  Endpoint: {cfg.endpoint}")
    results: dict[str, Any] = {"region": cfg.region, "endpoint": cfg.endpoint, "tests": []}

    def record(res: Result, **extra: Any) -> None:
        for k, v in extra.items():
            res.notes.append(f"{k}={v}")
        results["tests"].append(res)
        rprint("  " + res.short())
        if res.ok:
            text = extract_text(res.body_json)
            if text is not None:
                rprint(f"    text: {text!r}")
        elif res.body_text:
            rprint("    body:", res.body_text[:600])

    async with make_session() as session:
        # 1. Test audio from MAI-Voice.
        rprint("\n== Generate test audio (MAI-Voice, riff-16khz-16bit-mono-pcm) ==")
        tts_res, wav_bytes = await synthesize(session, cfg, TEST_SENTENCE_CS, name="tts for stt")
        rprint("  " + tts_res.short())
        if not tts_res.ok:
            rprint("  TTS failed, cannot continue:", tts_res.body_text)
            return 1
        (OUT_DIR / "stt_input_from_tts.wav").write_bytes(wav_bytes)
        info = wav_info(wav_bytes)
        results["input_audio"] = info
        rprint("  input:", json.dumps(info))

        # Same path as the HA entity: raw PCM chunks -> wave header in memory.
        pcm = wav_to_pcm(wav_bytes)
        rewrapped = pcm_to_wav(
            pcm,
            rate=info["sample_rate"],
            width=info["sample_width_bytes"],
            channels=info["channels"],
        )
        (OUT_DIR / "stt_input_rewrapped.wav").write_bytes(rewrapped)

        silence = pcm_to_wav(b"\x00\x00" * 16000 * 2)  # 2 s of silence
        garbage = os.urandom(32000)

        # 2. Main call: custom domain, cs, MAI-Transcribe-2.5, re-wrapped WAV.
        rprint("\n== Main: custom domain, locales=[cs], MAI-Transcribe-2.5 ==")
        res, _ = await transcribe(
            session, cfg, "main cs 2.5 custom-domain", rewrapped, definition()
        )
        record(res)
        if res.ok and res.body_json is not None:
            structure = describe_structure(res.body_json)
            results["response_structure"] = structure
            results["response_sample"] = res.body_json
            (OUT_DIR / "stt_response_sample.json").write_text(
                json.dumps(res.body_json, ensure_ascii=False, indent=2)
            )
            rprint("  structure:")
            for line in structure:
                rprint("    " + line)

        # 3. Latency, 5 runs.
        rprint("\n== Latency: 5 runs ==")
        lat_total: list[float] = []
        for i in range(5):
            res, _ = await transcribe(session, cfg, f"latency run {i + 1}", rewrapped, definition())
            record(res)
            if res.ok and res.total_ms:
                lat_total.append(res.total_ms)
        results["latency_cs_2_5"] = {
            "audio_duration_s": info["duration_s"],
            "median_total_ms": median(lat_total),
            "runs": len(lat_total),
        }

        # 4. Variants.
        rprint("\n== Variants ==")
        variants = [
            ("variant original TTS wav", wav_bytes, definition(), None),
            ("variant locales=[cs-CZ]", rewrapped, definition(locales=["cs-CZ"]), None),
            ("variant no locales (auto-detect)", rewrapped, definition(locales=None), None),
            ("variant MAI-Transcribe-2", rewrapped, definition(model="MAI-Transcribe-2"), None),
            (
                "variant MAI-Transcribe-2 + cs-CZ",
                rewrapped,
                definition(locales=["cs-CZ"], model="MAI-Transcribe-2"),
                None,
            ),
            ("variant regional endpoint 2.5", rewrapped, definition(), cfg.regional_api_base),
            ("variant alt custom domain 2.5", rewrapped, definition(), cfg.alt_endpoint),
            (
                "variant regional endpoint no enhancedMode",
                rewrapped,
                definition(model=None),
                cfg.regional_api_base,
            ),
            (
                "variant custom domain no enhancedMode (classic)",
                rewrapped,
                definition(model=None),
                None,
            ),
            (
                "variant clean style",
                rewrapped,
                {
                    "locales": ["cs"],
                    "enhancedMode": {
                        "enabled": True,
                        "model": DEFAULT_MODEL,
                        "modelOptions": {"transcribeStyle": "clean"},
                    },
                },
                None,
            ),
            ("variant no definition at all", rewrapped, None, None),
            ("variant silence 2 s", silence, definition(), None),
        ]
        for name, audio, defn, base in variants:
            res, _ = await transcribe(session, cfg, name, audio, defn, base=base)
            record(res)

        # Other languages the HA entity will offer.
        rprint("\n== Locale codes for other languages ==")
        for loc in ("sk", "en", "de", "sk-SK", "en-US", "de-DE"):
            res, _ = await transcribe(
                session, cfg, f"locale {loc}", rewrapped, definition(locales=[loc])
            )
            record(res)

        # 5. Error cases.
        rprint("\n== Error cases ==")
        errs = [
            ("err invalid model", rewrapped, definition(model="MAI-Transcribe-99"), {}),
            ("err bad audio (random bytes)", garbage, definition(), {}),
            ("err empty audio", b"", definition(), {}),
            ("err bad key (401)", rewrapped, definition(), {"key": BAD_KEY}),
            (
                "err bad key regional (401)",
                rewrapped,
                definition(),
                {"key": BAD_KEY, "base": cfg.regional_api_base},
            ),
            ("err invalid definition json", rewrapped, {"locales": "cs"}, {}),
            ("err two locales", rewrapped, definition(locales=["cs", "sk"]), {}),
            ("err bad api-version", rewrapped, definition(), {"api_version": "2099-01-01"}),
        ]
        for name, audio, defn, kw in errs:
            res, _ = await transcribe(session, cfg, name, audio, defn, **kw)
            record(res)

    path = save_results("stt_results.json", results)
    rprint(f"\nSaved {path}")
    rprint("Latency (cs, 2.5):", json.dumps(results["latency_cs_2_5"]))
    main = next(t for t in results["tests"] if t.name == "main cs 2.5 custom-domain")
    return 0 if main.ok and extract_text(main.body_json) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
