"""Romaji and English lines for Japanese lyrics.

Uses Google Translate's free web endpoint: only the lyric lines are sent,
nothing about you. Results are cached in data/lyrics_extra.json, so each song
is looked up once.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
import urllib.request

from PySide6.QtCore import QThread, Signal

from .store import DATA_DIR

log = logging.getLogger("personal_ui")

CACHE_PATH = DATA_DIR / "lyrics_extra.json"
CACHE_SONGS = 300
URL = "https://translate.googleapis.com/translate_a/single"
JP_RE = re.compile(r"[぀-ヿ㐀-䶿一-鿿ｦ-ﾟ]")
KANA_RE = re.compile(r"[぀-ヿｦ-ﾟ]")
CHUNK = 1500                # characters per request
SEP = " | "                 # survives romanization (newlines don't)


def is_japanese_song(lines: list[str]) -> bool:
    """Enough Japanese to be worth it (kana somewhere, so not just Chinese)."""
    jp = [ln for ln in lines if JP_RE.search(ln)]
    return len(jp) >= 2 and any(KANA_RE.search(ln) for ln in jp)


def _post(params: dict, text: str) -> list:
    url = f"{URL}?{urllib.parse.urlencode(params, doseq=True)}"
    req = urllib.request.Request(url, data=urllib.parse.urlencode({"q": text}).encode(), headers={
        "User-Agent": "Mozilla/5.0", "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode())


def _chunks(lines: list[str], sep: str) -> list[list[str]]:
    out, cur, size = [], [], 0
    for ln in lines:
        if cur and size + len(ln) + len(sep) > CHUNK:
            out.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + len(sep)
    if cur:
        out.append(cur)
    return out


def romanize(lines: list[str]) -> dict[str, str]:
    result = {}
    for chunk in _chunks(lines, SEP):
        text = SEP.join(ln.replace("|", " ") for ln in chunk)
        data = _post({"client": "gtx", "sl": "ja", "tl": "en", "dt": "rm"}, text)
        rm = " ".join(seg[3] for seg in data[0] if len(seg) > 3 and seg[3])
        parts = [p.strip() for p in rm.split("|")]
        if len(parts) == len(chunk):
            result.update({ln: p for ln, p in zip(chunk, parts) if p})
        else:
            log.info("romaji: %d parts for %d lines, skipped", len(parts), len(chunk))
    return result


def translate(lines: list[str]) -> dict[str, str]:
    result = {}
    for chunk in _chunks(lines, "\n"):
        data = _post({"client": "gtx", "sl": "ja", "tl": "en", "dt": "t"}, "\n".join(chunk))
        text = "".join(seg[0] for seg in data[0] if seg and seg[0])
        parts = [p.strip() for p in text.split("\n")]
        if len(parts) == len(chunk):
            result.update({ln: p for ln, p in zip(chunk, parts)
                           if p and p.casefold() != ln.casefold()})
        else:
            log.info("translation: %d parts for %d lines, skipped", len(parts), len(chunk))
    return result


class LyricsTranslator(QThread):
    """One song at a time; emits ready(key, {line: [romaji, english]}) or (key, None)."""

    ready = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._want = None
        self._wake = threading.Event()
        self._stop = False
        try:
            self._cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._cache = {}

    def request(self, key, lines: list[str]):
        self._want = (key, lines)
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()
        self.wait(3000)

    def _save(self):
        while len(self._cache) > CACHE_SONGS:
            self._cache.pop(next(iter(self._cache)))
        try:
            tmp = CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
            tmp.replace(CACHE_PATH)
        except OSError:
            pass

    def run(self):
        while not self._stop:
            self._wake.wait()
            self._wake.clear()
            if self._stop or self._want is None:
                continue
            key, lines = self._want
            self._want = None
            lines = list(dict.fromkeys(ln.strip() for ln in lines if ln and ln.strip()))
            if not is_japanese_song(lines):
                self.ready.emit(key, None)
                continue
            ck = f"{key[0]}␟{key[1]}"
            if ck not in self._cache:
                try:
                    jp = [ln for ln in lines if JP_RE.search(ln)]
                    rm, en = romanize(jp), translate(lines)
                    self._cache[ck] = {ln: [rm.get(ln), en.get(ln)] for ln in lines
                                       if rm.get(ln) or en.get(ln)}
                    self._save()
                    log.info("lyrics: romaji/English for %d lines", len(self._cache[ck]))
                except Exception as exc:
                    log.warning("lyrics translation failed (%s)", type(exc).__name__)
                    self.ready.emit(key, None)
                    continue
            self.ready.emit(key, self._cache[ck])
