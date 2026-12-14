# MAI Speech (Azure) for Home Assistant

A Home Assistant custom integration that adds:

- a **speech-to-text** entity backed by **MAI-Transcribe** (default `MAI-Transcribe-2.5`)
- a **text-to-speech** entity backed by **MAI-Voice** (default `cs-CZ-Harper:MAI-Voice-2.1-Flash`)

Both run on Azure Speech through a Microsoft Foundry (Azure AI Services) resource.
Czech is the primary language; the integration is built for Assist pipelines used from
iPhone and Apple Watch.

> MAI-Voice and MAI-Transcribe are **public preview** services on Azure, with no SLA.

## Requirements

- Home Assistant 2026.10 or newer (developed on 2026.12.2).
- A Microsoft Foundry / Azure AI Services resource in a region that serves both models,
  for example `northeurope` or `westeurope`.
- The resource's API key and endpoint (Azure portal → resource → **Keys and Endpoint**).

## Installation (HACS)

1. HACS → ⋮ → **Custom repositories**.
2. Add `https://github.com/sidlos/ha-mai-speech` with type **Integration**.
3. Install **MAI Speech (Azure)** and restart Home Assistant.

Manual install: copy `custom_components/mai_speech` into your `config/custom_components`
folder and restart.

## Configuration

Settings → Devices & services → **Add integration** → **MAI Speech (Azure)**:

| Field | Example | Used for |
|---|---|---|
| API key | Key 1 of the resource | everything |
| Region | `northeurope` | text to speech (`https://<region>.tts.speech.microsoft.com`) |
| Endpoint | `https://<resource>.cognitiveservices.azure.com` or `https://<resource>.services.ai.azure.com` | speech to text |

Before it saves anything, the flow:

1. checks the key on both hosts (`voices/list`), which proves the key, region and endpoint;
2. synthesizes "Test spojení." with MAI-Voice and transcribes it back with MAI-Transcribe,
   which proves both models work on your resource (a dozen characters and about a second
   of audio).

A failure says which part failed and why: rejected key, unreachable host, used-up quota,
rate limit, or the exact Azure error from text to speech or speech to text.

### Status on the device page

The **MAI Speech** device (Settings → Devices & services → MAI Speech) shows:

| Entity | What it shows |
|---|---|
| **Status** | `OK`, `Key rejected`, `Quota exceeded`, `Rate limited`, `Unreachable` or `Error`, from the last request. Attributes show the region, endpoint and the last test's timings and transcript. |
| **Last error** | The last error message (for example `synthesizing speech: Azure rejected the API key (401)`) with its time in an attribute. It stays visible after recovery. |
| **Last success** | When Azure last answered a request. |
| **Test connection** | A button that runs the TTS → STT round trip with your configured voice and model. Success shows a notification with timings and what was heard; failure shows the error. |

You can automate on them, for example notify your phone when **Status** stops being `OK`.
A used-up quota also creates an entry in Settings → **Repairs**, which disappears after
the next successful request. A rejected key opens a reauthentication prompt instead.

### Options

| Option | Default | Notes |
|---|---|---|
| Speech-to-text model | `MAI-Transcribe-2.5` | or `MAI-Transcribe-2`, or **type a newer model** (for example `MAI-Transcribe-3`) |
| Voice | `cs-CZ-Harper` | `cs-CZ-Grant`, or type any MAI voice (`de-DE-Harper`, or a full name such as `cs-CZ-Harper:MAI-Voice-2.1`) |
| Text-to-speech model | `MAI-Voice-2.1-Flash` | the list comes from Azure, so newer MAI-Voice models appear by themselves; you can also type one. `MAI-Voice-2.1` sounds richer but is slower (about 0.9 s vs 0.5 s to first audio) |
| Speaking style | `neutral` | `agent`, `audiobook`, `customer_call_center`, `educational`, `narrator` |
| Speaking rate | `0 %` | −50 % to +100 % |

**Speed:** Harper reads at about 130 words per minute. For brisk Assist replies, set the
speaking rate to **+30 % to +50 %** (about 160–185 words per minute). `+100 %` is about
1.7 times as fast and hard to follow. `cs-CZ-Grant` is naturally about 10 % faster, and
the `agent` and `narrator` styles are slower. Measurements are in
[VERIFIED_API.md](VERIFIED_API.md#speaking-speed-measured-2026-12-14).

When you change a model or the voice, the options form runs the same short TTS → STT test
before saving. A model Azure doesn't know is refused with Azure's message; if Azure is
unreachable at that moment, the options are saved anyway.

### New models

- **Text to speech:** voices and models are read from Azure (`voices/list`) when the
  integration starts. A new MAI-Voice model shows up in the voice picker of the Assist
  pipeline and in the options after a restart or a reload of the integration.
- **Speech to text:** Azure has no list of transcription models, so type the new name in
  the options. No new release of the integration is needed as long as the API stays the
  same.
- The defaults never change by themselves.

## Assist pipeline (iPhone and Apple Watch)

Settings → Voice assistants → your assistant:

- **Language:** Czech
- **Conversation agent:** Claude (or any agent)
- **Speech-to-text:** MAI Speech, language `cs-CZ`
- **Text-to-speech:** MAI Speech, language `cs-CZ`, voice **Harper (MAI-Voice-2.1-Flash)**

Then pick that assistant in the Home Assistant Companion app on iPhone and Apple Watch.

Speech to text supports `cs-CZ`, `sk-SK`, `en-US`, `en-GB` and `de-DE`. Text to speech
offers every language that has MAI voices on your resource (read from Azure at startup;
there are no MAI voices for Slovak).

### TTS service options

`tts.speak` accepts `voice`, `style` and `rate`:

```yaml
action: tts.speak
target:
  entity_id: tts.mai_speech
data:
  media_player_entity_id: media_player.kitchen
  message: "Dobré ráno! Venku jsou tři stupně."
  options:
    voice: cs-CZ-Grant:MAI-Voice-2.1-Flash
    style: narrator
    rate: 10        # percent, or an SSML value such as "+10%" or "1.1"
```

## 401 and the budget kill switch

If key authentication is turned off on the resource (`disableLocalAuth=true`, for example
by a budget kill switch) or the key is rotated, Azure answers **401**. The integration then:

- logs **one** error: *Azure rejected the API key (401). Key auth may have been disabled by
  the budget kill switch, or the key was rotated.*,
- fails the request cleanly (STT returns an error result, TTS raises `HomeAssistantError`),
- opens a **reauthentication** prompt in Settings.

It keeps running. As soon as Azure accepts the key again it recovers by itself and logs
that it did; no restart is needed. Re-enabling key auth can take minutes on Azure's side.
If the key was rotated, enter the new one in the reauth prompt. A 403 is treated the same
way, and a 429 logs a short rate-limit warning.

The API key is never logged, and diagnostics redact it.

## Troubleshooting and logs

- **Start with the device page:** the Status and Last error sensors and the Test connection
  button (see above) usually tell you what is wrong without reading logs.
- **Errors and warnings** show up in Settings → System → **Logs**, from the logger
  `custom_components.mai_speech`. Errors raised inside Home Assistant's own speech
  components appear under `homeassistant.components.tts` or `.stt`.
- **Debug logs:** Settings → Devices & services → MAI Speech → ⋮ → **Enable debug logging**,
  reproduce the problem, then **Disable debug logging** to download the log. It shows each
  TTS request (voice, style, rate, length, time) and each transcription. Or set it in
  `configuration.yaml`:

  ```yaml
  logger:
    logs:
      custom_components.mai_speech: debug
  ```

- **Diagnostics:** the integration's device page → ⋮ → **Download diagnostics** (the API
  key is redacted).

## Development

The Azure APIs were verified against a real resource before any Home Assistant code was
written; the results, error shapes and latencies are in [VERIFIED_API.md](VERIFIED_API.md).
To rerun the verification:

```bash
cp .env.example .env   # then fill in AZURE_SPEECH_KEY and AZURE_SPEECH_ENDPOINT
uv run scripts/verify_tts.py
uv run scripts/verify_stt.py
```

Tests (Python 3.14):

```bash
python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

CI runs hassfest, HACS validation, ruff and pytest.

## Not in v0.1

Streaming STT (MAI-Transcribe streaming over WebSocket), streaming TTS for long replies,
Entra ID authentication, custom voices.

## License

MIT
