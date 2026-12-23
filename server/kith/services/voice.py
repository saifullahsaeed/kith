"""Voice: a recording in, the words that were said out — and his words out loud.

The window records and this process transcribes, because the OpenRouter key lives here and must
never reach the renderer. It is one call to OpenRouter's `/audio/transcriptions` on the key the
person already configured — no new secret, no new provider — the same shape as the scorer in
`services/scoring.py`.

**What "good" means here.** Every current speech model is accurate on ordinary speech. Where
they fail is the words that are only ever said to *him*: his name ("kiss", "kit", "Keith"), the
project ("engine sim"), the files and identifiers on the table ("thread TSX", "open AI compat").
So the request carries this conversation's vocabulary — :func:`vocabulary` — as hints. It is
built fresh from what is already recorded (the project the chat is bound to, the files touched
in it, the identifiers in its last few messages), so there is nothing to maintain and nothing
to configure.

**No rewriting pass.** The transcript is what was said, not a model's tidy paraphrase of it: the
reader is Kith, a model that reads casual speech fine, and a second model "improving" the prompt
on the way is a second place for the meaning to drift, plus a second wait. The person sees the
words before they go.
"""

from __future__ import annotations

import base64
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import requests

from kith.domain import connection
from kith.domain.tuning import for_key
from kith.services import tuning

#: The speech model, chosen on a measurement rather than the catalogue (2026-12-04): ten of
#: OpenRouter's 33 speech models, eight clips recorded the way the window records (a fake mic in
#: Chromium → MediaRecorder → 16 kHz WAV; three voices, three with fan-and-hum noise at 8 dB SNR)
#: plus three seconds of room tone, each with and without this conversation's hints.
#:
#: * With hints it got 38 of 38 technical terms (`thread.tsx`, `RichComposerInput`, `tsc -b`,
#:   `openai_compat.py`, `KITH_UI_DIST`, `steerFromComposer`, `server/data`, `engine-sim`, "Kith"),
#:   noisy clips word-for-word the same as clean ones; without hints, 21. Every model roughly
#:   doubled with hints, which is the measurement that says the hints are worth building.
#: * Fastest of the accurate ones: 1.5 s median round trip for 6–10 s of speech (voxtral-mini-3.0,
#:   also 38/38, 1.75 s; gemini-3.5-transcribe 38/38 at 3.5 s).
#: * $0.0058 a minute — a tenth of a cent for a ten-second message.
#: * Silence came back empty. gpt-4o-transcribe turned the same room tone into a line of Arabic.
#:
#: This is the default, and only that: the model is a setting (`voice_hear_model`), because not
#: everyone wants to pay for this one or for any. The literal is the setting's own default, so
#: there is one copy of it. OpenAI's transcribe models refuse `keyterms` and `prompt` together
#: (HTTP 400), which is why :func:`transcribe` asks again with fewer hints when it is refused.
MODEL = str(for_key("voice_hear_model").default)

#: The most audio one request may carry: five minutes of 16 kHz mono 16-bit WAV, which is what
#: the window sends, plus room for the header. Base64 makes the JSON a third bigger again, and
#: OpenRouter only takes JSON past 25 MB on two providers, so this is also what keeps a request
#: valid everywhere.
MAX_AUDIO_BYTES = 5 * 60 * 16_000 * 2 + 4096

#: Container types a recording may arrive as, by the `Content-Type` it was sent with, mapped to
#: the `format` OpenRouter wants. The window sends WAV; the rest are what a `MediaRecorder` or an
#: uploaded file produces, accepted because rejecting them would only move the conversion.
FORMATS: dict[str, str] = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/flac": "flac",
}

#: How many hint terms go out. Providers cap keyterms differently (Deepgram by total tokens,
#: AssemblyAI at six words a term), and a hint list is only useful while it is short enough to
#: be specific: forty is every file and identifier a conversation is plausibly about right now.
MAX_TERMS = 40

#: His name, first, always. It is the word said to him most and the one no model has a prior for.
NAME = "Kith"

#: The newest prose messages read for identifiers. Older ones are what the conversation *was*
#: about; what someone is about to say is about what is on screen.
_RECENT_MESSAGES = 8
_RECENT_FILES = 20

_FENCED = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]{2,48})`")
#: camelCase / PascalCase with at least one inner capital: `RichComposerInput`, `steerFromComposer`.
_CAMEL = re.compile(r"\b[A-Za-z][a-z0-9]+[A-Z][A-Za-z0-9]*\b")
#: snake_case and SCREAMING_SNAKE: `use_reloader`, `KITH_UI_DIST`.
_SNAKE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
#: A file named in prose: `thread.tsx`, `openai_compat.py`.
_FILE = re.compile(
    r"\b[\w-]+\.(?:py|tsx?|jsx?|mjs|cjs|md|json|css|scss|html|ya?ml|toml|sh|sql|rs|go|swift|kt|java|rb|txt|lock)\b"
)
_CONVERSATION_ID = re.compile(r"^[\w-]{1,80}$")


class CannotHear(Exception):
    """A transcription that could not happen, with the HTTP status the route should answer.

    The message is shown in the window as it is, so it is written for the person, and it never
    carries the key: some hosts echo the request in their error body.
    """

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Heard:
    text: str
    model: str
    #: Round trip to OpenRouter, measured here.
    ms: int
    #: Audio length as billed, when the provider says.
    seconds: float | None = None
    cost: float | None = None


def connected(config) -> bool:
    """Whether there is anything to hear or speak *with*: an OpenRouter key on this install."""
    return bool(config.api_key and connection.is_openrouter(config.base_url))


def hear_model() -> str:
    """The speech-to-text model in use, or "" when voice input has been turned off."""
    return str(tuning.value("voice_hear_model")).strip()


def speak_model() -> str:
    """The text-to-speech model in use, or "" when replies are left to the system's voice."""
    return str(tuning.value("voice_speak_model")).strip()


def voices() -> tuple[str, ...]:
    """The voices the window may ask for, first the one used when it asks for none.

    They are the text-to-speech model's own names, so they are set beside it. None listed means
    the model is not told which, and uses its own.
    """
    listed = [one.strip() for one in str(tuning.value("voice_speak_voices")).split(",")]
    return tuple(dict.fromkeys(one for one in listed if one))


def available(config) -> bool:
    """Whether he can be spoken to: an OpenRouter key, and a model set to do the hearing."""
    return connected(config) and bool(hear_model())


def can_speak(config) -> bool:
    """Whether a reply can be spoken in a voice of his own."""
    return connected(config) and bool(speak_model())


#: How few hints each model was last seen to take: 0 both kinds, 1 the `prompt` alone, 2 none.
#: Learned from its refusals, and only for as long as this process runs.
_TAKES: dict[str, int] = {}


def format_of(mimetype: str) -> str:
    """OpenRouter's `format` for a request's content type, or "" when it is not audio we take."""
    return FORMATS.get((mimetype or "").split(";")[0].strip().lower(), "")


def transcribe(
    audio: bytes, fmt: str, *, config, terms: Sequence[str], model: str = "", timeout: float = 60
) -> Heard:
    """The words in ``audio``. Raises :class:`CannotHear` for every way that can fail.

    An empty ``text`` is not a failure: it is what silence, or a mumble the model would not
    commit to, honestly transcribes to, and the window says so in its own words.
    """
    if not connected(config):
        raise CannotHear(
            "Voice goes through OpenRouter, and this install isn't connected to OpenRouter. "
            "Add an OpenRouter key in Settings to talk to him.",
            409,
        )
    model = model or hear_model()
    if not model:
        raise CannotHear(
            "Voice input is turned off: no speech-to-text model is set. "
            "Settings, Conversation, Voice models turns it back on.",
            409,
        )
    recording: dict = {
        "model": model,
        "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": fmt},
    }
    hints = [term for term in terms if term]
    # Both, because providers read different ones: `keyterms` is the structured boost (Deepgram,
    # AssemblyAI, ElevenLabs, Mistral, OpenAI's newer models), and `prompt` is what OpenAI, Groq
    # and Together forward. Neither is an instruction — the docs say "context hint" — so a list
    # of words is exactly the right shape for both.
    #
    # The model is whichever one was set, and some refuse what others want: OpenAI's transcribe
    # models answer 400 to the two together. So a refusal is asked again with the `prompt` alone,
    # and then with no hints at all — a transcript without hints, never one that failed over
    # them.
    attempts: list[dict] = [recording]
    if hints:
        attempts = [
            {**recording, "keyterms": hints, "prompt": prompt_for(hints)},
            {**recording, "prompt": prompt_for(hints)},
            recording,
        ]
    # Where this model took it last time is where it is asked first: the refusal is a whole
    # upload of the recording, and he is waiting on every one of them.
    first = min(_TAKES.get(model, 0), len(attempts) - 1)
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
        **connection.attribution(config.base_url),
    }
    url = f"{config.base_url.rstrip('/')}/audio/transcriptions"
    started = time.monotonic()
    try:
        took = first
        response = requests.post(url, json=attempts[took], headers=headers, timeout=timeout)
        while response.status_code == 400 and took + 1 < len(attempts):
            took += 1
            response = requests.post(url, json=attempts[took], headers=headers, timeout=timeout)
        if hints and response.status_code == 200:
            _TAKES[model] = took
    except requests.exceptions.Timeout as exc:
        raise CannotHear("OpenRouter took too long to transcribe that. Try again.", 504) from exc
    except requests.exceptions.RequestException as exc:
        raise CannotHear("Couldn't reach OpenRouter to transcribe that. Check the connection.", 502) from exc
    ms = int((time.monotonic() - started) * 1000)

    if response.status_code != 200:
        reason = _reason(response).replace(config.api_key, "…") if config.api_key else _reason(response)
        raise CannotHear(f"OpenRouter couldn't transcribe that ({response.status_code}): {reason}", 502)
    try:
        payload = response.json()
    except ValueError as exc:
        raise CannotHear("OpenRouter answered with something that wasn't a transcript.", 502) from exc

    usage = payload.get("usage") if isinstance(payload, dict) else None
    usage = usage if isinstance(usage, dict) else {}
    return Heard(
        text=str((payload or {}).get("text") or "").strip(),
        model=model,
        ms=ms,
        seconds=_number(usage.get("seconds")),
        cost=_number(usage.get("cost")),
    )


#: The voice he speaks in during a voice call, measured the same way the speech-to-text model was
#: (2026-12-23, one 96-character sentence, one run each, through this install's own key):
#:
#: * `x-ai/grok-voice-tts-1.0` — first byte in 0.8 s, all of it in 1.2 s, $15 per million
#:   characters: a four-sentence answer is about half a cent.
#: * `elevenlabs/eleven-flash-v2.5` 1.2 s / 1.4 s at $40; `mistralai/voxtral-mini-tts-2603`
#:   1.2 s / 1.8 s at $16; `google/gemini-3.8-flash-lite-tts` 1.0 s / 1.8 s (PCM only — it
#:   refuses mp3); `hexgrad/kokoro-82m` 3.3 s / 3.8 s at $0.99.
#:
#: The wait is what a call is made of — it comes on top of the turn itself — so the fastest one
#: is the default. Both are settings (`voice_speak_model`, `voice_speak_voices`) and these are
#: their defaults: a voice is the model's own name for it, so a change of model is a change to
#: the voices too. See :func:`speak_model` and :func:`voices`.
SPEECH_MODEL = str(for_key("voice_speak_model").default)

#: The most text one request may carry. The window sends a sentence or three at a time so the
#: first words start while the rest are still being made; this is the ceiling, not the habit.
MAX_SPOKEN_CHARS = 2000


@dataclass(frozen=True)
class Spoken:
    audio: bytes
    #: As OpenRouter named it — `audio/mpeg` for the mp3 asked for.
    mime: str
    model: str
    voice: str
    ms: int


def speak(text: str, *, config, voice: str = "", model: str = "", timeout: float = 30) -> Spoken:
    """``text`` as speech, in one of :func:`voices`. Raises :class:`CannotHear` when it cannot.

    The same arrangement as :func:`transcribe`, the other way round: the key stays in this
    process, and the window gets audio it can play. mp3, because every browser decodes it and it
    is a tenth the size of the PCM the endpoint sends by default.
    """
    if not connected(config):
        raise CannotHear(
            "His voice goes through OpenRouter, and this install isn't connected to OpenRouter.", 409
        )
    model = model or speak_model()
    if not model:
        raise CannotHear("No text-to-speech model is set, so replies are read in the system's voice.", 409)
    said = text.strip()
    if not said:
        raise CannotHear("Nothing to say.", 400)
    if len(said) > MAX_SPOKEN_CHARS:
        raise CannotHear("That is too much to say in one go.", 413)
    known = voices()
    chosen = voice if voice in known else (known[0] if known else "")
    headers = {
        "Authorization": f"Bearer {config.api_key}",
        "Content-Type": "application/json",
        **connection.attribution(config.base_url),
    }
    url = f"{config.base_url.rstrip('/')}/audio/speech"
    body = {"model": model, "input": said, "response_format": "mp3", **({"voice": chosen} if chosen else {})}
    started = time.monotonic()
    try:
        response = requests.post(url, json=body, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout as exc:
        raise CannotHear("OpenRouter took too long to speak that.", 504) from exc
    except requests.exceptions.RequestException as exc:
        raise CannotHear("Couldn't reach OpenRouter to speak that. Check the connection.", 502) from exc
    ms = int((time.monotonic() - started) * 1000)
    if response.status_code != 200:
        reason = _reason(response).replace(config.api_key, "…") if config.api_key else _reason(response)
        raise CannotHear(f"OpenRouter couldn't speak that ({response.status_code}): {reason}", 502)
    audio = response.content
    if not audio:
        raise CannotHear("OpenRouter answered with no sound.", 502)
    mime = str(response.headers.get("Content-Type") or "audio/mpeg").split(";")[0].strip() or "audio/mpeg"
    return Spoken(audio=audio, mime=mime, model=model, voice=chosen, ms=ms)


def prompt_for(terms: Sequence[str]) -> str:
    """The hint list as a `prompt`: names, comma-separated, the way OpenAI's own guide spells
    vocabulary for its transcription models. Not a sentence of instructions — a prompt is read as
    the transcript's preceding text, and an instruction there is transcribed, not obeyed."""
    return ", ".join(terms)


def vocabulary(agent_db: Path, conversation_id: str) -> list[str]:
    """The words this conversation is likely to have spoken in it, newest first, at most
    :data:`MAX_TERMS`, each once.

    His name, then the project the chat is bound to, then identifiers from the last few
    messages, then the files touched in it. All of it is read from what is already recorded,
    and every source is best-effort: a hint list that could not be built is a transcript
    without hints, never a transcript that failed.
    """
    words: list[str] = [NAME]
    if conversation_id and _CONVERSATION_ID.match(conversation_id):
        words += _project_words(agent_db, conversation_id)
        words += _message_words(conversation_id)
        words += _file_words(agent_db, conversation_id)

    seen: set[str] = set()
    out: list[str] = []
    for word in words:
        word = word.strip()
        key = word.lower()
        if len(word) < 2 or key in seen or word.isdigit():
            continue
        seen.add(key)
        out.append(word)
        if len(out) >= MAX_TERMS:
            break
    return out


def _project_words(agent_db: Path, conversation_id: str) -> list[str]:
    from kith.infra.db import repositories as repo

    try:
        project_id = repo.conversations.project_of(agent_db, conversation_id)
        project = repo.projects.get_project(agent_db, project_id) if project_id else None
    except Exception:
        return []
    if not project:
        return []
    words = [str(project.get("name") or "")]
    folder = str(project.get("directory") or "")
    if folder:
        words.append(Path(folder).name)
    return words


def _message_words(conversation_id: str) -> list[str]:
    from kith.services import conversations

    try:
        recent = conversations.messages(conversation_id)[-_RECENT_MESSAGES:]
    except Exception:
        return []
    words: list[str] = []
    for message in reversed(recent):
        words += identifiers(str(message.get("content") or ""))
    return words


def _file_words(agent_db: Path, conversation_id: str) -> list[str]:
    from kith.infra.db import repositories as repo

    try:
        rows = repo.touches.touched_files(agent_db, conversation_id, _RECENT_FILES)
    except Exception:
        return []
    return [Path(str(row.get("path") or "")).name for row in reversed(rows)]


def identifiers(text: str) -> list[str]:
    """The words in ``text`` a speech model will not have in its prior, in order of appearance.

    Inline code as written, then anything shaped like code — camelCase, snake_case, a file name.
    Fenced blocks are skipped: one pasted file would fill the whole list with names nobody is
    about to say, and push out the ones they are.
    """
    prose = _FENCED.sub(" ", text)
    found: list[tuple[int, str]] = []
    for match in _INLINE_CODE.finditer(prose):
        span = match.group(1).strip()
        if len(span.split()) <= 4:
            found.append((match.start(), span))
    for pattern in (_FILE, _SNAKE, _CAMEL):
        found += [(match.start(), match.group(0)) for match in pattern.finditer(prose)]
    found.sort(key=lambda pair: pair[0])
    return [word for _at, word in found]


def _reason(response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])[:300]
        if isinstance(error, str) and error:
            return error[:300]
    return (getattr(response, "text", "") or "no detail")[:300]


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
