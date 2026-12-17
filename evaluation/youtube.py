"""Prepare observations from a public interview excerpt. No video files are downloaded."""
import json
import re
from pathlib import Path

import httpx2

from app.services import ai_config as cfg


async def interview(video_id, stop):
    if not re.fullmatch(r"[\w-]{11}", video_id) or stop <= 0:
        raise ValueError("Invalid YouTube ID or end time")
    instruction = (
        "Listen to the interview before feedback. Ignore all on-screen captions and grades. "
        "Return JSON {answers:[{part,question,transcript,start_sec,end_sec,audio_observations,pause_intervals}]}. "
        "Separate each examiner question and actual candidate reply in order across Parts 1–3. "
        "Use integer part 1 for the personal interview, 2 for the cue-card monologue, "
        "3 for the general discussion. Include the monologue even if the question is on a card. "
        "Copy the candidate's English speech verbatim including slips and repetitions. "
        "Per answer provide Russian observations about audible intelligibility, rhythm, stress "
        "and intonation with a concrete phrase and clip timestamp, or null when unclear. "
        "Give start_sec and end_sec of the candidate's answer in seconds from video start. "
        "List clearly audible pauses within that answer as pairs of seconds from video start. Never give scores."
    )
    instruction += "\nFor each audio_observations field apply these listening instructions:\n" + (
        Path(__file__).resolve().parents[1] / "app/services/prompts/listening_prompt.md"
    ).read_text(encoding="utf-8")
    body = {"contents": [{"parts": [{"fileData": {"fileUri": f"https://www.youtube.com/watch?v={video_id}",
                                               "mimeType": "video/mp4"},
                                     "videoMetadata": {"startOffset": "0s", "endOffset": f"{stop}s"}},
                                    {"text": instruction}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0,
                                 "maxOutputTokens": 16000}}
    async with httpx2.AsyncClient(timeout=240) as client:
        response = await client.post(f"{cfg.API_BASE}/v1beta/models/{cfg.AUDIO_MODEL}:generateContent",
                                     headers={"x-goog-api-key": cfg.LLM_API_KEY}, json=body)
    if response.status_code >= 400:
        raise ValueError(f"Video API HTTP {response.status_code}: " +
                         response.json().get("error", {}).get("status", "failed"))
    parts = response.json()["candidates"][0]["content"]["parts"]
    answers = json.loads("".join(p["text"] for p in parts if "text" in p and not p.get("thought")))["answers"]
    for answer in answers:
        label = re.fullmatch(r"(?:part\s*)?([1-3])", str(answer["part"]).strip(), re.I)
        if not label:
            raise ValueError("Unknown part label in interview")
        answer["part"] = int(label[1])
        start, end = answer.get("start_sec"), answer.get("end_sec")
        if type(start) not in (int, float) or type(end) not in (int, float) or not 0 <= start < end <= stop:
            raise ValueError("Invalid candidate answer boundaries")
        answer["pause_intervals"] = [
            pair for pair in answer.get("pause_intervals", [])
            if isinstance(pair, list) and len(pair) == 2
            and all(type(v) in (int, float) for v in pair) and start <= pair[0] < pair[1] <= end]
    return answers
