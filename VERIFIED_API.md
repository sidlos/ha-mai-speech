# Verified API: MAI-Voice and MAI-Transcribe on Azure Speech

Verified on 2026-12-14 against the Foundry resource `<resource>`
(region `northeurope`) with `scripts/verify_tts.py` and `scripts/verify_stt.py`.
The Home Assistant code follows this file. Raw results are in `scripts/out/`
(gitignored).

Both models are **public preview**: the docs say so, and `voices/list` reports
`"Status": "Preview"` for every MAI voice.

## Hosts and authentication

| Purpose | URL | Works |
|---|---|---|
| TTS, regional | `https://{region}.tts.speech.microsoft.com/cognitiveservices/v1` | yes (documented) |
| TTS, custom domain | `{endpoint}/tts/cognitiveservices/v1` | yes |
| TTS, custom domain without `/tts` | `{endpoint}/cognitiveservices/v1` | **404** |
| Voices, regional | `GET https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list` | yes |
| Voices, custom domain | `GET {endpoint}/tts/cognitiveservices/voices/list` | yes |
| STT, custom domain | `POST {endpoint}/speechtotext/transcriptions:transcribe?api-version=2025-10-15` | yes (documented) |
| STT, regional | `POST https://{region}.api.cognitive.microsoft.com/speechtotext/transcriptions:transcribe?api-version=2025-10-15` | yes, MAI works there too |

- `{endpoint}` works with both custom-domain suffixes of the resource:
  `https://<resource>.services.ai.azure.com` (what the Foundry portal shows) and
  `https://<resource>.cognitiveservices.azure.com`. Strip a trailing `/`.
- Authentication: header `Ocp-Apim-Subscription-Key: <key>` on every call.
- `api-version=2025-10-15` is the only version in the docs (page updated
  2026-12-03). An unknown api-version returns **404**, not 400.
- Quirk: the regional TTS host for another region (`westeurope`) also accepted
  this key and returned audio. Don't rely on it; use the configured region.

**Choice for the integration:** STT on `{endpoint}` and TTS on the regional
host, both as documented. `voices/list` on the regional host is the cheap
credential check for the config flow (about 0.3–0.4 s, 925 KB).

## Text to speech (MAI-Voice)

### Request

```
POST https://{region}.tts.speech.microsoft.com/cognitiveservices/v1
Ocp-Apim-Subscription-Key: <key>
Content-Type: application/ssml+xml
X-Microsoft-OutputFormat: audio-24khz-48kbitrate-mono-mp3
User-Agent: <client name>
```

Body (UTF-8):

```xml
<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis"
       xmlns:mstts="http://www.w3.org/2001/mstts" xml:lang="cs-CZ">
  <voice name="cs-CZ-Harper:MAI-Voice-2.1-Flash">
    <mstts:express-as style="neutral">
      <prosody rate="+20%">XML-escaped text</prosody>
    </mstts:express-as>
  </voice>
</speak>
```

- Voice name format: `<locale>-<Persona>:<model>`.
- Czech voices (from `voices/list`): `cs-CZ-Harper` (female) and `cs-CZ-Grant`
  (male), each with `MAI-Voice-2.1-Flash` (VoiceType `Neural`) and
  `MAI-Voice-2.1` (VoiceType `NeuralHD`). There are **no MAI voices for
  `sk-SK`**. German has Harper, Grant, Klaus and Mia.
- `mstts:express-as` **is accepted** by MAI voices. All six styles returned
  200: `agent`, `audiobook`, `customer_call_center`, `educational`,
  `narrator`, `neutral`. An unknown style returns **400**. The output is not
  deterministic for identical SSML, so the scripts can't prove a style changes
  the audio; listen to `scripts/out/style_*.mp3` for that.
- `voices/list` `StyleList` for cs-CZ MAI voices omits `neutral`, but the API
  accepts it.
- `<prosody rate>` works: `+20%` gives shorter audio (28.6 KB), `-20%` longer
  (37.9 KB), and `1.2` is accepted.
- Output formats:
  - `audio-24khz-48kbitrate-mono-mp3` → `Content-Type: audio/mpeg`, chunked.
  - `riff-16khz-16bit-mono-pcm` → `Content-Type: audio/x-wav`, a valid WAV
    (mono, 16-bit, 16 kHz).
- The response is chunked audio; there is no JSON wrapper.

### voices/list entry

```json
{
  "Name": "cs-CZ-Harper:MAI-Voice-2.1-Flash",
  "DisplayName": "Harper MAI-Voice-2.1-Flash",
  "LocalName": "Harper MAI-Voice-2.1-Flash",
  "ShortName": "cs-CZ-Harper:MAI-Voice-2.1-Flash",
  "Gender": "Female",
  "Locale": "cs-CZ",
  "LocaleName": "Czech (Czechia)",
  "StyleList": ["agent", "audiobook", "customer_call_center", "educational", "narrator"],
  "SampleRateHertz": "24000",
  "VoiceType": "Neural",
  "Status": "Preview",
  "VoiceTag": {
    "ModelSeries": ["MAI-Voice-2.1-Flash"],
    "PersonaId": ["Harper"],
    "Scenarios": ["general", "education", "customer_service"],
    "Source": ["MAI"]
  }
}
```

MAI voices are identified by `VoiceTag.Source == ["MAI"]`, with the model in
`VoiceTag.ModelSeries[0]` and the persona in `VoiceTag.PersonaId[0]`. The list
has 900 voices, 288 of them MAI.

### Latency (measured from a Mac in Czechia, not from the Pi)

| Case | Median TTFB | Median total |
|---|---|---|
| Flash, 1 sentence (~4.7 s audio), MP3, 5 runs | 502 ms | 654 ms |
| MAI-Voice-2.1, same sentence, 3 runs | 896 ms | 1066 ms |
| Flash, 329-character reply (~26 s audio) | 407 ms | 1013 ms |

### TTS errors

Most TTS errors have an **empty body** on the regional host, so the integration
must map by status code and never depend on a body.

| Case | Status | Body |
|---|---|---|
| Bad key, regional host | 401 | empty (`Content-Length: 0`) |
| Bad key, custom domain | 401 | `{"error":{"code":"401","message":"Access denied due to invalid subscription key or wrong API endpoint. ..."}}` |
| Unknown voice / unknown model suffix | 400 | empty |
| Unknown style | 400 | empty (`text/xml`) |
| Malformed SSML / empty body | 400 | empty |
| Unknown output format | 400 | empty |

## Speech to text (MAI-Transcribe)

### Request

```
POST {endpoint}/speechtotext/transcriptions:transcribe?api-version=2025-10-15
Ocp-Apim-Subscription-Key: <key>
Content-Type: multipart/form-data; boundary=...
```

Multipart fields:

- `audio`: the file (`filename="audio.wav"`, `Content-Type: audio/wav`).
- `definition`: a plain text field holding JSON:

```json
{"locales": ["cs"], "enhancedMode": {"enabled": true, "model": "MAI-Transcribe-2.5"}}
```

- WAV built in memory from raw 16 kHz / 16-bit / mono PCM with Python's
  `wave` module is accepted, and gives the same transcript as the WAV from TTS.
- Models: `MAI-Transcribe-2.5` (default) and `MAI-Transcribe-2` both work.
- `locales` takes **one** code. Two codes return 400. `cs` and `cs-CZ` both
  work, and so do `sk`/`sk-SK`, `en`/`en-US` and `de`/`de-DE`. The locale is a
  hint, not a constraint: Czech audio with `en` or `de` still came back as
  Czech. With `sk` the output was Slovak-ified ("stupňov"). Omitting `locales`
  auto-detects correctly. The integration sends the two-letter code
  (`cs-CZ` → `cs`), which matches the docs table.
- `enhancedMode.modelOptions.transcribeStyle: "clean"` is accepted.
- **Without `enhancedMode`** the request runs classic fast transcription,
  which rejects `cs` (400 `InvalidLocale`); with no `definition` at all it
  falls back to a non-Czech model and returns garbage. Always send
  `enhancedMode`.
- Accepted audio per docs: WAV, MP3, FLAC, Ogg-Opus.

### Response (200, `application/json; charset=utf-8`)

```json
{
  "durationMilliseconds": 4680,
  "combinedPhrases": [{"text": "Rozsviť světlo v obýváku a nastav topení na 22 stupňů."}],
  "phrases": [{
    "offsetMilliseconds": 0,
    "durationMilliseconds": 4680,
    "text": "Rozsviť světlo v obýváku a nastav topení na 22 stupňů.",
    "locale": "cs",
    "confidence": 0
  }]
}
```

- Transcript: `combinedPhrases[0].text`. Numbers come back as digits ("22").
- `confidence` is always `0`, so don't use it.
- **Silence** (2 s of zeros) returns 200 with
  `{"durationMilliseconds":2000,"combinedPhrases":[{"text":""}],"phrases":[]}`.
  Treat an empty or missing text as an empty transcript: return
  `SpeechResult("", SUCCESS)`, as `google_cloud` and `elevenlabs` do for an
  empty result.

### Latency

A 4.68 s clip, `cs`, MAI-Transcribe-2.5, custom domain, 5 runs: median
**415 ms** total (range 359–612 ms). The regional host was 687 ms in one run.

### STT errors

| Case | Status | Body |
|---|---|---|
| Bad key (custom domain or regional) | 401 | `{"error":{"code":"401","message":"Access denied due to invalid subscription key or wrong API endpoint. ..."}}` |
| Unknown model | 400 | `{"code":"InvalidRequest","message":"Requested MAI transcription model 'MAI-Transcribe-99' is not supported."}` |
| More than one locale | 400 | `{"code":"InvalidRequest","message":"Enhanced mode with model requires at most one locale."}` |
| `definition` not valid for schema | 400 | RFC 9110 problem JSON: `{"type":...,"title":"One or more validation errors occurred.","status":400,"errors":{"Definition":["Invalid JSON format."]},"traceId":...}` |
| Bad audio (random bytes) | 400 | **not JSON**: `MAI service returned an error: BadRequest - {"error":{"code":"invalid_audio","message":"Invalid or unsupported audio format: ..."}}` |
| Empty audio | 400 | not JSON: `MAI service returned an error: BadRequest - {"error":{"code":"no_audio_provided",...}}` |
| Classic mode with `cs` | 400 | `{"code":"InvalidArgument","message":"The specified locale is not supported.","innerError":{"code":"InvalidLocale",...}}` |
| Unknown api-version | 404 | `{"error":{"code":"404","message": "Resource not found"}}` |

Error bodies come in at least four shapes. The client reads the body as text,
tries JSON, and takes the first of `error.message`, `message`, `title`, or the
raw text (truncated) for the log. It never logs headers.

## Not reproduced

- **Kill switch (`disableLocalAuth=true`)**: not toggled during verification.
  Microsoft's docs say key requests then get **401**. The change can take
  minutes to hours to reach the gateway, in both directions, so the integration
  must keep working once the key is accepted again without a restart.
  Community reports also show the text "Key based authentication is disabled
  for this resource". The integration treats **401 and 403 the same way**: one
  clear log error, `HomeAssistantError`, a reauth prompt.
- **429**: not provoked (it would cost quota). Documented S0 quota for
  MAI-Transcribe is 600 requests per minute. The integration maps 429 to a
  short "rate limited" error and logs `Retry-After` if present.
- **403**: not observed. Handled like 401, except when the message mentions a
  quota (see below).
- **Quota used up**: not reproduced. A 403 or 429 whose message mentions "quota"
  (Azure's usual wording, for example "Out of call volume quota") is treated as
  a quota error: no reauth prompt, a repair issue instead, cleared by the next
  successful request.

## Connection test (added in 0.1.1)

The config flow, reauth and the **Test connection** button synthesize
"Test spojení." in `riff-16khz-16bit-mono-pcm` and transcribe it back. Live
result on 2026-12-14: Flash + MAI-Transcribe-2.5 took 591 ms TTS + 336 ms STT;
MAI-Voice-2.1 + MAI-Transcribe-2 took 1137 + 474 ms; both heard
"Test spojení.". An unknown STT model fails at the STT stage with the model
message; an unknown voice fails at the TTS stage with an empty 400.

## Integration rules derived from this file

1. TTS: regional host, MP3 `audio-24khz-48kbitrate-mono-mp3`, return
   `("mp3", bytes)`. XML-escape the text. Add `express-as` only when a style is
   set, and `prosody` only when a rate is set.
2. STT: buffer PCM up to 60 s, wrap with `wave`, POST multipart with
   `enhancedMode`, send the two-letter locale, read `combinedPhrases[0].text`.
3. Credential check: `GET voices/list` (regional). 200 → OK, 401/403 →
   `invalid_auth`, network error or 5xx → `cannot_connect`.
4. Map 401/403 → auth error (log once, start reauth), 429 → rate limited,
   other 4xx/5xx → generic error with the parsed message.

## Speaking speed (measured 2026-12-14)

A 53-word Czech reply (331 characters), `riff-16khz-16bit-mono-pcm`, words per
minute over the spoken part (leading and trailing silence excluded):

| Voice / setting | Duration | WPM |
|---|---|---|
| cs-CZ-Harper:MAI-Voice-2.1-Flash | 24.8 s | 130 |
| cs-CZ-Harper:MAI-Voice-2.1 | 27.3 s | 118 |
| cs-CZ-Grant:MAI-Voice-2.1-Flash | 21.9 s | 145 |
| cs-CZ-VlastaNeural (classic, for comparison) | 24.6 s | 135 |
| cs-CZ-AntoninNeural (classic, for comparison) | 21.3 s | 158 |
| Harper Flash, `prosody rate="+20%"` | 23.0 s | 140 |
| Harper Flash, `+30%` / `+40%` | 20.1 s | 160 |
| Harper Flash, `+50%` | 17.3 s | 186 |
| Harper Flash, `+70%` | 16.7 s | 193 |
| Harper Flash, `+100%` | 14.6 s | 220 |
| Harper Flash, style `customer_call_center` | 24.2 s | 134 |
| Harper Flash, style `agent` / `narrator` | 27.0 s | 119–120 |

- `<prosody rate>` is the only speed control. MAI has no separate speed
  parameter, and `voices/list` has no `WordsPerMinute` for MAI voices.
- The rate is not linear: `+100%` makes the reply 1.7 times faster, not 2
  times. `+30%` and `+40%` came out the same length, so the rate seems to be
  applied in steps.
- `<mstts:silence>` (Sentenceboundary, Comma, Leading, Tailing) had no
  measurable effect on MAI voices. Pauses stayed at about 3 s in total.
- Harper reads slower than Grant and has longer pauses. The `agent` and
  `narrator` styles slow her down further.
