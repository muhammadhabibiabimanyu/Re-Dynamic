"""Fallback: identify the song Discord is playing from the audio itself.

Runs only when
  * it is enabled (tray → Discord music setup…),
  * nothing better knows the song (no playing Windows media session and the
    helper bot hasn't seen a Cloudy "Now playing" message), and
  * Discord.exe itself is making sound for several seconds.

It sends a short audio *fingerprint* (not the recording) to Shazam's
unofficial recognition endpoint via the `shazamio` package.
"""
from __future__ import annotations

import asyncio
import io
import logging
import time
import urllib.request
import wave

from collections import deque

import numpy as np
from PySide6.QtCore import QThread, Signal

log = logging.getLogger("personal_ui")

CLIP_SECONDS = 12
LOUD_FOR = 8           # Discord must be audible this long before we try
# Shazam reports how far the clip is stretched/pitched vs. its recording.
# Clean copies sit near 0.001; Cloudy's YouTube sources can be 1-3 % off.
SURE_SKEW = 4e-3       # at or below: trust the match at once
MAX_SKEW = 0.05        # up to this: trust it only if it matches twice in a row
CONFIRM_AFTER = 8      # seconds until the confirming check
RECHECK_HIT = 45       # re-identify this often while a song is known
RECHECK_MISS = 20      # retry this soon after "no match"
# after repeated misses (a song Shazam doesn't know) wait longer each time;
# a short silence (likely the next track) starts over at the first step
MISS_DELAYS = (20, 20, 45, 90, 180)
GAP_RESET = 3.0        # seconds of Discord silence that count as a track change
GAP_COOLDOWN = 60      # at most one such reset per minute (quiet song parts)


def miss_delay(misses: int) -> int:
    return MISS_DELAYS[min(max(misses, 1), len(MISS_DELAYS)) - 1]
QUIET_CLEAR = 12       # forget the song after this much Discord silence
MUSIC_WINDOW = 15      # Discord sound this many seconds with at most one silent second
                       # = music (a voice chat has pauses): show a music pill even
                       # before the song is identified


def listening_info(misses: int) -> dict:
    """The island's media info while Discord plays music we can't name (yet)."""
    return {"active": True, "unknown": True, "title": "Music in Discord",
            "artist": "Identifying the song…" if misses < 2 else "Couldn't identify this song",
            "album": "", "playing": True, "position": 0.0, "duration": 0.0, "art": None,
            "app": "Discord"}


def _to_wav(samples: np.ndarray, rate: int) -> bytes:
    """Mono 16-bit WAV at the capture rate.

    No resampling here on purpose: shazamio_core resamples properly itself,
    while a naive downsample aliases Discord's high frequencies into the
    fingerprint and Shazam stops matching.
    """
    peak = float(np.max(np.abs(samples))) or 1.0
    pcm = (np.clip(samples / max(peak, 0.05), -1, 1) * 32000).astype(np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


class RecognitionService(QThread):
    changed = Signal(dict)

    def __init__(self, config, audio, parent=None):
        super().__init__(parent)
        self.config = config
        self.audio = audio
        self.wanted = False
        self._stop = False
        self._art: dict[str, bytes | None] = {}

    def set_wanted(self, value: bool):
        self.wanted = bool(value)

    def stop(self):
        self._stop = True
        self.wait(3000)

    # ---- helpers ---- #
    def _discord_peak(self) -> float:
        # listing every audio session costs ~25 ms: do it every 10 s, read the meters each time
        now = time.monotonic()
        if now >= getattr(self, "_meters_at", 0.0):
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            meters = []
            for s in AudioUtilities.GetAllSessions():
                try:
                    if s.Process and s.Process.name().lower().startswith("discord"):
                        meters.append(s._ctl.QueryInterface(IAudioMeterInformation))
                except Exception:
                    continue
            self._meters, self._meters_at = meters, now + 10
        peak = 0.0
        for meter in self._meters:
            try:
                peak = max(peak, float(meter.GetPeakValue()))
            except Exception:
                self._meters_at = 0.0               # a session ended: list them again next time
        return peak

    def _cover(self, url: str | None) -> bytes | None:
        if not url:
            return None
        if url not in self._art:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "personal-ui"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    self._art[url] = r.read()
            except Exception:
                self._art[url] = None
        return self._art[url]

    # ---- worker ---- #
    def run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            return
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        finally:
            loop.close()

    async def _main(self):
        from aiohttp_retry import ExponentialRetry
        from shazamio import Shazam
        from shazamio.client import HTTPClient

        # Few quick retries for server hiccups only. If Shazam says "slow down"
        # (429) we back off ourselves instead of hammering it.
        shazam = Shazam(http_client=HTTPClient(retry_options=ExponentialRetry(
            attempts=2, start_timeout=1, max_timeout=4, statuses={500, 502, 503, 504})))
        backoff = RECHECK_MISS
        current: dict | None = None
        loud_since = quiet_since = None
        last_loud = 0.0
        last_gap_reset = 0.0
        started = time.monotonic()   # audio history fills up from launch
        next_try = 0.0
        misses = 0
        candidate = None       # a shifted match waiting for confirmation
        history: deque[bool] = deque(maxlen=MUSIC_WINDOW)   # was Discord audible, per second
        listening = None       # the "Music in Discord" info on screen, if any

        def clear():
            nonlocal current, listening
            if current is not None or listening is not None:
                current = listening = None
                self.changed.emit({"active": False})

        def music_like() -> bool:
            return len(history) == MUSIC_WINDOW and sum(history) >= MUSIC_WINDOW - 1

        def show_listening():
            nonlocal current, listening
            info = listening_info(misses)
            current = None
            if listening != info["artist"]:
                listening = info["artist"]
                self.changed.emit(info)

        def forget():
            """The song changed to one we can't name."""
            nonlocal current
            if music_like():
                show_listening()
            else:
                clear()

        try:
            while not self._stop:
                await asyncio.sleep(1.0)
                if not self.config.get("recognize_discord_audio", True) or not self.wanted:
                    clear()
                    loud_since = quiet_since = None
                    history.clear()
                    continue
                try:
                    peak = self._discord_peak()
                except Exception:
                    peak = 0.0
                now = time.monotonic()
                history.append(peak > 0.02)
                if peak > 0.02:
                    if (quiet_since is not None and now - quiet_since >= GAP_RESET and misses
                            and now - last_gap_reset > GAP_COOLDOWN):
                        # a real gap in the audio: probably a new track, so try again soon
                        log.info("recognizer: audio gap, retrying soon")
                        last_gap_reset = now
                        misses = 0
                        next_try = min(next_try, now + LOUD_FOR)
                    last_loud = now
                    quiet_since = None
                    if loud_since is None:
                        log.info("recognizer: Discord is playing sound (peak %.2f)", peak)
                    loud_since = loud_since or now
                    if current is None and music_like():
                        show_listening()
                else:
                    quiet_since = quiet_since or now
                    # short dips (quiet intro, a pause between lines) don't count
                    if now - last_loud > 4:
                        loud_since = None
                    if now - quiet_since > QUIET_CLEAR:
                        clear()
                    continue
                if now - loud_since < LOUD_FOR or now < next_try or now - started < CLIP_SECONDS + 1:
                    continue

                samples, rate = self.audio.recent(CLIP_SECONDS)
                rms = float(np.sqrt(np.mean(samples ** 2)))
                log.info("recognizer: identifying %ss clip (rms %.4f, %d Hz)", CLIP_SECONDS, rms, rate)
                if rms < 0.003:
                    next_try = now + 5
                    continue
                try:
                    result = await asyncio.wait_for(
                        shazam.recognize(_to_wav(samples, rate)), timeout=15)
                except Exception as exc:
                    backoff = min(backoff * 2, 300)
                    log.warning("recognizer: request failed (%s); next try in %ds",
                                type(exc).__name__, backoff)
                    next_try = time.monotonic() + backoff
                    continue
                backoff = RECHECK_MISS

                track = result.get("track") if isinstance(result, dict) else None
                if not track:
                    misses += 1
                    wait = miss_delay(misses)
                    log.info("recognizer: no match (next try in %ds)", wait)
                    if misses >= 2:
                        forget()      # the song changed to something unknown
                    next_try = time.monotonic() + wait
                    continue
                matches = result.get("matches") or [{}]
                offset = float(matches[0].get("offset") or 0.0)
                skew = max(abs(float(matches[0].get("timeskew") or 0.0)),
                           abs(float(matches[0].get("frequencyskew") or 0.0)))
                images = track.get("images") or {}
                key = (track.get("title"), track.get("subtitle"))
                known = current is not None and current["key"] == key
                if skew > MAX_SKEW:
                    misses += 1
                    wait = miss_delay(misses)
                    log.info("recognizer: ignored unlikely match (skew %.3f, next try in %ds)",
                             skew, wait)
                    if misses >= 2:
                        forget()
                    next_try = time.monotonic() + wait
                    continue
                if skew > SURE_SKEW and not known and candidate != key:
                    # sped-up / pitched copy: wait for a second, matching answer
                    candidate = key
                    log.info("recognizer: possible match %s (skew %.3f), confirming...", key[1], skew)
                    next_try = time.monotonic() + CONFIRM_AFTER
                    continue
                candidate = None
                misses = 0
                log.info("recognizer: matched %s - %s (offset %.0fs, skew %.3f)",
                         key[1], key[0], offset, skew)
                if not known:
                    cover = await asyncio.get_running_loop().run_in_executor(
                        None, self._cover, images.get("coverarthq") or images.get("coverart"))
                    current = {"key": key}
                    listening = None
                    self.changed.emit({
                        "active": True, "title": track.get("title") or "Unknown",
                        "artist": track.get("subtitle") or "", "album": "",
                        "playing": True, "position": offset + CLIP_SECONDS, "duration": 0.0,
                        "art": cover, "app": "Shazam",
                    })
                next_try = time.monotonic() + RECHECK_HIT
        finally:
            try:
                await shazam.close()
            except Exception:
                pass
