"""Talking to Gemini: transcribing audio parts and translating text, with retries."""

from __future__ import annotations

import re
import time

import requests

from .core import clean_output, continuity_prompt, parse_line


class EngineError(Exception):
    """Permanent problem - stop and show the message."""


class AuthError(EngineError):
    """The key was rejected."""


class QuotaExhausted(EngineError):
    """Daily free limit used up."""


class RateLimited(Exception):
    def __init__(self, msg, retry_after=60):
        super().__init__(msg)
        self.retry_after = retry_after


class ServerBusy(Exception):
    pass


def _retry_seconds(msg, default=60):
    m = re.search(r"retry(?:Delay)?[^0-9]{0,20}(\d+(?:\.\d+)?)\s*s", msg, re.I)
    return min(float(m.group(1)) + 2, 600) if m else default


class GeminiEngine:
    def __init__(self, api_key, model):
        if not api_key:
            raise EngineError("No Gemini API key available. Request team access, or add your own key in Settings.")
        from google import genai
        self.client = genai.Client(api_key=api_key)
        self.model = model

    def _call(self, fn):
        from google.genai import errors
        try:
            return fn()
        except errors.APIError as e:
            code, msg = getattr(e, "code", None), str(e)
            if code == 429:
                if re.search(r"per ?day|PerDay|daily", msg, re.I):
                    raise QuotaExhausted("The daily free limit for this Gemini key is used up. "
                                         "Progress is saved - continue tomorrow, or enable billing on the key.")
                raise RateLimited(msg, _retry_seconds(msg))
            if code in (500, 502, 503, 504):
                raise ServerBusy(f"Google servers busy ({code})")
            if code in (401, 403) or "API_KEY_INVALID" in msg or "API key not valid" in msg:
                raise AuthError("Google rejected the API key. It may have been deleted - ask your administrator.")
            if code in (400, 404):
                raise EngineError(f"Gemini refused the request - check the model name. ({msg[:200]})")
            raise EngineError(msg[:300])
        except Exception as e:
            import httpx
            if isinstance(e, (httpx.HTTPError, requests.exceptions.RequestException, ConnectionError, TimeoutError)):
                raise ServerBusy(f"Network problem: {e}")
            raise

    def transcribe(self, audio_path, prompt, audio_seconds=0):
        uploaded = None
        try:
            uploaded = self._call(lambda: self.client.files.upload(file=str(audio_path)))
            while uploaded.state and uploaded.state.name == "PROCESSING":
                time.sleep(2)
                uploaded = self._call(lambda: self.client.files.get(name=uploaded.name))
            if uploaded.state and uploaded.state.name == "FAILED":
                raise ServerBusy("Google could not process this audio part.")
            resp = self._call(lambda: self.client.models.generate_content(model=self.model, contents=[uploaded, prompt]))
        finally:
            if uploaded is not None:
                try:
                    self.client.files.delete(name=uploaded.name)
                except Exception:
                    pass
        return self._result(resp)

    def generate_text(self, prompt):
        return self._result(self._call(lambda: self.client.models.generate_content(model=self.model, contents=prompt)))

    def _result(self, resp):
        text = clean_output(resp.text or "")
        finish = resp.candidates[0].finish_reason.name if resp.candidates and resp.candidates[0].finish_reason else ""
        if not text:
            raise ServerBusy(f"Empty answer returned ({finish or 'no reason given'})")
        return {"text": text, "finish_reason": finish, "model": self.model}

    def test_key(self):
        """Quick check that the key works (used by the admin when assigning keys)."""
        self._call(lambda: self.client.models.get(model=self.model))


def with_retries(fn, log, should_stop, max_tries=8):
    """Run fn(); retry rate limits and busy errors. Returns None if stopped."""
    backoff = 20
    for attempt in range(1, max_tries + 1):
        try:
            return fn()
        except RateLimited as e:
            wait = e.retry_after
            log(f"Rate limit - waiting {wait:.0f}s (try {attempt}/{max_tries})")
        except ServerBusy as e:
            wait = backoff
            backoff = min(backoff * 2, 300)
            log(f"{e} - waiting {wait:.0f}s (try {attempt}/{max_tries})")
        if attempt == max_tries:
            raise EngineError("Gave up after too many retries. Try again later - progress is saved.")
        for _ in range(int(wait)):
            if should_stop():
                return None
            time.sleep(1)


# ---------------------------------------------------------------- transcription

def run_job(job, engine, prompt, pause_s, log, progress, should_stop, max_tries=8):
    """Transcribe all remaining parts. Returns True when finished, False if stopped."""
    n = job.n_parts
    progress(len(job.done_parts()), n)
    first = True
    for i, ch in enumerate(job.manifest["chunks"]):
        if job.part_txt(i).exists():
            continue
        if should_stop():
            log("Stopped. Progress is saved.")
            return False
        if not first and pause_s:
            for _ in range(int(pause_s)):
                if should_stop():
                    log("Stopped. Progress is saved.")
                    return False
                time.sleep(1)
        first = False

        audio = job.ensure_part_audio(i)
        full_prompt = continuity_prompt(prompt, job.previous_text(i))
        log(f"Part {i + 1}/{n}: transcribing...")
        res = with_retries(lambda: engine.transcribe(audio, full_prompt, ch["end"] - ch["start"]),
                           log, should_stop, max_tries)
        if res is None:
            log("Stopped. Progress is saved.")
            return False
        job.save_part(i, res["text"], 0.0, res.get("model"))
        log(f"Part {i + 1}/{n} done ({len(res['text'].splitlines())} lines)")
        if res.get("finish_reason") == "MAX_TOKENS":
            log(f"Warning: part {i + 1} may be cut off. Use a shorter part length for this file.")
        progress(len(job.done_parts()), n)
    job.build_outputs()
    log("All parts transcribed.")
    return True


# ---------------------------------------------------------------- translation

TRANSLATE_PROMPT = """Translate the following lines of a Bangla research interview transcript into clear, natural English.

Rules:
- Output exactly ONE line for EACH input line, in the same order. Never merge or split lines.
- Keep the timestamp in square brackets at the start of each line exactly as it is.
- Translate the speaker label: Interviewer, Respondent and Other N stay in English as they are.
- Translate the meaning faithfully. Do not summarise, add explanations or correct the speaker.
- Keep local terms that have no good English equivalent (e.g. upazila, union parishad, CHCP, kabiraj) and names as they are.
- Notes in square brackets: [অস্পষ্ট] -> [unclear], [একসাথে কথা] -> [crosstalk], [বিরতি] -> [pause].
- English words already in the line stay unchanged.
- Output ONLY the translated lines.

Lines to translate:
"""


def _align(src, out):
    """Return one English line per source line, matching by timestamp when the counts differ."""
    out = [l for l in out if l.strip()]
    if len(out) == len(src):
        return out
    by_ts = {}
    for l in out:
        ts = parse_line(l)[0]
        if ts:
            by_ts.setdefault(ts, []).append(l)
    aligned = []
    for s in src:
        ts = parse_line(s)[0]
        aligned.append(by_ts[ts].pop(0) if ts and by_ts.get(ts) else None)
    return aligned


def translate_text(engine, bangla_text, log, progress, should_stop, batch=50):
    """Translate line by line in batches. Returns the English text, or None if stopped."""
    src = [l for l in bangla_text.splitlines() if l.strip()]
    batches = [src[i:i + batch] for i in range(0, len(src), batch)]
    result = []
    progress(0, len(batches))
    for b, lines in enumerate(batches):
        log(f"Translating section {b + 1}/{len(batches)}...")

        def translate(group):
            res = with_retries(lambda: engine.generate_text(TRANSLATE_PROMPT + "\n".join(group)), log, should_stop)
            return None if res is None else _align(group, res["text"].splitlines())

        aligned = translate(lines)
        if aligned is None:
            return None
        if any(a is None for a in aligned):
            log("Some lines did not line up - retrying this section in smaller pieces...")
            aligned = []
            for j in range(0, len(lines), 10):
                part = translate(lines[j:j + 10])
                if part is None:
                    return None
                aligned += part
        for s, a in zip(lines, aligned):
            if a is None:
                ts, spk, _ = parse_line(s)
                a = (f"[{ts}] " if ts else "") + (f"{spk}: " if spk else "") + "[translation missing - please translate]"
            result.append(a)
        progress(b + 1, len(batches))
    return "\n".join(result)
