"""Speech-to-text.

TODO(Miras): replace the stub with a call to the external STT API (key: STT_API_KEY in .env).
"""


async def transcribe(audio: bytes, content_type: str) -> str:
    """Return the text spoken in `audio`.

    `content_type` is audio/webm (Chrome, Android), audio/mp4 (Safari, iPhone) or audio/ogg (Firefox),
    so the chosen STT API must accept all of them. Use an async HTTP client with a timeout.
    """
    # TODO(Miras): send `audio` to the STT provider and return its transcript.
    return "Well, I'm a student at the university. I study computer science and I really enjoy it..."
