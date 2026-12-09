# Re Dynamic

A Dynamic Island and audio visualizer made for this laptop (1920×1080 at 125%, dark mode, taskbar set to auto-hide).

## What's in it

**Island** (attached to the top edge like a notch). When you're not using it, it shrinks to a thin bar. Move your cursor to the top center to open it.
- When collapsed: the clock and weather, or the current song when music is playing. A badge shows how many assignments are due in the next 48 hours.
- **Home** tab: now playing (album art, progress, previous/play/next), clock and date, weather, and battery/CPU/RAM rings.
- **Assignments** tab: add, edit, check off and delete assignments. Edit the title and course inline. Click the deadline chip to open a calendar with quick picks (Today, Tomorrow, Next week), time presets, a custom time and *No deadline*. Press Done, click away to keep your pick, or press Esc to cancel. Status tags read *Overdue*, *in 5h*, *Tomorrow* and so on.
- **Shortcuts:** **Win+Alt+I** opens or closes the island; **Win+Alt+L** opens the island on the Lyrics tab.
- **Pop-ups:** the island briefly shows volume changes (with a level bar), assignment reminders (24 h, 3 h and 1 h before the deadline, and once when it is overdue), and *Rain likely around 15:00* when rain is coming in the next few hours. Pop-ups that arrive while the island is open wait until you close it.
- **Focus timer:** click the timer button next to the gear (or use the tray menu) to start a focus session, 25 min by default. The notch shows a ring and the countdown instead of the eyes. While music plays, a thin green line along the bottom shows progress. When it ends, a 5-minute break starts on its own.
- **Lyrics tab:** press **Win+Alt+L**, click the lyrics button at the top right of the music card or the album cover, choose **Lyrics** in the tray menu, or open the island and pick the tab. The island grows bigger and takes the album's color, Spotify-style:
  - Upcoming lines are dark. The line being sung fills from dark to white as it goes, sung lines stay white, and instrumental breaks show three dots that light up one by one.
  - The lyrics scroll smoothly to keep the current line near the top. Scroll with the mouse wheel to read ahead; after a few seconds it follows the song again.
  - Click a line to jump to it (Spotify and other players that allow seeking). For songs from Discord, where the timing is only an estimate, clicking the line being sung re-syncs the lyrics.
  - A slim player bar at the bottom shows the song, a progress bar you can click, and previous/play/next.
  - Lines only carry a start time, so the fill runs at a singing-like pace and always finishes before the next line.
- **Stats tab:** your week at a glance: focus minutes today (with the last 7 days as small bars), your focus streak (days in a row with 10+ minutes of focus), assignments checked off this week, your top 5 songs (a play counts after 30 seconds) and top artists with minutes listened. Kept in `data/stats.json` for 60 days.
- **Greets you:** when the app starts, and when you come back after 10+ minutes away, the eyes wake up and the island says "Good morning, Re" ("Selamat pagi, Re" in Bahasa Indonesia), plus how many assignments are due today or the weather. Late at night it asks "Still up, Re?".
- **Your notes:** write short notes in Settings; one shows every 30 minutes (adjustable) while you're at the PC, in order.
- **Favorite artists:** tap ♥ in the Lyrics tab (or list them in Settings). When one of their songs starts, the eyes turn into sparkly stars and hop.
- **Synced lyrics:** when the island is open, the line being sung replaces the album name. Lyrics come from [LRCLIB](https://lrclib.net), a free lyrics database; only the song title, artist and length are sent.
- **Eyes:** besides following your cursor, they get sleepy sooner at night (23:00–06:00), wink when you check off an assignment, look worried while something is overdue, smile when a focus session ends, and blink awake when music stops.

**Visualizer**: a separate floating widget that reacts to whatever your PC is playing. Its colors come from the current song's album art. When nothing is playing it uses your Windows accent (red).
- Drag it anywhere. Turn on **Lock visualizer** in the tray menu to make it click-through.

Both widgets hide on their own when a game or video goes full screen.

## Discord music (Cloudy)
Discord doesn't report a bot's music to Windows, so the island has two other ways to find out what's playing:

1. **Your own helper bot** (exact title, artist, cover and length). Open tray → **Discord music setup…** and follow the four steps: create a free bot in the Developer Portal, turn on *Message Content Intent*, paste its token, then invite it to the servers you manage. It reads Cloudy's "Now playing" messages and shows the song only while you and Cloudy are in the same voice channel. The tag **via Cloudy** shows where the info came from. Pause/skip still go through Cloudy itself.
2. **Song recognition** (in servers where you can't add bots). When Discord is playing sound and nothing else knows the song, the app sends a short audio fingerprint to Shazam about every 35 seconds and shows the match. You can turn this off in the same setup window.

The order the island uses: music playing in Windows (Spotify, browser) → Cloudy through your bot → recognized song → paused Windows media.

To follow a different bot, change the bot names in the setup window. If a song shows up wrong, the bot's last 40 raw messages are saved in `data/discord_debug.jsonl` so the parser can be adjusted.

Your bot token is stored in `data/config.json` on this PC. Don't share that file.

## Settings
Click the tray icon (bottom right, near the clock) to open **Settings**. Changes apply right away.
- **Island:** attach to the top edge (notch style); minimize to a thin bar when not hovered; show briefly when the song changes; open on hover or on click; hover delay; eyes on the idle island (a short notch with only the eyes; they follow your cursor, blink and fall asleep when you are away, and hide while you hover); frosted-glass blur behind the island; opacity (50–100 %); 24-hour clock; hide over full-screen apps.
- **Weather:** city (empty = auto-detect) and °C/°F.
- **Visualizer:** show; style: *Rise from the taskbar* (bars grow from the taskbar edge across the screen and follow an auto-hide taskbar), *Glass widget* (a frosted card like the island, with the song and bars; drag it while unlocked), or *Both*; always on top; widget only: lock position (click-through), number of bars, reset position. The widget uses the island's blur and opacity settings.
- **Personal:** your name, greeting language (English or Bahasa Indonesia), greet me on/off with a *Say hi now* button, app name, favorite artists, your notes and how often they show (with *Show one now*).
- **Notifications:** volume pop-up, assignment reminders, rain alerts, synced lyrics (each can be turned off).
- **Focus timer:** focus length (10–60 min) and break length (3–15 min).
- **General:** start with Windows, Discord music setup, open the data folder.

Right-click the tray icon for quick toggles and **Quit**.

## Running
- Double-click **`Re Dynamic.lnk`** in this folder. It opens the packaged app, `bin\Re Dynamic\Re Dynamic.exe`, which doesn't need Python. If you rename the app in Settings, the shortcuts are renamed too.
- To run from source instead:
  ```powershell
  & "E:\personal ui\.venv\Scripts\pythonw.exe" "E:\personal ui\main.py"
  ```
- To rebuild the .exe after changing the code (takes a few minutes):
  ```powershell
  cd "E:\personal ui"; .venv\Scripts\python.exe -m PyInstaller --noconfirm --windowed --name "Re Dynamic" --icon "E:\personal ui\assets\icon.ico" --distpath bin --workpath build --specpath build --collect-submodules winrt --collect-all shazamio_core --collect-all shazamio --hidden-import pyaudiowpatch --hidden-import comtypes.stream main.py
  ```
  The .exe uses the same `data` folder as the source version.
- It starts with Windows through a shortcut in your Startup folder. Turn that off from the tray menu.

## Data
Everything is stored in `data/`:
- `assignments.json`: your assignments
- `config.json`: settings. `city` sets the weather location; leave it empty to detect it automatically from your connection.
- `stats.json`: listening, focus and assignment counts for the Stats tab (last 60 days)
- `app.log`: error log (kept under about 1 MB, with two older copies)

Weather comes from [Open-Meteo](https://open-meteo.com) (free, no account needed). Media info comes from Windows' own media controls, so it works with Spotify, YouTube in a browser, Media Player and others.

## Reinstalling dependencies
```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```
