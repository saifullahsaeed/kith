"""Voice: a recording transcribed, a reply spoken, and the call — all on the key this server holds."""

from __future__ import annotations

import json

from flask import Response, jsonify, request

from kith.api.blueprint import api
from kith.config import default_config
from kith.services import voice, voice_line
from kith.settings import AGENT_DB_PATH


@api.post("/voice/transcribe")
@api.doc(
    summary="The words in a recording",
    description=(
        "The body is the audio itself, with its type as `Content-Type` (`audio/wav` from the "
        "window; webm, ogg, mp3, m4a and flac are taken too). `conversation` names the chat it "
        "was said in, whose project, files and recent identifiers go to the speech model as "
        "hints. Answers `{text, model, ms, seconds}`; `text` is empty when nothing was heard. "
        "Errors carry a sentence meant for the person: 400 nothing recorded, 409 no OpenRouter "
        "connection, 413 longer than five minutes, 415 not audio, 502/504 OpenRouter failed."
    ),
)
def voice_transcribe():
    # The declared size first, so five minutes' worth of anything is refused before it is read.
    declared = request.content_length
    if declared is not None and declared > voice.MAX_AUDIO_BYTES:
        return jsonify(
            {"error": "That recording is longer than five minutes, which is as long as one can be."}
        ), 413
    fmt = voice.format_of(request.mimetype)
    if not fmt:
        return jsonify(
            {"error": f"That isn't audio this can transcribe ({request.mimetype or 'no type'})."}
        ), 415
    audio = request.get_data(cache=False)
    if len(audio) > voice.MAX_AUDIO_BYTES:
        return jsonify(
            {"error": "That recording is longer than five minutes, which is as long as one can be."}
        ), 413
    if not audio:
        return jsonify({"error": "Nothing was recorded."}), 400

    terms = voice.vocabulary(AGENT_DB_PATH, (request.args.get("conversation") or "").strip())
    try:
        heard = voice.transcribe(audio, fmt, config=default_config(), terms=terms)
    except voice.CannotHear as failed:
        return jsonify({"error": str(failed)}), failed.status
    return jsonify({"text": heard.text, "model": heard.model, "ms": heard.ms, "seconds": heard.seconds})


@api.get("/voice/voices")
@api.doc(
    summary="The voices he can speak in",
    description=(
        "Answers `{available, voices, default, model, hear, line, connected, models}`. "
        "`available` is whether replies can be spoken in a voice of his own; false, the window "
        "reads them in the system's voice. `hear` is whether a recording can be transcribed, and "
        "`line` whether a call can be placed (`POST /voice/line`). Each is false without an "
        "OpenRouter connection (`connected`) or when its model has been left blank in the "
        "settings: `models` is `{hear, speak, call}` as set, so the window can tell turned off "
        "from not connected."
    ),
)
def voice_voices():
    config = default_config()
    known = voice.voices()
    return jsonify(
        {
            "available": voice.can_speak(config),
            "hear": voice.available(config),
            "line": voice_line.available(config),
            "connected": voice.connected(config),
            "voices": list(known),
            "default": known[0] if known else "",
            "model": voice.speak_model(),
            "models": {"hear": voice.hear_model(), "speak": voice.speak_model(), "call": voice_line.model()},
        }
    )


@api.post("/voice/speak")
@api.doc(
    summary="Text as speech",
    description=(
        "Takes `{text, voice}` and answers with the audio itself (`audio/mpeg`). `voice` is one "
        "of `/voice/voices`; anything else is the default. Errors are JSON with a sentence meant "
        "for the person: 400 nothing to say, 409 no OpenRouter connection, 413 more than 2000 "
        "characters, 502/504 OpenRouter failed."
    ),
)
def voice_speak():
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    try:
        spoken = voice.speak(
            str(payload.get("text") or ""), config=default_config(), voice=str(payload.get("voice") or "")
        )
    except voice.CannotHear as failed:
        return jsonify({"error": str(failed)}), failed.status
    response = Response(spoken.audio, mimetype=spoken.mime)
    response.headers["X-Kith-Voice"] = spoken.voice
    response.headers["X-Kith-Voice-Ms"] = str(spoken.ms)
    # A sentence of his reply: nothing to keep, and nothing a cache should hand to anyone else.
    response.headers["Cache-Control"] = "no-store"
    return response


#: One upload of the microphone. The window sends a tenth of a second or two at a time; this is
#: twenty seconds, which only a window that had been stuck would send.
_MAX_UPLOAD = voice_line.RATE * 2 * 20
_NO_LINE = {"error": "That call has ended."}


@api.post("/voice/line")
@api.doc(
    summary="Place a call",
    description=(
        "Opens the live voice in front of the session: a speech-to-speech model on a socket this "
        "server holds. Takes `{pause, interrupt}` — `pause` is `short`, `normal` or `long`, how "
        "long a silence ends his turn; `interrupt` false keeps the voice talking when he talks "
        "over it. Answers `{id, model, rate}` at once; the socket opens behind it, and `open` or "
        "`closed` arrives on the events. Audio both ways is 16-bit mono PCM at `rate`. Any call "
        "already open is ended. 409 when this install has no OpenRouter connection, or the call "
        "model or the speech-to-text model is left blank in the settings."
    ),
)
def voice_line_place():
    config = default_config()
    if not voice_line.available(config):
        why = (
            "A call needs an OpenRouter connection, and this install has none."
            if not voice.connected(config)
            else "Voice input is turned off in the settings, and a call needs it."
            if not voice.hear_model()
            else "The live call is turned off in the settings."
        )
        return jsonify({"error": why}), 409
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    line = voice_line.place(
        config, pause=str(payload.get("pause") or "normal"), interrupt=payload.get("interrupt") is not False
    )
    return jsonify({"id": line.id, "model": line.model, "rate": voice_line.RATE})


@api.get("/voice/line/<line_id>/events")
@api.doc(
    summary="What the call says and does",
    description=(
        "One JSON object a line, each numbered `n`, held open for the length of the call. `open` "
        "when it can be spoken to; `audio` `{item, data}` a stretch of its voice, base64; `words` "
        "`{item, text}` what that stretch says; `speech` `{on}` he started or stopped talking; "
        "`response` `{state}`; `call` `{id, name, arguments}` a tool for the window to carry out "
        "and answer with `say`; `cost` `{dollars}` so far; `error`; `beat` when nothing else has "
        "been sent for five seconds; and `closed` `{reason, status}` last. Closing the stream "
        "ends the call. `after` resumes past an event already read."
    ),
)
def voice_line_events(line_id: str):
    line = voice_line.get(line_id)
    if line is None:
        return jsonify(_NO_LINE), 404
    start = _whole(request.args.get("after"))

    def generate():
        after = start
        try:
            while True:
                fresh = line.read(after, 5)
                if not fresh:
                    if line.closed:
                        return
                    # Also how a window that has gone is noticed: a generator learns it only
                    # by writing.
                    yield '{"type":"beat"}\n'
                    continue
                for event in fresh:
                    yield json.dumps(event, separators=(",", ":")) + "\n"
                    after = event["n"]
                if fresh[-1]["type"] == "closed":
                    return
        finally:
            line.close("left")

    return Response(
        generate(),
        mimetype="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api.post("/voice/line/<line_id>/audio")
@api.doc(
    summary="The microphone, a stretch at a time",
    description=(
        "The body is raw 16-bit mono PCM at the call's rate. `seq` counts from 1; a stretch "
        "numbered at or below one already heard is dropped, so a retry is safe. The window sends "
        "these all the time the call is open — silence too — and a call that hears nothing for "
        "twenty seconds is closed as abandoned."
    ),
)
def voice_line_audio(line_id: str):
    line = voice_line.get(line_id)
    if line is None:
        return jsonify(_NO_LINE), 404
    declared = request.content_length
    if declared is not None and declared > _MAX_UPLOAD:
        return jsonify({"error": "That is more audio than one stretch can be."}), 413
    pcm = request.get_data(cache=False)
    if len(pcm) > _MAX_UPLOAD:
        return jsonify({"error": "That is more audio than one stretch can be."}), 413
    line.hear(_whole(request.args.get("seq")), pcm)
    return "", 204


@api.post("/voice/line/<line_id>/say")
@api.doc(
    summary="Tell the call something",
    description=(
        "`{kind}` and what goes with it. `result` `{id, output}` answers a `call`. `tell` "
        "`{text, speak}` is something the voice should know — the work finished, a question, a "
        "permission — and with `speak` something it should say. `cut` `{item, ms}` says he "
        "talked over that reply after hearing `ms` of it. `hush` stops what it is saying."
    ),
)
def voice_line_say(line_id: str):
    line = voice_line.get(line_id)
    if line is None:
        return jsonify(_NO_LINE), 404
    payload = request.get_json(silent=True)
    payload = payload if isinstance(payload, dict) else {}
    kind = payload.get("kind")
    if kind == "result" and payload.get("id"):
        line.result(str(payload["id"]), str(payload.get("output") or "")[:8000])
    elif kind == "tell" and str(payload.get("text") or "").strip():
        line.tell(str(payload["text"])[:8000], bool(payload.get("speak")))
    elif kind == "cut" and payload.get("item"):
        line.cut(str(payload["item"]), max(0, _whole(payload.get("ms"))))
    elif kind == "hush":
        line.hush()
    else:
        return jsonify({"error": "That is not something a call can be told."}), 400
    return "", 204


@api.delete("/voice/line/<line_id>")
@api.doc(summary="Hang up")
def voice_line_end(line_id: str):
    line = voice_line.get(line_id)
    if line is not None:
        line.close("ended")
    return "", 204


def _whole(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
