"""Speech-to-text: Gemini Transcribe 1, verbatim mode, timestamps for every word.

The audio is uploaded to Gemini's temporary file storage and deleted right after transcription
(we never keep recordings). Chrome sends audio/webm, Safari audio/mp4, Firefox audio/ogg.
"""

import asyncio
import re
from pathlib import Path

import httpx2

from app import usage
from app.services import ai_config as cfg

# Gemini names Safari's mp4 audio "audio/m4a".
_MIME = {"audio/mp4": "audio/m4a", "audio/x-m4a": "audio/m4a", "audio/mpeg": "audio/mp3",
         "audio/x-wav": "audio/wav"}

MOCK_TEXT = "Well, I'm a student at the university. I study computer science and I really enjoy it..."


class STTError(Exception):
    """Speech recognition failed. The message is technical; show the user a generic text."""


async def transcribe(audio: bytes, content_type: str) -> str:
    """Return the text spoken in `audio`."""
    return (await transcribe_detailed(audio, content_type))["text"]


async def transcribe_detailed(audio: bytes, content_type: str) -> dict:
    """Return {"text", "words": [{"word", "start", "end"}], "duration"} (seconds)."""
    if cfg.AI_MOCK:
        return _mock()
    if not cfg.STT_API_KEY:
        raise STTError("STT_API_KEY is not set")
    mime = _MIME.get(content_type, content_type)
    headers = {"x-goog-api-key": cfg.STT_API_KEY}
    async with httpx2.AsyncClient(timeout=cfg.STT_TIMEOUT) as client:
        file = await _upload(client, headers, audio, mime)
        try:
            r = await client.post(
                f"{cfg.API_BASE}/v1beta/interactions",
                headers=headers,
                json={
                    "model": cfg.STT_MODEL,
                    "input": [{"type": "audio", "uri": file["uri"], "mime_type": file.get("mimeType", mime)}],
                    "generation_config": {"transcription_config": {
                        "language_codes": ["en-US"],
                        "mode": {"type": "verbatim", "timestamp_granularities": ["word"]},
                    }},
                },
            )
            if r.status_code >= 400:
                raise STTError(f"transcribe HTTP {r.status_code}: {r.text[:300]}")
            usage.note(cfg.STT_MODEL, r.json())  # token counter (app/usage.py)
            recognized = _parse(r.json())
            if recognized["text"].strip():
                recognized["audio_observations"] = await _listen(client, headers, file, mime)
            return recognized
        except httpx2.RequestError as e:
            raise STTError(f"transcribe network error: {e}") from e
        finally:
            await _delete(client, headers, file["name"])


async def _listen(client, headers, file, mime):
    """Collect audible evidence while the temporary recording is still available."""
    prompt = (Path(__file__).parent / "prompts" / "listening_prompt.md").read_text(encoding="utf-8")
    try:
        response = await client.post(
            f"{cfg.API_BASE}/v1beta/interactions", headers=headers,
            json={"model": cfg.AUDIO_MODEL, "store": False, "input": [
                {"type": "text", "text": prompt},
                {"type": "audio", "uri": file["uri"], "mime_type": file.get("mimeType", mime)}]},
        )
        if response.is_success:
            usage.note(cfg.AUDIO_MODEL, response.json())  # token counter (app/usage.py)
            note = _parse(response.json())["text"].strip()
            if note and "INSUFFICIENT" not in note.upper():
                return note[:2400]
    except (httpx2.RequestError, ValueError, TypeError, AttributeError):
        pass
    return None


async def _upload(client, headers: dict, data: bytes, mime: str) -> dict:
    try:
        start = await client.post(
            f"{cfg.API_BASE}/upload/v1beta/files",
            headers={**headers, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                     "X-Goog-Upload-Header-Content-Length": str(len(data)),
                     "X-Goog-Upload-Header-Content-Type": mime},
            json={"file": {"display_name": "answer"}},
        )
        if start.status_code >= 400:
            raise STTError(f"upload start HTTP {start.status_code}: {start.text[:300]}")
        up = await client.post(start.headers["x-goog-upload-url"],
                               headers={"X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"},
                               content=data)
        if up.status_code >= 400:
            raise STTError(f"upload HTTP {up.status_code}: {up.text[:300]}")
        file = up.json()["file"]
        for _ in range(30):  # usually ACTIVE at once
            if file.get("state", "ACTIVE") == "ACTIVE":
                return file
            await asyncio.sleep(1)
            file = (await client.get(f"{cfg.API_BASE}/v1beta/{file['name']}", headers=headers)).json()
        raise STTError("uploaded file was not processed in 30 s")
    except httpx2.RequestError as e:
        raise STTError(f"upload network error: {e}") from e


async def _delete(client, headers: dict, name: str) -> None:
    try:
        await client.delete(f"{cfg.API_BASE}/v1beta/{name}", headers=headers)
    except httpx2.RequestError:
        pass  # the file expires on Gemini's side anyway


def _secs(v) -> float:
    return float(v) if isinstance(v, (int, float)) else float(str(v).rstrip("s") or 0)


def _parse(data: dict) -> dict:
    words = []
    for step in data.get("steps") or []:
        for c in step.get("content") or []:
            for a in c.get("annotations") or []:
                if a.get("type") == "word_info":
                    words.append({"word": a.get("text", ""), "start": _secs(a.get("start_offset", 0)),
                                  "end": _secs(a.get("end_offset", 0))})
    text = data.get("output_text") or " ".join(
        c.get("text", "") for s in data.get("steps") or [] for c in s.get("content") or []).strip()
    raw_words = " ".join(w["word"].strip() for w in words if w["word"].strip())
    return {"text": raw_words or text, "display_text": text, "words": words,
            "duration": words[-1]["end"] if words else 0.0}


def _mock() -> dict:
    words, t = [], 0.0
    for w in MOCK_TEXT.split():
        words.append({"word": w, "start": t, "end": t + 0.3})
        t += 0.35
    return {"text": MOCK_TEXT, "words": words, "duration": t}


# ---------- speech metrics ----------

def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z']+", (text or "").lower())


def speech_metrics(stt: dict) -> dict:
    """Pace, pauses and hesitation from word timestamps (used by scoring as evidence for fluency)."""
    words = stt.get("words") or []
    toks = _tokens(stt.get("text", ""))
    dur = stt.get("duration") or (words[-1]["end"] - words[0]["start"] if words else 0)
    gaps = [b["start"] - a["end"] for a, b in zip(words, words[1:])]
    span = (words[-1]["end"] - words[0]["start"]) if words else 0
    hes = sum(1 for g in gaps if cfg.HESITATION_SEC <= g < cfg.LONG_PAUSE_SEC)
    long_p = [round(g, 2) for g in gaps if g >= cfg.LONG_PAUSE_SEC]
    # the last word is skipped: silence after the answer stretches it
    stretched = [w for w in words[:-1] if w["end"] - w["start"] >= cfg.STRETCHED_WORD_SEC]
    silence = sum(g for g in gaps if g >= cfg.HESITATION_SEC)
    events = hes + len(long_p) + len(stretched)
    pauses_gt_1 = [g for g in gaps if g > 1.0]
    pauses_gt_2 = [g for g in gaps if g > 2.0]
    runs = []
    run = 1 if words else 0
    for gap in gaps:
        if gap > 1.0:
            runs.append(run)
            run = 1
        else:
            run += 1
    if run:
        runs.append(run)
    repeated_words = sum(1 for left, right in zip(toks, toks[1:]) if left == right)
    repair_markers = len(re.findall(r"\b(?:i mean|sorry|rather)\b", stt.get("text", ""), re.I))
    return {
        "audio_observations": stt.get("audio_observations"),
        "pause_intervals": [[round(a["end"], 2), round(b["start"], 2)]
                            for a, b in zip(words, words[1:]) if b["start"] - a["end"] >= cfg.HESITATION_SEC],
        "duration_sec": round(dur, 1),
        "word_count": len(toks),
        "words_per_minute": round(len(toks) / dur * 60, 1) if dur else None,
        "speech_rate_wpm": round(len(words) / span * 60, 1) if span else None,
        "filler_words": sum(1 for t in toks if t in cfg.FILLERS),
        "filler_rate_per_100_words": round(100 * sum(t in cfg.FILLERS for t in toks) / len(toks), 1) if toks else None,
        "pause_count_gt_1s": len(pauses_gt_1),
        "pause_count_gt_2s": len(pauses_gt_2),
        "mean_run_words": round(sum(runs) / len(runs), 1) if runs else None,
        "self_correction_signals": repeated_words + repair_markers,
        "hesitation_pauses": hes,
        "long_pauses": len(long_p),
        "stretched_words": len(stretched),
        "hesitation_events": events,
        "hesitations_per_minute": round(events / dur * 60, 1) if dur else None,
        "silence_share_pct": round(silence / span * 100, 1) if span else None,
    }
