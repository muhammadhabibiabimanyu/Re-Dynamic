"""Background data sources: media session, weather, system stats, audio capture."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone

import psutil
from PySide6.QtCore import QObject, QThread, Signal

from .lazy import LazyModule

# heavy: loaded on first use, so the island can appear before they're ready
asyncio = LazyModule("asyncio")
np = LazyModule("numpy")

# --------------------------------------------------------------------------- #
# Media (Windows "Global System Media Transport Controls": Spotify, browsers,
# Media Player, etc.)
# --------------------------------------------------------------------------- #
# winrt takes ~0.2 s to load, so the media thread loads it (see _load_winrt)
MediaManager = PlaybackStatus = Buffer = InputStreamOptions = None


def _load_winrt() -> bool:
    global MediaManager, PlaybackStatus, Buffer, InputStreamOptions
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )
        from winrt.windows.storage.streams import Buffer, InputStreamOptions
        return True
    except Exception:  # pragma: no cover - only if packages are missing
        return False


def _seconds(value) -> float:
    """TimeSpan comes back as timedelta in pywinrt; be tolerant of ints (100ns)."""
    if value is None:
        return 0.0
    if hasattr(value, "total_seconds"):
        return value.total_seconds()
    try:
        return float(value) / 10_000_000
    except (TypeError, ValueError):
        return 0.0


def _can_seek(info) -> bool:
    try:
        return bool(info.controls.is_playback_position_enabled)
    except Exception:
        return False


class MediaService(QThread):
    """Polls the current media session once a second and emits a dict."""

    changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._manager = None
        self._last_key = None
        self._last_art: bytes | None = None
        self._art_tries = 0
        self._stop = False

    # ---- public controls (called from the GUI thread) ---- #
    def play_pause(self):
        self._call("try_toggle_play_pause_async")

    def next(self):
        self._call("try_skip_next_async")

    def previous(self):
        self._call("try_skip_previous_async")

    def seek(self, seconds: float):
        """Jump to a position in the current song (if the app allows it)."""
        ticks = int(max(0.0, seconds) * 10_000_000)     # 100-ns units
        self._call("try_change_playback_position_async", ticks)

    def stop(self):
        self._stop = True
        self.wait(2000)

    def _call(self, method: str, *args):
        if not self._loop or not self._manager:
            return

        async def run():
            session = self._manager.get_current_session()
            if session:
                await getattr(session, method)(*args)
            await self._poll()

        asyncio.run_coroutine_threadsafe(run(), self._loop)

    # ---- worker ---- #
    def run(self):
        if not _load_winrt():
            return
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._main())

    async def _main(self):
        while not self._stop:
            try:
                if self._manager is None:
                    self._manager = await MediaManager.request_async()
                await self._poll()
            except Exception:
                self._manager = None
            await asyncio.sleep(1.0)

    async def _poll(self):
        session = self._manager.get_current_session() if self._manager else None
        if session is None:
            self._last_key = None
            self._last_art = None
            self.changed.emit({"active": False})
            return

        props = await session.try_get_media_properties_async()
        info = session.get_playback_info()
        timeline = session.get_timeline_properties()

        title = props.title or ""
        artist = props.artist or props.album_artist or ""
        key = (title, artist, props.album_title)

        if key != self._last_key:
            self._last_key = key
            self._art_tries = 0
            self._last_art = None
        if self._last_art is None and props.thumbnail is not None and self._art_tries < 5:
            # browsers often publish the cover a moment after the title
            self._art_tries += 1
            self._last_art = await self._read_thumbnail(props.thumbnail)

        playing = info.playback_status == PlaybackStatus.PLAYING
        position = _seconds(timeline.position)
        duration = _seconds(timeline.end_time) - _seconds(timeline.start_time)
        # Some apps only update the position occasionally: extrapolate.
        try:
            updated = timeline.last_updated_time
            if playing and updated and updated.year > 1601:
                position += (datetime.now(timezone.utc) - updated).total_seconds()
        except Exception:
            pass
        if duration > 0:
            position = max(0.0, min(position, duration))

        self.changed.emit({
            "active": True,
            "title": title,
            "artist": artist,
            "album": props.album_title or "",
            "playing": playing,
            "position": position,
            "duration": max(duration, 0.0),
            "art": self._last_art,
            "app": session.source_app_user_model_id or "",
            "can_seek": _can_seek(info),
        })

    async def _read_thumbnail(self, ref) -> bytes | None:
        if ref is None:
            return None
        try:
            stream = await ref.open_read_async()
            size = int(stream.size)
            if size <= 0:
                return None
            buf = Buffer(size)
            buf = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            return bytes(memoryview(buf))[: buf.length]
        except Exception:
            return None


# --------------------------------------------------------------------------- #
# Weather (Open-Meteo: free, no API key)
# --------------------------------------------------------------------------- #
WEATHER_CODES = {
    0: ("Clear", "☀️"), 1: ("Mostly clear", "🌤️"), 2: ("Partly cloudy", "⛅"),
    3: ("Cloudy", "☁️"), 45: ("Fog", "🌫️"), 48: ("Fog", "🌫️"),
    51: ("Light drizzle", "🌦️"), 53: ("Drizzle", "🌦️"), 55: ("Heavy drizzle", "🌧️"),
    61: ("Light rain", "🌦️"), 63: ("Rain", "🌧️"), 65: ("Heavy rain", "🌧️"),
    66: ("Freezing rain", "🌧️"), 67: ("Freezing rain", "🌧️"),
    71: ("Light snow", "🌨️"), 73: ("Snow", "🌨️"), 75: ("Heavy snow", "❄️"),
    77: ("Snow grains", "🌨️"), 80: ("Showers", "🌦️"), 81: ("Showers", "🌧️"),
    82: ("Violent showers", "⛈️"), 85: ("Snow showers", "🌨️"), 86: ("Snow showers", "🌨️"),
    95: ("Thunderstorm", "⛈️"), 96: ("Thunderstorm", "⛈️"), 99: ("Thunderstorm", "⛈️"),
}


def _get_json(url: str, timeout: float = 10.0):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "personal-ui-widget"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class WeatherService(QThread):
    changed = Signal(dict)

    REFRESH_SECONDS = 15 * 60

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self._wake = threading.Event()
        self._stop = False
        self._place = None  # (name, lat, lon)

    def refresh(self):
        self._place = None
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()
        self.wait(2000)

    def _locate(self):
        city = (self.config.get("city") or "").strip()
        if city:
            q = urllib.parse.urlencode({"name": city, "count": 1})
            res = _get_json(f"https://geocoding-api.open-meteo.com/v1/search?{q}")
            hit = (res.get("results") or [None])[0]
            if hit:
                return hit["name"], hit["latitude"], hit["longitude"]
        # Fallback: approximate location from the public IP address.
        res = _get_json("http://ip-api.com/json/?fields=status,city,lat,lon")
        if res.get("status") == "success":
            return res["city"], res["lat"], res["lon"]
        return None

    def run(self):
        while not self._stop:
            try:
                if self._place is None:
                    self._place = self._locate()
                if self._place:
                    name, lat, lon = self._place
                    unit = self.config.get("temperature_unit", "celsius")
                    q = urllib.parse.urlencode({
                        "latitude": lat, "longitude": lon,
                        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                                   "weather_code,wind_speed_10m,is_day",
                        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                        "hourly": "precipitation_probability,weather_code",
                        "forecast_days": 2, "timezone": "auto",
                        "temperature_unit": unit,
                    })
                    res = _get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
                    cur, day = res["current"], res["daily"]
                    code = int(cur.get("weather_code", 0))
                    label, icon = WEATHER_CODES.get(code, ("—", "🌡️"))
                    if code in (0, 1) and not cur.get("is_day", 1):
                        icon = "🌙"
                    self.changed.emit({
                        "ok": True, "place": name, "label": label, "icon": icon,
                        "temp": cur["temperature_2m"], "feels": cur["apparent_temperature"],
                        "humidity": cur["relative_humidity_2m"], "wind": cur["wind_speed_10m"],
                        "high": day["temperature_2m_max"][0], "low": day["temperature_2m_min"][0],
                        "rain": (day.get("precipitation_probability_max") or [None])[0],
                        "unit": "°F" if unit == "fahrenheit" else "°C",
                        "rain_soon": _rain_soon(res.get("hourly") or {}),
                    })
                    wait = self.REFRESH_SECONDS
                else:
                    self.changed.emit({"ok": False})
                    wait = 120
            except Exception:
                self.changed.emit({"ok": False})
                wait = 120
            self._wake.wait(wait)
            self._wake.clear()


def _rain_soon(hourly: dict, hours: int = 3, min_prob: int = 60) -> dict | None:
    """First hour in the next few with likely rain: {"time": "15:00", "prob": 80}."""
    from datetime import datetime, timedelta
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    times = hourly.get("time") or []
    probs = hourly.get("precipitation_probability") or []
    codes = hourly.get("weather_code") or []
    for t, prob, code in zip(times, probs, codes):
        try:
            when = datetime.fromisoformat(t)
        except ValueError:
            continue
        if when < now + timedelta(hours=1) or when > now + timedelta(hours=hours):
            continue
        if prob is not None and prob >= min_prob and code is not None and int(code) >= 51:
            return {"time": when.strftime("%H:%M"), "prob": int(prob), "at": t}
    return None


# --------------------------------------------------------------------------- #
# Synced lyrics (LRCLIB, a free open lyrics database; sends title/artist only)
# --------------------------------------------------------------------------- #
_LRC_LINE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")


def parse_lrc(text: str) -> list[tuple[float, str]]:
    lines = []
    for raw in (text or "").splitlines():
        stamps = list(_LRC_LINE.finditer(raw))
        if not stamps:
            continue
        words = raw[stamps[-1].end():].strip()
        for m in stamps:
            lines.append((int(m.group(1)) * 60 + float(m.group(2)), words))
    lines.sort(key=lambda x: x[0])
    return lines


def _clean_title(title: str) -> str:
    t = re.sub(r"\s*[\(\[][^\)\]]*(remaster|live|version|edit|official|audio|video|lyrics?)"
               r"[^\)\]]*[\)\]]", "", title, flags=re.I)
    return re.sub(r"\s+-\s+.*(remaster|version|edit).*$", "", t, flags=re.I).strip() or title


class LyricsService(QThread):
    """Fetches time-synced lyrics for the current song, one request at a time."""

    ready = Signal(object, object)       # key, {"synced": [(s, line)] | None, "plain": [line] | None} or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._want = None
        self._wake = threading.Event()
        self._stop = False
        self._cache: dict = {}

    def request(self, key, title: str, artist: str, duration: float):
        self._want = (key, title, artist, duration)
        self._wake.set()

    def stop(self):
        self._stop = True
        self._wake.set()
        self.wait(3000)

    def _fetch(self, title: str, artist: str, duration: float):
        """{"synced": [(seconds, line)] or None, "plain": [line] or None}, or None."""
        base = "https://lrclib.net/api"
        tries = [{"track_name": title, "artist_name": artist}]
        clean = _clean_title(title)
        if clean != title:
            tries.append({"track_name": clean, "artist_name": artist})
        plain = None
        for q in tries:
            params = dict(q)
            if duration > 0:
                params["duration"] = int(round(duration))
            results = []
            try:
                results.append(_get_json(f"{base}/get?{urllib.parse.urlencode(params)}", timeout=8))
            except Exception:
                pass
            try:
                results.extend(_get_json(f"{base}/search?{urllib.parse.urlencode(q)}", timeout=8) or [])
            except Exception:
                pass
            for res in results:
                if not isinstance(res, dict):
                    continue
                if res.get("syncedLyrics"):
                    return {"synced": parse_lrc(res["syncedLyrics"]), "plain": None}
                if plain is None and res.get("plainLyrics"):
                    plain = [ln.strip() for ln in res["plainLyrics"].splitlines()]
        return {"synced": None, "plain": plain} if plain else None

    def run(self):
        while not self._stop:
            self._wake.wait()
            self._wake.clear()
            if self._stop or self._want is None:
                continue
            key, title, artist, duration = self._want
            if key not in self._cache:
                self._cache[key] = self._fetch(title, artist, duration)
            if self._want is not None and self._want[0] == key:
                self.ready.emit(key, self._cache[key])


# --------------------------------------------------------------------------- #
# Volume changes (for the island's volume pop-up)
# --------------------------------------------------------------------------- #
class VolumeWatcher(QThread):
    """Polls the default speaker's volume; emits (level 0..1, muted) on change."""

    changed = Signal(float, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def stop(self):
        self._stop = True
        self.wait(2000)

    def run(self):
        import comtypes
        from .audio_dev import DefaultVolume
        comtypes.CoInitialize()
        speakers = DefaultVolume()
        try:
            ev, last, got_at = None, None, 0.0
            while not self._stop:
                now = time.monotonic()
                try:
                    if ev is None or now - got_at > 2:      # follow default-device changes
                        ev, switched = speakers.get()
                        if switched:
                            last = None                         # don't pop up on a device switch
                        got_at = now
                    if ev is not None:
                        cur = (round(float(ev.GetMasterVolumeLevelScalar()), 3), bool(ev.GetMute()))
                        if last is not None and (abs(cur[0] - last[0]) > 0.004 or cur[1] != last[1]):
                            self.changed.emit(cur[0], cur[1])
                        last = cur
                except Exception:
                    ev = None
                    speakers.reset()
                time.sleep(0.12)
        finally:
            ev = None
            speakers.reset()
            comtypes.CoUninitialize()


# --------------------------------------------------------------------------- #
# System stats
# --------------------------------------------------------------------------- #
class SystemService(QObject):
    changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        psutil.cpu_percent(interval=None)  # prime

    def poll(self):
        bat = psutil.sensors_battery()
        self.changed.emit({
            "cpu": psutil.cpu_percent(interval=None),
            "ram": psutil.virtual_memory().percent,
            "battery": bat.percent if bat else None,
            "plugged": bat.power_plugged if bat else None,
        })


# --------------------------------------------------------------------------- #
# Audio capture (WASAPI loopback = "what you hear")
# --------------------------------------------------------------------------- #
class AudioCapture:
    """Captures the default output device in a background thread.

    `spectrum(n_bars)` returns values in 0..1 for log-spaced frequency bands.
    Re-opens automatically when the default output device changes.
    """

    FFT_SIZE = 2048
    HISTORY_SECONDS = 12

    def __init__(self):
        self._lock = threading.Lock()
        self._buf = np.zeros(self.FFT_SIZE, dtype=np.float32)
        self._rate = 48000
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._window = np.hanning(self.FFT_SIZE).astype(np.float32)
        self._edges_cache: dict = {}
        # last HISTORY_SECONDS of mono audio, for song recognition
        self._hist = np.zeros(self._rate * self.HISTORY_SECONDS, dtype=np.float32)
        self._hist_pos = 0
        self._thread.start()

    def close(self):
        self._stop = True

    def _run(self):
        try:
            import pyaudiowpatch as pyaudio
        except Exception:
            return
        while not self._stop:
            pa = None
            stream = None
            try:
                pa = pyaudio.PyAudio()
                wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
                device = speakers
                if not speakers.get("isLoopbackDevice"):
                    for lb in pa.get_loopback_device_info_generator():
                        if speakers["name"] in lb["name"]:
                            device = lb
                            break
                channels = max(1, int(device["maxInputChannels"]))
                rate = int(device["defaultSampleRate"])
                with self._lock:
                    if rate != self._rate:
                        self._rate = rate
                        self._hist = np.zeros(rate * self.HISTORY_SECONDS, dtype=np.float32)
                        self._hist_pos = 0
                default_name = speakers["name"]

                def callback(data, frames, _time, _status):
                    samples = np.frombuffer(data, dtype=np.float32)
                    if channels == 2:                    # the usual case: cheaper than mean()
                        samples = (samples[0::2] + samples[1::2]) * 0.5
                    elif channels > 1:
                        samples = samples.reshape(-1, channels).mean(axis=1)
                    with self._lock:
                        n = len(samples)
                        if n >= self.FFT_SIZE:
                            self._buf[:] = samples[-self.FFT_SIZE:]
                        else:
                            self._buf[:-n] = self._buf[n:]
                            self._buf[-n:] = samples
                        h = self._hist
                        n = min(n, len(h))
                        end = self._hist_pos + n
                        if end <= len(h):
                            h[self._hist_pos:end] = samples[-n:]
                        else:
                            k = len(h) - self._hist_pos
                            h[self._hist_pos:] = samples[-n:][:k]
                            h[:end - len(h)] = samples[-n:][k:]
                        self._hist_pos = end % len(h)
                    return (None, pyaudio.paContinue)

                stream = pa.open(format=pyaudio.paFloat32, channels=channels,
                                 rate=self._rate, input=True,
                                 input_device_index=device["index"],
                                 frames_per_buffer=1024, stream_callback=callback)   # ~47 calls/s
                stream.start_stream()
                # Watch for default device changes (e.g. headphones plugged in).
                while not self._stop and stream.is_active():
                    time.sleep(5.0)                 # each probe enumerates all devices
                    probe = pyaudio.PyAudio()
                    try:
                        api = probe.get_host_api_info_by_type(pyaudio.paWASAPI)
                        now = probe.get_device_info_by_index(api["defaultOutputDevice"])["name"]
                    finally:
                        probe.terminate()
                    if now != default_name:
                        break
            except Exception:
                time.sleep(3.0)
            finally:
                try:
                    if stream:
                        stream.stop_stream()
                        stream.close()
                except Exception:
                    pass
                if pa:
                    pa.terminate()
                with self._lock:
                    self._buf[:] = 0

    def recent(self, seconds: float) -> tuple[np.ndarray, int]:
        """Return the last `seconds` of captured audio (mono float32) and its rate."""
        with self._lock:
            ordered = np.concatenate((self._hist[self._hist_pos:], self._hist[:self._hist_pos]))
            rate = self._rate
        n = int(min(seconds, self.HISTORY_SECONDS) * rate)
        return ordered[-n:].copy(), rate

    def _edges(self, n_bars: int):
        key = (n_bars, self._rate)
        if key not in self._edges_cache:
            freqs = np.geomspace(35, 16000, n_bars + 1)
            bins = np.round(freqs * self.FFT_SIZE / self._rate).astype(int)
            bins = np.clip(bins, 1, self.FFT_SIZE // 2)
            # Make every band at least one bin wide.
            for i in range(1, len(bins)):
                if bins[i] <= bins[i - 1]:
                    bins[i] = bins[i - 1] + 1
            self._edges_cache[key] = bins
        return self._edges_cache[key]

    def spectrum(self, n_bars: int) -> np.ndarray:
        with self._lock:
            samples = self._buf.copy()
        mag = np.abs(np.fft.rfft(samples * self._window))
        edges = self._edges(n_bars)
        bands = np.array([mag[edges[i]:edges[i + 1]].max() if edges[i + 1] <= len(mag) else 0.0
                          for i in range(n_bars)], dtype=np.float32)
        db = 20 * np.log10(bands + 1e-9)
        # Tilt: high frequencies naturally carry less energy.
        db += np.linspace(0, 12, n_bars)
        return np.clip((db + 20) / 60, 0.0, 1.0)
