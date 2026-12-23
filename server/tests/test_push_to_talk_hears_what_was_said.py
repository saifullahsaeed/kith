"""Push to talk: what the server does with a held key's worth of audio.

The window records, the server transcribes. The OpenRouter key lives in this process and must
never reach the renderer, so the audio comes here and this process calls OpenRouter's
`/audio/transcriptions` with the key it already holds — the same arrangement as every other
side-call (`services/scoring.py`).

What makes a transcript *good* here is not general accuracy, which every current model has. It
is the words a general model has never heard: his name, the project's name, the files and
identifiers on the table right now. "Kith" comes back as "kiss", `thread.tsx` as "thread TSX",
`openai_compat` as "open AI compat". So the request carries the vocabulary of this conversation
as hints, and most of these tests are about where that vocabulary comes from and that it
actually goes out.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field

import pytest
import requests
from apiflask import APIFlask

from kith.domain.chat import Config
from kith.infra.db import repositories as repo
from kith.services import conversations, voice

OPENROUTER = "https://openrouter.ai/api/v1"
KEY = "sk-or-v1-test-not-a-real-key"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64


def _config(base_url: str = OPENROUTER, api_key: str = KEY) -> Config:
    return Config(
        model="some/model",
        num_ctx=0,
        num_predict=0,
        system="",
        think=False,
        base_url=base_url,
        api_key=api_key,
    )


@dataclass
class _Sent:
    url: str = ""
    body: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    timeout: float | None = None


class _Answer:
    def __init__(
        self,
        status: int = 200,
        payload: dict | None = None,
        text: str = "",
        content: bytes = b"",
        headers: dict | None = None,
    ):
        self.status_code = status
        self._payload = payload if payload is not None else {"text": "hello"}
        self.text = text or str(self._payload)
        self.content = content
        self.headers = headers or {}

    def json(self):
        return self._payload


def _openrouter(monkeypatch, answer: _Answer | Exception | None = None) -> _Sent:
    """Stand in for OpenRouter and keep what was sent to it."""
    sent = _Sent()

    def post(url, json=None, headers=None, timeout=None, **_rest):
        sent.url, sent.body, sent.headers, sent.timeout = url, json or {}, headers or {}, timeout
        if isinstance(answer, Exception):
            raise answer
        return answer or _Answer()

    monkeypatch.setattr(voice.requests, "post", post)
    return sent


class TestTheRequestOpenRouterGets:
    def test_it_is_the_transcription_endpoint_on_the_configured_host(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert sent.url == f"{OPENROUTER}/audio/transcriptions"
        assert sent.body["model"] == voice.MODEL

    def test_the_audio_is_raw_base64_with_its_format_not_a_data_url(self, monkeypatch):
        """OpenRouter's STT guide: "Base64-encoded audio data (raw bytes, not a data URI)"."""
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert sent.body["input_audio"] == {"data": base64.b64encode(WAV).decode("ascii"), "format": "wav"}

    def test_the_key_goes_in_the_header_and_nowhere_else(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"])
        assert sent.headers["Authorization"] == f"Bearer {KEY}"
        assert KEY not in str(sent.body)

    def test_the_words_likely_to_be_said_go_with_it(self, monkeypatch):
        """The whole point of the hints. A list built and never sent is the failure this guards."""
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=["Kith", "thread.tsx", "openai_compat"])
        carried = str(sent.body.get("keyterms", "")) + str(sent.body.get("prompt", ""))
        for term in ("Kith", "thread.tsx", "openai_compat"):
            assert term in carried

    def test_no_hints_means_no_empty_hint_fields(self, monkeypatch):
        """An empty `keyterms: []` or `prompt: ""` is a parameter some providers validate."""
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert "keyterms" not in sent.body
        assert "prompt" not in sent.body

    def test_the_wait_is_bounded(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert sent.timeout is not None and sent.timeout <= 90


class TestWhatComesBack:
    def test_the_text_is_trimmed_and_the_receipt_kept(self, monkeypatch):
        _openrouter(
            monkeypatch,
            _Answer(payload={"text": "  open thread.tsx  ", "usage": {"seconds": 2.5, "cost": 0.0002}}),
        )
        heard = voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert heard.text == "open thread.tsx"
        assert heard.seconds == 2.5
        assert heard.cost == 0.0002
        assert heard.model == voice.MODEL
        assert heard.ms >= 0

    def test_nothing_heard_is_an_empty_string_not_an_error(self, monkeypatch):
        """Silence is a normal outcome. The window says "didn't catch that"; it is not a fault."""
        _openrouter(monkeypatch, _Answer(payload={"text": ""}))
        assert voice.transcribe(WAV, "wav", config=_config(), terms=[]).text == ""

    def test_a_refusal_says_what_openrouter_said(self, monkeypatch):
        _openrouter(
            monkeypatch, _Answer(status=400, payload={"error": {"message": "Unsupported audio format"}})
        )
        with pytest.raises(voice.CannotHear) as caught:
            voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert "Unsupported audio format" in str(caught.value)
        assert caught.value.status == 502

    def test_a_timeout_is_said_as_one(self, monkeypatch):
        _openrouter(monkeypatch, requests.exceptions.Timeout("read timed out"))
        with pytest.raises(voice.CannotHear) as caught:
            voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert caught.value.status == 504
        assert "too long" in str(caught.value).lower()

    def test_an_error_never_carries_the_key(self, monkeypatch):
        """Some hosts echo the request back in their error body. That body goes to the window."""
        _openrouter(monkeypatch, _Answer(status=401, payload={}, text=f"bad key {KEY}"))
        with pytest.raises(voice.CannotHear) as caught:
            voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert KEY not in str(caught.value)

    def test_without_an_openrouter_connection_it_says_so_before_trying(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        with pytest.raises(voice.CannotHear) as caught:
            voice.transcribe(
                WAV, "wav", config=_config(base_url="http://127.0.0.1:11434", api_key=""), terms=[]
            )
        assert caught.value.status == 409
        assert "OpenRouter" in str(caught.value)
        assert sent.url == ""


class TestTheWordsThisConversationUses:
    def test_his_name_is_always_one_of_them(self, db):
        """The word said most to him, and one no model has in its prior: "kiss", "kit", "Keith"."""
        assert voice.vocabulary(db, "")[0] == "Kith"

    def test_the_project_it_is_bound_to(self, db):
        chat = conversations.start(db, "hi")
        project = repo.projects.add_project(db, "engine-sim", directory="/Users/x/Kith/engine-sim")
        repo.conversations.set_project(db, chat["id"], project["id"])
        assert "engine-sim" in voice.vocabulary(db, chat["id"])

    def test_files_he_touched_here_by_name_not_by_path(self, db):
        chat = conversations.start(db, "hi")
        repo.touches.touch(
            db, chat["id"], "/Users/x/kith/ui/src/components/assistant-ui/thread.tsx", "read", "1:1"
        )
        repo.touches.touch(db, chat["id"], "/Users/x/kith/server/kith/llm/openai_compat.py", "wrote", "1:1")
        words = voice.vocabulary(db, chat["id"])
        assert "thread.tsx" in words
        assert "openai_compat.py" in words
        assert not any("/" in word for word in words)

    def test_identifiers_from_what_was_just_said(self, db):
        chat = conversations.start(db, "hi")
        conversations.record(
            db,
            chat["id"],
            "assistant",
            "I changed `RichComposerInput` and the `steerFromComposer` call; run `tsc -b` after. "
            "The waitress server reads KITH_UI_DIST from use_reloader.",
        )
        words = voice.vocabulary(db, chat["id"])
        for expected in ("RichComposerInput", "steerFromComposer", "tsc -b", "KITH_UI_DIST", "use_reloader"):
            assert expected in words
        # Ordinary words are not vocabulary: a model already knows "changed" and "server".
        for ordinary in ("changed", "server", "The", "after"):
            assert ordinary not in words

    def test_the_newest_words_win_when_there_are_too_many(self, db):
        chat = conversations.start(db, "hi")
        conversations.record(db, chat["id"], "user", " ".join(f"`old_name_{n}`" for n in range(200)))
        conversations.record(db, chat["id"], "user", "now `fresh_name` please")
        words = voice.vocabulary(db, chat["id"])
        assert len(words) <= voice.MAX_TERMS
        assert "fresh_name" in words

    def test_each_word_once(self, db):
        chat = conversations.start(db, "hi")
        conversations.record(db, chat["id"], "user", "`Kith` and `kith` and `thread.tsx` and `thread.tsx`")
        words = voice.vocabulary(db, chat["id"])
        assert [w.lower() for w in words].count("kith") == 1
        assert words.count("thread.tsx") == 1

    def test_an_unknown_conversation_is_just_his_name(self, db):
        assert voice.vocabulary(db, "no-such-conversation") == ["Kith"]


def _app():
    from kith.api.routes import api

    app = APIFlask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(api, url_prefix="/api")
    return app.test_client()


class TestTheRoute:
    @pytest.fixture(autouse=True)
    def _connected(self, monkeypatch):
        from kith.api.routes import voice as route

        monkeypatch.setattr(route, "default_config", lambda: _config())

    def test_audio_in_text_out(self, monkeypatch):
        _openrouter(monkeypatch, _Answer(payload={"text": "open thread.tsx", "usage": {"seconds": 1.2}}))
        response = _app().post("/api/voice/transcribe", data=WAV, content_type="audio/wav")
        assert response.status_code == 200
        body = response.get_json()
        assert body["text"] == "open thread.tsx"
        assert body["model"] == voice.MODEL
        assert isinstance(body["ms"], int)

    def test_the_conversation_lends_its_words(self, monkeypatch, db):
        from kith.api.routes import voice as route

        monkeypatch.setattr(route, "AGENT_DB_PATH", db)
        chat = conversations.start(db, "hi")
        conversations.record(db, chat["id"], "user", "look at `openai_compat`")
        sent = _openrouter(monkeypatch)
        _app().post(f"/api/voice/transcribe?conversation={chat['id']}", data=WAV, content_type="audio/wav")
        assert "openai_compat" in str(sent.body)

    def test_webm_from_a_media_recorder_is_named_as_webm(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        _app().post("/api/voice/transcribe", data=WAV, content_type="audio/webm;codecs=opus")
        assert sent.body["input_audio"]["format"] == "webm"

    def test_nothing_recorded_is_refused_without_a_call(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        response = _app().post("/api/voice/transcribe", data=b"", content_type="audio/wav")
        assert response.status_code == 400
        assert "nothing" in response.get_json()["error"].lower()
        assert sent.url == ""

    def test_something_that_is_not_audio_is_refused(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        response = _app().post("/api/voice/transcribe", data=b"{}", content_type="application/json")
        assert response.status_code == 415
        assert sent.url == ""

    def test_too_long_a_recording_is_refused_on_its_declared_size(self, monkeypatch):
        sent = _openrouter(monkeypatch)
        response = _app().post(
            "/api/voice/transcribe", data=b"\x00" * (voice.MAX_AUDIO_BYTES + 1), content_type="audio/wav"
        )
        assert response.status_code == 413
        assert sent.url == ""

    def test_a_failure_is_an_honest_error_with_its_status(self, monkeypatch):
        _openrouter(monkeypatch, requests.exceptions.ConnectionError("offline"))
        response = _app().post("/api/voice/transcribe", data=WAV, content_type="audio/wav")
        assert response.status_code == 502
        assert response.get_json()["error"]


MP3 = b"ID3\x04\x00" + b"\x00" * 32


class TestHisVoice:
    """The other direction: his reply as sound, on the same key, for a voice call."""

    def test_it_is_the_speech_endpoint_asked_for_mp3_in_a_voice_it_has(self, monkeypatch):
        sent = _openrouter(monkeypatch, _Answer(content=MP3, headers={"Content-Type": "audio/mpeg"}))
        spoken = voice.speak("Done. The build passes.", config=_config(), voice="leo")
        assert sent.url == f"{OPENROUTER}/audio/speech"
        assert sent.body == {
            "model": voice.SPEECH_MODEL,
            "input": "Done. The build passes.",
            "voice": "leo",
            "response_format": "mp3",
        }
        assert sent.headers["Authorization"] == f"Bearer {KEY}"
        assert (spoken.audio, spoken.mime, spoken.voice) == (MP3, "audio/mpeg", "leo")

    def test_a_voice_it_does_not_have_is_the_default_one(self, monkeypatch):
        sent = _openrouter(monkeypatch, _Answer(content=MP3))
        voice.speak("Hello.", config=_config(), voice="someone-else")
        assert sent.body["voice"] == voice.voices()[0]

    def test_nothing_to_say_and_too_much_are_refused_without_a_call(self, monkeypatch):
        sent = _openrouter(monkeypatch, _Answer(content=MP3))
        with pytest.raises(voice.CannotHear) as nothing:
            voice.speak("   ", config=_config())
        with pytest.raises(voice.CannotHear) as too_much:
            voice.speak("a" * (voice.MAX_SPOKEN_CHARS + 1), config=_config())
        assert (nothing.value.status, too_much.value.status) == (400, 413)
        assert sent.url == ""

    def test_without_an_openrouter_connection_it_says_so_before_trying(self, monkeypatch):
        sent = _openrouter(monkeypatch, _Answer(content=MP3))
        with pytest.raises(voice.CannotHear) as refused:
            voice.speak("Hello.", config=_config(base_url="http://localhost:11434/v1", api_key=""))
        assert refused.value.status == 409
        assert sent.url == ""

    def test_a_refusal_never_carries_the_key_and_silence_is_a_failure(self, monkeypatch):
        _openrouter(monkeypatch, _Answer(status=401, payload={"error": {"message": f"bad key {KEY}"}}))
        with pytest.raises(voice.CannotHear) as refused:
            voice.speak("Hello.", config=_config())
        assert KEY not in str(refused.value)
        _openrouter(monkeypatch, _Answer(content=b""))
        with pytest.raises(voice.CannotHear) as silent:
            voice.speak("Hello.", config=_config())
        assert silent.value.status == 502


class TestTheSpeakingRoutes:
    @pytest.fixture(autouse=True)
    def _connected(self, monkeypatch):
        from kith.api.routes import voice as route

        monkeypatch.setattr(route, "default_config", lambda: _config())

    def test_text_in_audio_out(self, monkeypatch):
        sent = _openrouter(monkeypatch, _Answer(content=MP3, headers={"Content-Type": "audio/mpeg"}))
        response = _app().post("/api/voice/speak", json={"text": "Done.", "voice": "sal"})
        assert response.status_code == 200
        assert response.mimetype == "audio/mpeg"
        assert response.data == MP3
        assert response.headers["Cache-Control"] == "no-store"
        assert sent.body["voice"] == "sal"

    def test_a_failure_is_json_with_a_sentence_and_its_status(self, monkeypatch):
        _openrouter(monkeypatch, requests.exceptions.ConnectionError("offline"))
        response = _app().post("/api/voice/speak", json={"text": "Done."})
        assert response.status_code == 502
        assert response.get_json()["error"]

    def test_the_voices_on_offer_and_whether_any_can_be_used(self, monkeypatch):
        from kith.api.routes import voice as route

        body = _app().get("/api/voice/voices").get_json()
        assert body["available"] is True
        assert body["voices"] == list(voice.voices())
        assert body["default"] == voice.voices()[0]
        monkeypatch.setattr(route, "default_config", lambda: _config(base_url="http://localhost:11434/v1"))
        assert _app().get("/api/voice/voices").get_json()["available"] is False


class TestHeIsToldItWasSaidAloud:
    def test_a_spoken_turn_says_so_beside_the_clock_and_a_typed_one_does_not(self, db):
        from kith.kernel import session_context
        from kith.services import memory_context

        assert "aloud" not in memory_context.presence_block(db)
        with session_context.spoken(True):
            block = memory_context.presence_block(db)
        assert "He said this aloud, in a voice call" in block
        assert "read out" in block
        with session_context.spoken(False):
            assert "aloud" not in memory_context.presence_block(db)
        assert session_context.said_aloud() is False
