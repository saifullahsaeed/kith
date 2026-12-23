"""Which models hear him and speak for him is his to choose — and to turn off.

They were three constants. He asked for settings, and gave the reason: this is open source, and
not everyone running it wants to pay for a speech model, or for these three, or to have a
microphone feature at all. So each is a setting whose blank means *off*, and off has to be real:

- no speech-to-text model is no voice input — a recording is refused with a sentence that says
  it was turned off, not that OpenRouter is missing — and no call either, because “allow” and
  “deny” on a call are heard through it;
- no text-to-speech model leaves replies to the system's voice;
- no call model leaves voice mode on the slower way, where the only model thinking is the one
  he chats with.

And a model that is not the one this was measured on must still work where it can: the hints
that one model wants and another refuses are dropped rather than failing the transcript, and a
voice name is sent only when one was listed.
"""

from __future__ import annotations

import pytest
from apiflask import APIFlask

from kith.domain.chat import Config
from kith.services import tuning, voice, voice_line

OPENROUTER = "https://openrouter.ai/api/v1"
KEY = "sk-or-v1-test-not-a-real-key"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64
MP3 = b"ID3\x04\x00" + b"\x00" * 32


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


class _Answer:
    def __init__(self, status: int = 200, payload: dict | None = None, content: bytes = b""):
        self.status_code = status
        self._payload = payload if payload is not None else {"text": "hello"}
        self.text = str(self._payload)
        self.content = content
        self.headers = {"Content-Type": "audio/mpeg"} if content else {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _nothing_learned():
    """What a model was seen to take is remembered for the process: not from one test to the next."""
    voice._TAKES.clear()
    yield
    voice._TAKES.clear()


@pytest.fixture
def openrouter(monkeypatch):
    """Stand in for OpenRouter: answers in turn, the last one for good, and keeps every body."""
    bodies: list[dict] = []
    answers: list[_Answer] = [_Answer()]

    def post(url, json=None, headers=None, timeout=None, **_rest):
        bodies.append(json or {})
        return answers[min(len(bodies), len(answers)) - 1]

    monkeypatch.setattr(voice.requests, "post", post)
    return bodies, answers


def _app(monkeypatch, config: Config | None = None):
    from kith.api.routes import api
    from kith.api.routes import voice as route

    monkeypatch.setattr(route, "default_config", lambda: config or _config())
    app = APIFlask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(api, url_prefix="/api")
    return app.test_client()


class TestTheModelThatHears:
    def test_the_one_set_is_the_one_asked(self, openrouter):
        bodies, _ = openrouter
        tuning.apply({"voice_hear_model": "mistralai/voxtral-mini-3.0"})
        heard = voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert bodies[0]["model"] == heard.model == "mistralai/voxtral-mini-3.0"

    def test_untouched_it_is_the_one_that_was_measured(self, openrouter):
        bodies, _ = openrouter
        voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert bodies[0]["model"] == voice.MODEL == "assemblyai/universal-3-6-pro"

    def test_blank_is_voice_input_turned_off_and_says_so(self, openrouter):
        bodies, _ = openrouter
        tuning.apply({"voice_hear_model": "  "})
        with pytest.raises(voice.CannotHear) as off:
            voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"])
        assert off.value.status == 409
        assert "turned off" in str(off.value) and "OpenRouter" not in str(off.value)
        assert bodies == []

    def test_a_model_that_refuses_the_two_hints_together_is_asked_with_one(self, openrouter):
        """OpenAI's transcribe models answer 400 to `keyterms` with `prompt`."""
        bodies, answers = openrouter
        answers[:] = [
            _Answer(400, {"error": {"message": "keyterms and prompt"}}),
            _Answer(payload={"text": "ok"}),
        ]
        heard = voice.transcribe(WAV, "wav", config=_config(), terms=["Kith", "thread.tsx"])
        assert heard.text == "ok"
        assert "keyterms" in bodies[0] and "prompt" in bodies[0]
        assert "keyterms" not in bodies[1] and "thread.tsx" in bodies[1]["prompt"]

    def test_and_one_that_refuses_any_hint_is_asked_with_none(self, openrouter):
        bodies, answers = openrouter
        answers[:] = [_Answer(400, {}), _Answer(400, {}), _Answer(payload={"text": "ok"})]
        assert voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"]).text == "ok"
        assert len(bodies) == 3 and "prompt" not in bodies[2] and "keyterms" not in bodies[2]

    def test_what_it_took_is_remembered_so_the_next_recording_is_one_request(self, openrouter):
        """The refusal is a whole upload, and he is waiting on it."""
        bodies, answers = openrouter
        answers[:] = [_Answer(400, {}), _Answer(payload={"text": "ok"})]
        voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"])
        del bodies[:]
        answers[:] = [_Answer(payload={"text": "again"})]
        assert voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"]).text == "again"
        assert len(bodies) == 1 and "keyterms" not in bodies[0] and "prompt" in bodies[0]
        # Learned for that model only.
        tuning.apply({"voice_hear_model": "another/model"})
        voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"])
        assert "keyterms" in bodies[-1]

    def test_a_refusal_that_is_not_about_the_request_is_not_asked_again(self, openrouter):
        bodies, answers = openrouter
        answers[:] = [_Answer(402, {"error": {"message": "no credit"}})]
        with pytest.raises(voice.CannotHear):
            voice.transcribe(WAV, "wav", config=_config(), terms=["Kith"])
        assert len(bodies) == 1

    def test_nothing_to_hint_with_is_one_request_even_when_refused(self, openrouter):
        bodies, answers = openrouter
        answers[:] = [_Answer(400, {})]
        with pytest.raises(voice.CannotHear):
            voice.transcribe(WAV, "wav", config=_config(), terms=[])
        assert len(bodies) == 1


class TestTheModelThatSpeaks:
    def test_the_one_set_speaks_in_the_first_of_the_voices_set_with_it(self, openrouter):
        bodies, answers = openrouter
        answers[:] = [_Answer(content=MP3)]
        tuning.apply(
            {"voice_speak_model": "hexgrad/kokoro-82m", "voice_speak_voices": " af_heart, am_adam ,af_heart"}
        )
        assert voice.voices() == ("af_heart", "am_adam")
        spoken = voice.speak("Done.", config=_config(), voice="rex")
        assert bodies[0]["model"] == spoken.model == "hexgrad/kokoro-82m"
        # `rex` belonged to the model before it: not one of this one's, so its own first.
        assert bodies[0]["voice"] == "af_heart"

    def test_no_voices_listed_leaves_the_choice_to_the_model(self, openrouter):
        bodies, answers = openrouter
        answers[:] = [_Answer(content=MP3)]
        tuning.apply({"voice_speak_voices": ""})
        voice.speak("Done.", config=_config(), voice="rex")
        assert "voice" not in bodies[0]

    def test_blank_leaves_replies_to_the_systems_voice(self, openrouter, monkeypatch):
        bodies, _ = openrouter
        tuning.apply({"voice_speak_model": ""})
        with pytest.raises(voice.CannotHear) as off:
            voice.speak("Done.", config=_config())
        assert off.value.status == 409 and bodies == []
        served = _app(monkeypatch).get("/api/voice/voices").get_json()
        # Not speaking is not the same as not hearing: the mic and the call are untouched.
        assert (served["available"], served["hear"], served["line"]) == (False, True, True)


class _Far:
    def __init__(self):
        self.url = ""
        self.sent: list[dict] = []

    def connect(self, url, headers):
        self.url = url
        return self

    def send(self, event):
        self.sent.append(event)

    def recv(self, wait):
        return None

    def close(self):
        pass


class TestTheModelACallIsOn:
    @pytest.fixture
    def far(self, monkeypatch):
        far = _Far()
        real = voice_line.Line
        monkeypatch.setattr(voice_line, "Line", lambda **given: real(**{**given, "connect": far.connect}))
        yield far
        voice_line.end_all()

    def _dialled(self, far: _Far) -> dict:
        import time

        deadline = time.monotonic() + 2
        while not far.sent and time.monotonic() < deadline:
            time.sleep(0.005)
        return far.sent[0]["session"]

    def test_it_is_placed_on_the_model_set_in_the_voice_set(self, far):
        tuning.apply({"voice_call_model": "openai/gpt-realtime-mini 2", "voice_call_voice": "cedar"})
        line = voice_line.place(_config())
        session = self._dialled(far)
        # Whatever was typed is one query value, never a second parameter.
        assert far.url == "wss://openrouter.ai/api/alpha/realtime?model=openai/gpt-realtime-mini%202"
        assert session["audio"]["output"]["voice"] == "cedar"
        assert line.model == "openai/gpt-realtime-mini 2"

    def test_a_call_keeps_the_model_it_was_placed_on(self, far):
        line = voice_line.place(_config())
        tuning.apply({"voice_call_model": "another/model"})
        assert line.model == voice_line.MODEL == "openai/gpt-realtime-2.1"

    def test_no_voice_named_leaves_it_to_the_model(self, far):
        tuning.apply({"voice_call_voice": ""})
        voice_line.place(_config())
        assert "voice" not in self._dialled(far)["audio"]["output"]

    def test_blank_is_no_live_call_and_says_it_was_turned_off(self, far, monkeypatch):
        tuning.apply({"voice_call_model": ""})
        client = _app(monkeypatch)
        refused = client.post("/api/voice/line", json={})
        assert refused.status_code == 409
        assert "turned off" in refused.get_json()["error"] and "OpenRouter" not in refused.get_json()["error"]
        served = client.get("/api/voice/voices").get_json()
        assert (served["line"], served["hear"], served["connected"]) == (False, True, True)
        assert served["models"]["call"] == ""
        assert far.sent == []

    def test_voice_input_turned_off_turns_the_call_off_with_it(self, far, monkeypatch):
        """“Allow” and “deny” on a call are heard by the speech-to-text model. A call without it
        would read a permission out and never hear the answer."""
        tuning.apply({"voice_hear_model": ""})
        client = _app(monkeypatch)
        assert client.post("/api/voice/line", json={}).status_code == 409
        served = client.get("/api/voice/voices").get_json()
        assert (served["hear"], served["line"]) == (False, False)
        assert served["models"] == {"hear": "", "speak": voice.SPEECH_MODEL, "call": voice_line.MODEL}

    def test_without_openrouter_nothing_is_on_whatever_is_set(self, far, monkeypatch):
        served = (
            _app(monkeypatch, _config(base_url="http://localhost:11434/v1"))
            .get("/api/voice/voices")
            .get_json()
        )
        assert (served["connected"], served["available"], served["hear"], served["line"]) == (False,) * 4


class TestTheyAreSettingsHeCanFind:
    def test_they_are_one_group_of_the_settings_the_window_draws(self):
        group = next(one for one in tuning.snapshot()["groups"] if one["key"] == "voice")
        assert [knob["key"] for knob in group["settings"]] == [
            "voice_hear_model",
            "voice_call_model",
            "voice_call_voice",
            "voice_speak_model",
            "voice_speak_voices",
        ]
        # Each says what blank does, because blank is the off switch.
        for knob in group["settings"]:
            assert "Blank" in knob["help"] or knob["key"] == "voice_speak_voices"
