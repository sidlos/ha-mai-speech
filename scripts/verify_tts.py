# /// script
# requires-python = ">=3.12"
# dependencies = ["aiohttp>=3.9"]
# ///
"""Phase 1: verify MAI-Voice text-to-speech against the real Azure resource.

Run:  uv run scripts/verify_tts.py

Writes audio samples and scripts/out/tts_results.json (both gitignored).
Never prints the API key.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from typing import Any

from _common import (
    BAD_KEY,
    OUT_DIR,
    TEST_SENTENCE_CS,
    Config,
    Result,
    build_ssml,
    get_config,
    make_session,
    median,
    rprint,
    save_results,
    timed_request,
    tts_headers,
    wav_info,
)

MP3 = "audio-24khz-48kbitrate-mono-mp3"
PCM_WAV = "riff-16khz-16bit-mono-pcm"

VOICES = [
    "cs-CZ-Harper:MAI-Voice-2.1-Flash",
    "cs-CZ-Grant:MAI-Voice-2.1-Flash",
    "cs-CZ-Harper:MAI-Voice-2.1",
    "cs-CZ-Grant:MAI-Voice-2.1",
]
STYLES = ["agent", "audiobook", "customer_call_center", "educational", "narrator", "neutral"]

LONG_REPLY_CS = (
    "Hotovo. Rozsvítila jsem světlo v obýváku na sedmdesát procent a topení "
    "v obýváku jsem nastavila na dvaadvacet stupňů. Venku je teď minus tři "
    "stupně a večer má sněžit, takže jsem nechala zapnuté i podlahové topení "
    "v koupelně. Pokud chcete, můžu ještě zatáhnout žaluzie v ložnici nebo "
    "spustit robotický vysavač, až odejdete z domu."
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


async def tts(
    session,
    cfg: Config,
    name: str,
    ssml: str,
    fmt: str,
    *,
    url: str | None = None,
    key: str | None = None,
) -> tuple[Result, bytes]:
    return await timed_request(
        session,
        name,
        "POST",
        url or f"{cfg.regional_tts_base}/cognitiveservices/v1",
        headers=tts_headers(key or cfg.key, fmt),
        data=ssml.encode("utf-8"),
    )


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
        if not res.ok and res.body_text:
            rprint("    body:", res.body_text[:500])

    async with make_session() as session:
        # 1. Voices x MP3 on the regional endpoint.
        rprint("\n== Voices (regional endpoint, MP3) ==")
        for voice in VOICES:
            res, body = await tts(
                session, cfg, f"voice {voice} mp3", build_ssml(TEST_SENTENCE_CS, voice), MP3
            )
            if res.ok:
                fname = voice.replace(":", "_") + ".mp3"
                (OUT_DIR / fname).write_bytes(body)
                record(res, file=fname, sha=sha(body))
            else:
                record(res)

        # 2. Latency: Harper Flash MP3, 5 runs.
        rprint("\n== Latency: Harper Flash MP3, 5 runs ==")
        ttfbs, totals = [], []
        for i in range(5):
            res, _ = await tts(
                session,
                cfg,
                f"latency run {i + 1}",
                build_ssml(TEST_SENTENCE_CS, VOICES[0]),
                MP3,
            )
            record(res)
            if res.ok and res.ttfb_ms and res.total_ms:
                ttfbs.append(res.ttfb_ms)
                totals.append(res.total_ms)
        results["latency_flash_mp3"] = {
            "median_ttfb_ms": median(ttfbs),
            "median_total_ms": median(totals),
            "runs": len(ttfbs),
        }

        rprint("\n== Latency: Harper MAI-Voice-2.1 (non-Flash) MP3, 3 runs ==")
        ttfbs2, totals2 = [], []
        for i in range(3):
            res, _ = await tts(
                session,
                cfg,
                f"latency non-flash run {i + 1}",
                build_ssml(TEST_SENTENCE_CS, VOICES[2]),
                MP3,
            )
            record(res)
            if res.ok and res.ttfb_ms and res.total_ms:
                ttfbs2.append(res.ttfb_ms)
                totals2.append(res.total_ms)
        results["latency_full_mp3"] = {
            "median_ttfb_ms": median(ttfbs2),
            "median_total_ms": median(totals2),
            "runs": len(ttfbs2),
        }

        rprint("\n== Latency: longer LLM-style reply (~400 chars), Flash MP3 ==")
        res, body = await tts(
            session, cfg, "long reply flash mp3", build_ssml(LONG_REPLY_CS, VOICES[0]), MP3
        )
        if res.ok:
            (OUT_DIR / "long_reply_flash.mp3").write_bytes(body)
        record(res, chars=len(LONG_REPLY_CS))

        # 3. Output formats.
        rprint("\n== Output formats ==")
        res, body = await tts(
            session,
            cfg,
            "format riff-16khz-16bit-mono-pcm",
            build_ssml(TEST_SENTENCE_CS, VOICES[0]),
            PCM_WAV,
        )
        if res.ok:
            (OUT_DIR / "harper_flash_16k.wav").write_bytes(body)
            try:
                info = wav_info(body)
                res.notes.append(f"wav={json.dumps(info)}")
            except Exception as err:
                res.notes.append(f"wav_parse_error={err}")
        record(res)

        # 4. Styles via mstts:express-as. Determinism check first, so a
        #    different hash can be read as "style changed the audio".
        rprint("\n== Styles (express-as), Harper Flash, MP3 ==")
        base_hashes = []
        for i in range(2):
            res, body = await tts(
                session,
                cfg,
                f"style baseline (none) #{i + 1}",
                build_ssml(TEST_SENTENCE_CS, VOICES[0]),
                MP3,
            )
            if res.ok:
                base_hashes.append(sha(body))
            record(res, sha=sha(body) if res.ok else None)
        deterministic = len(base_hashes) == 2 and base_hashes[0] == base_hashes[1]
        results["tts_deterministic"] = deterministic
        rprint(f"  output deterministic for identical SSML: {deterministic}")

        style_outcomes: dict[str, Any] = {}
        for style in [*STYLES, "nonexistent_style_xyz"]:
            res, body = await tts(
                session,
                cfg,
                f"style {style}",
                build_ssml(TEST_SENTENCE_CS, VOICES[0], style=style),
                MP3,
            )
            if res.ok:
                (OUT_DIR / f"style_{style}.mp3").write_bytes(body)
                h = sha(body)
                style_outcomes[style] = {
                    "status": res.status,
                    "sha": h,
                    "size": res.size,
                    "differs_from_baseline": bool(base_hashes) and h not in base_hashes,
                }
                record(res, sha=h)
            else:
                style_outcomes[style] = {"status": res.status, "body": res.body_text}
                record(res)
        results["styles"] = style_outcomes

        # Style on the non-Flash model too.
        res, body = await tts(
            session,
            cfg,
            "style narrator on MAI-Voice-2.1",
            build_ssml(TEST_SENTENCE_CS, VOICES[2], style="narrator"),
            MP3,
        )
        record(res)

        # 5. Prosody rate.
        rprint("\n== Prosody rate ==")
        for rate in ("+20%", "-20%", "1.2"):
            res, body = await tts(
                session,
                cfg,
                f"prosody rate {rate}",
                build_ssml(TEST_SENTENCE_CS, VOICES[0], rate=rate),
                MP3,
            )
            if res.ok:
                safe = rate.replace("%", "pct").replace("+", "plus").replace("-", "minus")
                (OUT_DIR / f"rate_{safe}.mp3").write_bytes(body)
            record(res, sha=sha(body) if res.ok else None)

        # 6. Custom-domain endpoint.
        rprint("\n== Custom-domain endpoint ==")
        custom = {}
        for base in filter(None, (cfg.endpoint, cfg.alt_endpoint)):
            for path in ("/tts/cognitiveservices/v1", "/cognitiveservices/v1"):
                url = f"{base}{path}"
                res, _ = await tts(
                    session,
                    cfg,
                    f"custom domain {url}",
                    build_ssml(TEST_SENTENCE_CS, VOICES[0]),
                    MP3,
                    url=url,
                )
                custom[url] = res.status
                record(res)
        results["custom_domain_tts"] = custom

        # 7. voices/list.
        rprint("\n== voices/list ==")
        voices_info: dict[str, Any] = {}
        for label, url in (
            ("regional", f"{cfg.regional_tts_base}/cognitiveservices/voices/list"),
            ("custom", f"{cfg.endpoint}/tts/cognitiveservices/voices/list"),
            ("custom_alt", f"{cfg.alt_endpoint}/tts/cognitiveservices/voices/list"),
        ):
            if "None/" in url:
                continue
            res, body = await timed_request(
                session,
                f"voices/list {label}",
                "GET",
                url,
                headers={"Ocp-Apim-Subscription-Key": cfg.key},
                keep_body_text=False,
            )
            info: dict[str, Any] = {"status": res.status, "total_ms": res.total_ms}
            if res.ok:
                voices = json.loads(body)
                (OUT_DIR / f"voices_list_{label}.json").write_bytes(body)
                cz = [v for v in voices if str(v.get("Locale", "")).startswith("cs-")]
                mai = [v for v in voices if "MAI" in json.dumps(v)]
                info.update(
                    total=len(voices),
                    cs_voices=[v.get("ShortName") for v in cz],
                    mai_count=len(mai),
                    mai_sample=mai[:3],
                    entry_keys=sorted(voices[0].keys()) if voices else [],
                    harper_like=[
                        v.get("ShortName") for v in voices if "Harper" in str(v.get("ShortName"))
                    ][:20],
                )
            else:
                res.body_text = (body or b"").decode("utf-8", "replace")[:2000]
            record(res)
            voices_info[label] = info
            rprint(
                "   ",
                json.dumps(
                    {k: v for k, v in info.items() if k != "mai_sample"}, ensure_ascii=False
                )[:800],
            )
        results["voices_list"] = voices_info

        # 8. Error cases.
        rprint("\n== Error cases ==")
        ssml_ok = build_ssml(TEST_SENTENCE_CS, VOICES[0])
        errors = [
            ("err bad key (401)", ssml_ok, MP3, None, BAD_KEY),
            (
                "err bad key custom domain",
                ssml_ok,
                MP3,
                f"{cfg.endpoint}/tts/cognitiveservices/v1",
                BAD_KEY,
            ),
            (
                "err unknown voice",
                build_ssml(TEST_SENTENCE_CS, "cs-CZ-Nobody:MAI-Voice-2.1-Flash"),
                MP3,
                None,
                None,
            ),
            (
                "err unknown model suffix",
                build_ssml(TEST_SENTENCE_CS, "cs-CZ-Harper:MAI-Voice-9"),
                MP3,
                None,
                None,
            ),
            ("err malformed SSML", "<speak><voice name='x'>neuzavřeno", MP3, None, None),
            ("err bad output format", ssml_ok, "audio-99khz-bogus", None, None),
            ("err empty body", "", MP3, None, None),
        ]
        for name, ssml, fmt, url, key in errors:
            res, _ = await tts(session, cfg, name, ssml, fmt, url=url, key=key)
            record(res)

        # Wrong region with a valid key: shows what a region mismatch looks like.
        other_region = "westeurope" if cfg.region != "westeurope" else "northeurope"
        res, _ = await tts(
            session,
            cfg,
            f"err region mismatch ({other_region})",
            ssml_ok,
            MP3,
            url=f"https://{other_region}.tts.speech.microsoft.com/cognitiveservices/v1",
        )
        record(res)

    path = save_results("tts_results.json", results)
    rprint(f"\nSaved {path}")
    rprint(
        "Latency (Flash MP3): median TTFB",
        results["latency_flash_mp3"]["median_ttfb_ms"],
        "ms, total",
        results["latency_flash_mp3"]["median_total_ms"],
        "ms",
    )
    main_ok = all(
        t.ok for t in results["tests"] if t.name.startswith("voice ") and "Flash" in t.name
    )
    return 0 if main_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
