"""Now-playing info from a Discord music bot (e.g. Cloudy) via YOUR OWN helper bot.

How it works
------------
You create a small Discord bot (free) and add it to the servers where you
play music. Over the official bot gateway it sees the "Now playing" messages
that Cloudy posts, plus who is in which voice channel. The island shows the
track only while Cloudy is in the same voice channel as you (the owner of
the helper bot).

Nothing here uses your personal Discord account.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.request
from collections import deque

from PySide6.QtCore import QThread, Signal

from .store import DATA_DIR

API = "https://discord.com/api/v10"
GATEWAY = "wss://gateway.discord.gg/?v=10&encoding=json"
# GUILDS | GUILD_VOICE_STATES | GUILD_MESSAGES | MESSAGE_CONTENT
INTENTS = (1 << 0) | (1 << 7) | (1 << 9) | (1 << 15)
# View Channels + Read Message History
INVITE_PERMISSIONS = 1024 + 65536
DEBUG_LOG = DATA_DIR / "discord_debug.jsonl"

TIME_RE = re.compile(r"(?<![\d:])(\d{1,2}:)?\d{1,2}:\d{2}(?![\d:])")
LINK_RE = re.compile(r"\[((?:[^\[\]]|\[[^\]]*\])+)\]\((https?://[^)\s]+)\)")
CUSTOM_EMOJI_RE = re.compile(r"<a?:\w+:\d+>")
MENTION_RE = re.compile(r"<[@#!&]+\d+>")
# "-# 👥 Requested by <@123…>" (Cloudy) or "Requested by: name"
REQUESTER_RE = re.compile(r"(?:requested|queued|added)\s+by\s*[:\-–]?\s*(?:<@!?(\d+)>|([^\n•|<]+))",
                          re.I)
GENERIC = re.compile(r"^(now\s*playing|started\s*playing|playing|music\s*player|track|song|"
                     r"currently\s*playing|player)\s*[:!.]*$", re.I)
NOW_PLAYING_HINT = re.compile(r"now\s*playing|started\s*playing|\bplaying\b|nowplaying|"
                              r"🎶|🎵|🎧|💿|📀", re.I)


class InvalidToken(Exception):
    pass


class MissingIntent(Exception):
    pass


def app_id_from_token(token: str) -> str | None:
    """The first part of a bot token is the bot's user id in base64."""
    import base64
    try:
        part = token.split(".")[0]
        part += "=" * (-len(part) % 4)
        value = base64.b64decode(part).decode()
        return value if value.isdigit() else None
    except Exception:
        return None


def invite_url(token: str) -> str | None:
    app_id = app_id_from_token(token)
    if not app_id:
        return None
    return (f"https://discord.com/oauth2/authorize?client_id={app_id}"
            f"&scope=bot&permissions={INVITE_PERMISSIONS}")


# --------------------------------------------------------------------------- #
# Parsing a "Now playing" message (embeds or the newer component layouts)
# --------------------------------------------------------------------------- #
def _clean(text: str) -> str:
    text = CUSTOM_EMOJI_RE.sub("", text)
    text = MENTION_RE.sub("", text)
    text = re.sub(r"[*_`~|>]+", "", text)
    text = re.sub(r"^[^\w\[(\"']+", "", text.strip())   # leading emoji / bullets
    return re.sub(r"\s+", " ", text).strip()


def _seconds(stamp: str) -> int:
    parts = [int(p) for p in stamp.split(":")]
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def _collect(payload: dict) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """Return (texts, image_urls, (field_name, field_value) pairs)."""
    texts: list[str] = []
    images: list[str] = []
    fields: list[tuple[str, str]] = []
    if payload.get("content"):
        texts.append(payload["content"])
    for e in payload.get("embeds") or []:
        if e.get("author", {}).get("name"):
            texts.append(e["author"]["name"])
        for key in ("title", "description"):
            if e.get(key):
                texts.append(e[key])
        for f in e.get("fields") or []:
            fields.append((f.get("name", ""), f.get("value", "")))
            texts.append(f"{f.get('name', '')}: {f.get('value', '')}")
        if e.get("footer", {}).get("text"):
            texts.append(e["footer"]["text"])
        for key in ("thumbnail", "image"):
            url = (e.get(key) or {}).get("url")
            if url:
                images.append(url)

    def walk(comps):
        for c in comps or []:
            t = c.get("type")
            if t == 10 and c.get("content"):            # text display
                texts.append(c["content"])
            elif t == 11:                                # thumbnail
                url = (c.get("media") or {}).get("url")
                if url:
                    images.append(url)
            elif t == 12:                                # media gallery
                for item in c.get("items") or []:
                    url = (item.get("media") or {}).get("url")
                    if url:
                        images.append(url)
            if c.get("accessory"):
                walk([c["accessory"]])
            walk(c.get("components"))

    walk(payload.get("components"))
    return texts, images, fields


def parse_now_playing(payload: dict) -> dict | None:
    texts, images, fields = _collect(payload)
    blob = "\n".join(texts)
    if not blob.strip():
        return None
    paused = bool(re.search(r"\bpaused\b", blob, re.I)) and not re.search(r"resum|unpaus", blob, re.I)
    if not NOW_PLAYING_HINT.search(blob) and not (paused and LINK_RE.search(blob)):
        return None
    if re.search(r"added\s+to\s+(the\s+)?queue|queued|enqueued", blob, re.I) and \
            not re.search(r"now\s*playing", blob, re.I):
        return None   # "Added to queue" is not the current song

    title = ""
    m = LINK_RE.search(blob)
    if m:
        title = _clean(m.group(1))
    if not title:
        for t in texts:
            for line in t.splitlines():
                c = _clean(line)
                c = re.sub(r"^(now\s*playing|started\s*playing|playing)\s*[:\-–]?\s*", "", c, flags=re.I)
                if c and not GENERIC.match(c) and not TIME_RE.fullmatch(c) and len(c) > 1 \
                        and not re.match(r"(requested|added)\s+by", c, re.I):
                    title = c
                    break
            if title:
                break
    title = TIME_RE.sub("", title)
    title = re.sub(r"\(\s*\)|\[\s*\]", "", title)          # empty "( )" left by a stamp
    title = re.sub(r"[\s\-–|•·]+$", "", title).strip()
    if not title:
        return None

    artist = ""
    for name, value in fields:
        if re.search(r"author|artist|uploader|channel|by\b", name, re.I) and \
                not re.search(r"request", name, re.I):
            artist = _clean(LINK_RE.sub(r"\1", value))
            break
    if not artist:
        m = re.search(r"(?:^|\n|\s)(?:by|artist|author|uploader)\s*[:\-–]?\s*([^\n|•·]+)", blob, re.I)
        if m and not re.search(r"request", blob[max(0, m.start() - 12):m.start() + 4], re.I):
            artist = _clean(LINK_RE.sub(r"\1", m.group(1)))
    if not artist and " - " in title:
        artist, title = [s.strip() for s in title.split(" - ", 1)]

    position = duration = 0
    # "1:23 / 3:54" or "`1:05` ▬▬🔘▬▬ `5:44`": two stamps on one line = position, length
    for line in blob.splitlines():
        found = [x.group(0) for x in TIME_RE.finditer(line)]
        if len(found) >= 2:
            position, duration = _seconds(found[0]), _seconds(found[-1])
            if position > duration:
                position = 0
            break
    if not duration:
        stamps = [_seconds(s.group(0)) for s in TIME_RE.finditer(blob)]
        if stamps:
            duration = max(stamps)

    art = next((u for u in images if "emoji" not in u and "avatars" not in u), None)
    requester_id = requester = None
    m = REQUESTER_RE.search(blob)
    if m:
        requester_id = m.group(1)
        if not requester_id:
            requester = _clean(m.group(2))[:40] or None
    return {"title": title[:200], "artist": artist[:120], "duration": duration,
            "position": position, "art_url": art, "paused": paused,
            "requester_id": requester_id, "requester": requester}


# --------------------------------------------------------------------------- #
# Gateway client
# --------------------------------------------------------------------------- #
class DiscordService(QThread):
    changed = Signal(dict)
    status = Signal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self._stop = False
        self._restart = False
        self.status_text = "Not set up"
        self._token = None
        self._people: dict[str, str] = {}      # Discord user id -> display name
        self._art_cache: dict[str, bytes | None] = {}
        self._reset_state()

    def _reset_state(self):
        self.owner_ids: set[str] = set()
        self.me_id = None
        self.voice: dict[str, dict[str, str]] = {}      # guild -> user -> channel
        self.music_bots: set[str] = set()
        self.bot_names: dict[str, str] = {}
        self.tracks: dict[str, dict] = {}               # guild -> track
        self.msg_guild: dict[str, str] = {}             # cloudy message id -> guild
        self._last_emit = None

    # ---- control ---- #
    def restart(self):
        self._restart = True

    def stop(self):
        self._stop = True
        self.wait(3000)

    def _set_status(self, text: str):
        self.status_text = text
        self.status.emit(text)

    def _names(self) -> list[str]:
        names = self.config.get("discord_music_bots") or ["cloudy"]
        return [n.lower().strip() for n in names if n.strip()]

    def _is_music_bot(self, user: dict | None) -> bool:
        if not user or not user.get("bot"):
            return False
        label = f"{user.get('username', '')} {user.get('global_name') or ''}".lower()
        if any(n in label for n in self._names()):
            self.music_bots.add(user["id"])
            self.bot_names[user["id"]] = user.get("global_name") or user.get("username") or "Bot"
            return True
        return user.get("id") in self.music_bots

    # ---- thread ---- #
    def run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(self._main())

    async def _main(self):
        backoff = 2
        while not self._stop:
            token = (self.config.get("discord_bot_token") or "").strip()
            self._restart = False
            if not token:
                self._set_status("Not set up")
                self._emit_inactive()
                await self._idle_until_restart()
                continue
            try:
                self._reset_state()
                await self._session(token)
                backoff = 2
            except InvalidToken:
                self._set_status("Token rejected by Discord - paste it again")
                self._emit_inactive()
                await self._idle_until_restart()
            except MissingIntent:
                self._set_status("Turn on 'Message Content Intent' for your bot in the Developer Portal")
                self._emit_inactive()
                await self._idle_until_restart(timeout=60)
            except Exception as exc:  # network trouble: retry
                self._set_status(f"Reconnecting… ({type(exc).__name__})")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    async def _idle_until_restart(self, timeout: float | None = None):
        start = time.monotonic()
        while not self._stop and not self._restart:
            if timeout and time.monotonic() - start > timeout:
                return
            await asyncio.sleep(0.5)

    def _rest(self, path: str, token: str):
        req = urllib.request.Request(API + path, headers={
            "Authorization": f"Bot {token}", "User-Agent": "DiscordBot (personal-ui, 1.0)"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise InvalidToken() from e
            raise

    async def _session(self, token: str):
        import websockets

        self._token = token
        loop = asyncio.get_running_loop()
        info = await loop.run_in_executor(None, self._rest, "/oauth2/applications/@me", token)
        team = info.get("team") or {}
        if team:
            self.owner_ids = {m["user"]["id"] for m in team.get("members", [])}
        elif info.get("owner"):
            self.owner_ids = {info["owner"]["id"]}

        self._set_status("Connecting…")
        async with websockets.connect(GATEWAY, max_size=2 ** 23, open_timeout=20) as ws:
            hello = json.loads(await ws.recv())
            interval = hello["d"]["heartbeat_interval"] / 1000
            seq = {"s": None}

            async def heartbeat():
                while True:
                    await asyncio.sleep(interval)
                    await ws.send(json.dumps({"op": 1, "d": seq["s"]}))

            await ws.send(json.dumps({"op": 2, "d": {
                "token": token, "intents": INTENTS,
                "properties": {"os": "windows", "browser": "personal-ui", "device": "personal-ui"},
            }}))
            hb = asyncio.create_task(heartbeat())
            ticker = asyncio.create_task(self._ticker())
            try:
                while not self._stop and not self._restart:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue
                    msg = json.loads(raw)
                    op = msg.get("op")
                    if msg.get("s") is not None:
                        seq["s"] = msg["s"]
                    if op == 0:
                        self._dispatch(msg["t"], msg["d"])
                    elif op == 1:
                        await ws.send(json.dumps({"op": 1, "d": seq["s"]}))
                    elif op in (7, 9):
                        raise ConnectionError("gateway asked to reconnect")
            except websockets.ConnectionClosed as exc:
                code = getattr(exc, "code", None) or getattr(getattr(exc, "rcvd", None), "code", None)
                if code == 4004:
                    raise InvalidToken() from exc
                if code == 4014:
                    raise MissingIntent() from exc
                raise
            finally:
                hb.cancel()
                ticker.cancel()

    async def _ticker(self):
        while True:
            self._emit()
            await asyncio.sleep(1.0)

    # ---- events ---- #
    def _dispatch(self, t: str, d: dict):
        if t == "READY":
            self.me_id = d["user"]["id"]
            n = len(d.get("guilds", []))
            self._set_status(f"Connected as {d['user']['username']} · {n} server(s)")
        elif t == "GUILD_CREATE":
            gid = d["id"]
            for m in d.get("members", []):
                self._is_music_bot(m.get("user"))
            states = self.voice.setdefault(gid, {})
            for vs in d.get("voice_states", []):
                if vs.get("channel_id"):
                    states[vs["user_id"]] = vs["channel_id"]
                    self._is_music_bot((vs.get("member") or {}).get("user"))
        elif t == "VOICE_STATE_UPDATE":
            gid = d.get("guild_id")
            if not gid:
                return
            self._is_music_bot((d.get("member") or {}).get("user"))
            states = self.voice.setdefault(gid, {})
            if d.get("channel_id"):
                states[d["user_id"]] = d["channel_id"]
            else:
                states.pop(d["user_id"], None)
                if d["user_id"] in self.music_bots:
                    self.tracks.pop(gid, None)
        elif t in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
            gid = d.get("guild_id")
            author = d.get("author")
            known = d.get("id") in self.msg_guild
            if not gid or not (known or self._is_music_bot(author)):
                return
            self._debug(t, d)
            track = parse_now_playing(d)
            if not track:
                return
            self.msg_guild[d["id"]] = gid
            prev = self.tracks.get(gid)
            same = prev and prev["title"] == track["title"] and (
                not prev["artist"] or not track["artist"] or prev["artist"] == track["artist"])
            now = time.monotonic()
            if same:
                # message edited (progress bar / pause): keep timing in sync
                if track["position"]:
                    prev["started"] = now - track["position"]
                if track["paused"] and not prev.get("paused_at"):
                    prev["paused_at"] = now
                elif not track["paused"] and prev.get("paused_at"):
                    prev["started"] += now - prev.pop("paused_at")
                prev["duration"] = track["duration"] or prev["duration"]
                prev["art_url"] = prev["art_url"] or track["art_url"]
                prev["artist"] = prev["artist"] or track["artist"]
                prev["msg"] = d["id"]
                prev.pop("deleted_at", None)
                prev["requester_id"] = prev.get("requester_id") or track["requester_id"]
                prev["requester"] = prev.get("requester") or track["requester"]
            else:
                track["started"] = now - track["position"]
                self._learn_people(gid, d)
                track["msg"] = d["id"]
                track["bot"] = (author or {}).get("id")
                if track["paused"]:
                    track["paused_at"] = now
                self.tracks[gid] = track
            self._emit()
        elif t == "MESSAGE_DELETE":
            gid = self.msg_guild.pop(d.get("id"), None)
            tr = self.tracks.get(gid) if gid else None
            if tr and tr.get("msg") == d.get("id"):
                tr["deleted_at"] = time.monotonic()   # song probably ended

    # ---- who queued the song ---- #
    def _learn_people(self, gid: str, d: dict):
        """Names of users mentioned in the message (the requester), else ask Discord."""
        for u in d.get("mentions") or []:
            member = u.get("member") or {}
            name = member.get("nick") or u.get("global_name") or u.get("username")
            if u.get("id") and name:
                self._people[u["id"]] = name
        rid = None
        m = REQUESTER_RE.search(json.dumps(d.get("components") or []) + json.dumps(d.get("embeds") or []))
        if m:
            rid = m.group(1)
        if rid and rid not in self._people and rid not in self.owner_ids and self._token:
            self._people[rid] = ""                       # asking; don't ask twice
            try:
                asyncio.get_running_loop().run_in_executor(None, self._lookup_person, gid, rid)
            except RuntimeError:
                pass

    def _lookup_person(self, gid: str, uid: str):
        for path in (f"/guilds/{gid}/members/{uid}", f"/users/{uid}"):
            try:
                data = self._rest(path, self._token)
            except Exception:
                continue
            user = data.get("user", data)
            name = data.get("nick") or user.get("global_name") or user.get("username")
            if name:
                self._people[uid] = name
                return

    def _requester(self, track: dict) -> str | None:
        rid = track.get("requester_id")
        if rid:
            if rid in self.owner_ids:
                return "you"
            return self._people.get(rid) or None
        return track.get("requester")

    def _debug(self, t: str, d: dict):
        """Keep the last 40 raw messages from the music bot to tune the parser."""
        try:
            lines = DEBUG_LOG.read_text(encoding="utf-8").splitlines()[-39:] if DEBUG_LOG.exists() else []
            keep = {k: d.get(k) for k in ("id", "content", "embeds", "components", "timestamp")}
            keep["event"] = t
            keep["author"] = (d.get("author") or {}).get("username")
            lines.append(json.dumps(keep, ensure_ascii=False))
            DEBUG_LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    # ---- output ---- #
    def _active_track(self):
        """Track from a server where a music bot shares a voice channel with you."""
        for gid, states in self.voice.items():
            track = self.tracks.get(gid)
            if not track:
                continue
            bot_channel = next((ch for uid, ch in states.items() if uid in self.music_bots), None)
            if not bot_channel:
                continue
            if self.owner_ids and not any(states.get(o) == bot_channel for o in self.owner_ids):
                continue
            deleted = track.get("deleted_at")
            if deleted and time.monotonic() - deleted > 8:
                continue
            return track
        return None

    def _art(self, url: str | None) -> bytes | None:
        if not url:
            return None
        if url not in self._art_cache:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "personal-ui"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    self._art_cache[url] = r.read()
            except Exception:
                self._art_cache[url] = None
            if len(self._art_cache) > 30:
                self._art_cache.pop(next(iter(self._art_cache)))
        return self._art_cache[url]

    def _emit_inactive(self):
        if self._last_emit != "inactive":
            self._last_emit = "inactive"
            self.changed.emit({"active": False})

    def _emit(self):
        track = self._active_track()
        if not track:
            self._emit_inactive()
            return
        now = time.monotonic()
        paused = bool(track.get("paused_at"))
        pos = (track["paused_at"] if paused else now) - track["started"]
        dur = track.get("duration") or 0
        if dur:
            pos = min(pos, dur)
        self._last_emit = "active"
        self.changed.emit({
            "active": True, "source": "discord",
            "title": track["title"], "artist": track["artist"], "album": "",
            "playing": not paused, "position": max(0.0, pos), "duration": dur,
            "art": self._art(track.get("art_url")),
            "app": self.bot_names.get(track.get("bot"), "Discord"),
            "requester": self._requester(track),
        })
