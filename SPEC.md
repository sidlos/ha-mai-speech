# MAI Speech for Home Assistant: build spec

## Goal

Build a Home Assistant custom integration, `mai_speech`. It provides:

- a **speech-to-text** entity backed by **MAI-Transcribe** (default `MAI-Transcribe-2.5`)
- a **text-to-speech** entity backed by **MAI-Voice** (default `cs-CZ-Harper:MAI-Voice-2.1-Flash`)

Both use Azure Speech through a Microsoft Foundry resource. Czech is the primary language. The integration is used in Assist pipelines from iPhone and Apple Watch, with Claude as the conversation agent. It is published on GitHub and installable through HACS.

## Context and constraints

- Home Assistant OS **2026.12.2** on a Raspberry Pi 5 (aarch64).
- Azure resource: the Foundry resource `<resource>`, region `northeurope`, resource group `<resource-group>`.
- Authentication is by API key (`Ocp-Apim-Subscription-Key`).
- A budget kill switch can turn key auth off (`disableLocalAuth=true`). The API then returns **401**, and the integration must handle that gracefully.
- The user talks to Claude in Czech. Code, comments, logs, entity names and UI strings are in **English**; a Czech translation file is optional.
- **Never print, log, commit or include the API key in diagnostics.** Read it from the environment or `.env`, and add `.env` to `.gitignore`.
- Use `aiohttp` everywhere, because Home Assistant ships it. In HA, use `async_get_clientsession(hass)`. Add no extra requirements unless they are unavoidable.

## Phase 1: verify the APIs in Python (before writing HA code)

Environment variables, loaded from a gitignored `.env`:

```
AZURE_SPEECH_KEY=...
AZURE_SPEECH_REGION=northeurope
AZURE_SPEECH_ENDPOINT=https://<resource>.cognitiveservices.azure.com
```

Confirm the real custom-domain endpoint in the portal: Keys and Endpoint.

### `scripts/verify_tts.py` (MAI-Voice)

- `POST https://{region}.tts.speech.microsoft.com/cognitiveservices/v1`
- Headers: `Ocp-Apim-Subscription-Key`, `Content-Type: application/ssml+xml`, `X-Microsoft-OutputFormat`, `User-Agent`.
- SSML voice names follow the format `<locale>-<Voice>:<model>`:
  - `cs-CZ-Harper:MAI-Voice-2.1-Flash`
  - `cs-CZ-Grant:MAI-Voice-2.1-Flash`
  - `cs-CZ-Harper:MAI-Voice-2.1`
- Test styles through `<mstts:express-as style="...">`. The documented styles are agent, audiobook, customer_call_center, educational, narrator and neutral. Record whether MAI voices accept express-as.
- Test two output formats:
  - `audio-24khz-48kbitrate-mono-mp3`, for HA playback
  - `riff-16khz-16bit-mono-pcm`, for the STT round trip
- Test whether TTS also works through the custom-domain endpoint, and record which URL works.
- Check whether `GET https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list` includes MAI voices.
- Measure time to first byte and total time.

### `scripts/verify_stt.py` (MAI-Transcribe)

1. Generate Czech test audio with the TTS script in `riff-16khz-16bit-mono-pcm`. Use, for example: „Rozsviť světlo v obýváku a nastav topení na dvacet dva stupňů.“
2. `POST {endpoint}/speechtotext/transcriptions:transcribe?api-version=2025-10-15` as multipart:
   - `audio`: the WAV file
   - `definition`: `{"locales":["cs"],"enhancedMode":{"enabled":true,"model":"MAI-Transcribe-2.5"}}`
3. Test the same call through the regional endpoint `https://{region}.api.cognitive.microsoft.com/...`, and record whether MAI works there.
4. Print the response **structure** (keys) and the text, to confirm the field names (for example `combinedPhrases[0].text` and `durationMilliseconds`).
5. Test these variants:
   - `locales: ["cs-CZ"]`
   - no locales (auto-detect)
   - `MAI-Transcribe-2` as a fallback model
   - an invalid model name, to capture the error shape
6. Measure latency for a 3–5 s clip.
7. Check the current docs for the model's status (GA or preview) and for any api-version newer than `2025-10-15`.

### Error cases to capture

Capture response bodies for 400 (bad audio), 401 (bad key or key auth disabled), 403 and 429. Redact anything secret.

### Deliverable of Phase 1

Write `VERIFIED_API.md`: endpoints, headers, request and response shapes, error shapes, latencies and quirks. The HA code must follow this file, not assumptions.

## Phase 2: the Home Assistant integration

Before coding, check the current HA core APIs (2026.12) for the `stt` and `tts` entity base classes:

- `SpeechToTextEntity.async_process_audio_stream`
- `TextToSpeechEntity.async_get_tts_audio`
- `async_get_supported_voices`
- the streaming TTS API, if present

Also check how comparable cloud integrations do the same things, for example `google_cloud`, `elevenlabs` and `microsoft`.

### Repository layout

```
custom_components/mai_speech/
  __init__.py
  manifest.json
  const.py
  api.py            # MaiSpeechClient: tts(), transcribe(), validate(); uses HA aiohttp session
  config_flow.py
  stt.py
  tts.py
  diagnostics.py    # redact key
  strings.json
  translations/en.json
  translations/cs.json   (optional)
scripts/verify_tts.py
scripts/verify_stt.py
tests/
hacs.json
README.md
LICENSE (MIT)
.gitignore          # .env, __pycache__, *.wav, *.mp3
.github/workflows/validate.yml   # hassfest + HACS action + pytest
```

### manifest.json

- domain `mai_speech`, name „MAI Speech (Azure)“
- `config_flow: true`, `integration_type: "service"`, `requirements: []`, `version: "0.1.0"`
- iot_class: the same as the comparable cloud TTS integrations (verify)
- codeowners and issue_tracker point to the GitHub repo

### Config flow

**User step:**
- API key, using a password selector
- region, default `northeurope`
- endpoint, defaulting to `https://<resource>.cognitiveservices.azure.com`

Validate with a cheap call, either voices/list or a short TTS request. Map 401 to `invalid_auth` and network errors to `cannot_connect`. Set a unique ID per endpoint.

**Options flow:**
- STT model: `MAI-Transcribe-2.5` (default) or `MAI-Transcribe-2`
- TTS voice: `cs-CZ-Harper` or `cs-CZ-Grant`, with free text allowed
- TTS model: `MAI-Voice-2.1-Flash` (default) or `MAI-Voice-2.1`
- style, default `neutral`

**Reauth flow**, for when a key is rotated after the kill switch fires. This is nice to have.

### STT entity

- Supported languages: `cs-CZ`, `sk-SK`, `en-US`, `en-GB`, `de-DE`. Map each to the MAI language code (`cs`, `sk`, `en`, `de`) according to Phase 1.
- Audio: WAV / PCM, 16 kHz, 16-bit, mono.
- Collect stream chunks, with a cap of about 60 s, and wrap them in a WAV header in memory using the `wave` module. POST the result and return `SpeechResult`.
- Handle an empty transcript the way other HA STT integrations do.
- Request timeout: about 15 s.

### TTS entity

- Default language `cs-CZ`. `async_get_supported_voices` returns the MAI voices for the language.
- Supported options: `voice`, `style`, and optionally `rate`.
- XML-escape the message, build the SSML, request MP3, and return `("mp3", bytes)`.

### Error handling and logging

- On **401**, log one clear error and don't spam the log: "Azure rejected the API key (401). Key auth may have been disabled by the budget kill switch, or the key was rotated." Then raise `HomeAssistantError`.
- On 429, use a short message. Never log headers or the key.

## Phase 3: tests and release

- Use `pytest-homeassistant-custom-component`. Cover the config flow (success, invalid_auth, cannot_connect) and STT/TTS with mocked HTTP responses taken from `VERIFIED_API.md`.
- GitHub Actions: hassfest, HACS validation, pytest.
- README: install through HACS as a custom repository, configuration, Assist pipeline setup (STT = MAI Speech cs-CZ, TTS = MAI Speech Harper), and a note about 401 and the kill switch.
- HACS needs a **public** repo (verify). Before the first push, check that no secret is in any file or in git history.
- Tag `v0.1.0` and create a GitHub release.

## Acceptance criteria

1. Both verify scripts pass against the real Azure resource.
2. In HA 2026.12.2, the integration can be added through the UI. An Assist pipeline with STT = MAI Speech (cs-CZ) and TTS = MAI Speech (Harper) works from iPhone and Apple Watch: a Czech command is transcribed correctly and the reply is spoken.
3. A 401 produces one clear log error and no crash. The integration recovers after the key is re-enabled or reauthenticated.
4. The API key never appears in logs, diagnostics, the repo or git history.

## Out of scope for v1 (possible v2)

- Streaming STT (MAI-Transcribe-2-Streaming over WebSocket)
- Streaming TTS for long LLM replies, if the HA API supports it
- Entra ID authentication
- Custom or personal voices
