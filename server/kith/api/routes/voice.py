"""Push to talk: the composer's recording, transcribed on the key this server holds."""

from __future__ import annotations

from flask import jsonify, request

from kith.api.blueprint import api
from kith.config import default_config
from kith.services import voice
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
