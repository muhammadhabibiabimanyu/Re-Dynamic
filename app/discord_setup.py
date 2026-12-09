"""Small dark dialog to connect your helper bot (opened from the tray icon)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout)

from . import theme as T
from .discord_source import invite_url

QSS = """
QDialog { background: #121214; }
QLabel { color: rgba(255,255,255,190); }
QLabel#h1 { color: #F5F5F7; }
QLabel#status { color: rgba(255,255,255,150); padding: 8px 10px; background: rgba(255,255,255,10); border-radius: 8px; }
QLineEdit { background: rgba(255,255,255,14); color: #F5F5F7; border: 1px solid rgba(255,255,255,24);
            border-radius: 8px; padding: 7px 10px; selection-background-color: rgba(255,255,255,70); }
QLineEdit:focus { border-color: rgba(255,255,255,70); }
QPushButton { background: rgba(255,255,255,18); color: #F5F5F7; border: none; border-radius: 8px; padding: 7px 14px; }
QPushButton:hover { background: rgba(255,255,255,30); }
QPushButton:disabled { color: rgba(255,255,255,70); }
QPushButton#primary { background: #F5F5F7; color: #111; font-weight: 600; }
QPushButton#primary:hover { background: #FFFFFF; }
QCheckBox { color: rgba(255,255,255,190); spacing: 8px; }
"""

STEPS = (
    "<ol style='margin-left:-20px; line-height:150%'>"
    "<li>Open the <b>Developer Portal</b> → <b>New Application</b> (any name, e.g. "
    "<i>Island Helper</i>).</li>"
    "<li>Go to <b>Bot</b> → turn on <b>Message Content Intent</b> → <b>Save</b>.</li>"
    "<li>On the same page press <b>Reset Token</b>, copy it, and paste it below.</li>"
    "<li>Press <b>Invite to a server</b> and add it to each server you manage where you use "
    "Cloudy. It only needs <i>View Channels</i> and <i>Read Message History</i>.</li>"
    "</ol>"
    "<span style='color:rgba(255,255,255,120)'>In servers you can't add bots to, the island "
    "recognizes the song from Discord's audio instead (if enabled below).</span>"
)


class DiscordSetup(QDialog):
    def __init__(self, config, service, on_saved, parent=None):
        super().__init__(parent)
        self.config = config
        self.service = service
        self.on_saved = on_saved
        self.setWindowTitle("Discord music · Personal UI")
        self.setWindowIcon(T.app_icon())
        self.setStyleSheet(QSS)
        self.setMinimumWidth(520)
        self.setFont(T.ui_font(9.5))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)

        h1 = QLabel("Show Cloudy's songs on the island")
        h1.setObjectName("h1")
        h1.setFont(T.ui_font(13, QFont.Weight.DemiBold, display=True))
        lay.addWidget(h1)

        steps = QLabel(STEPS)
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(steps)

        portal = QPushButton("Open Developer Portal")
        portal.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://discord.com/developers/applications")))

        self.token = QLineEdit(config.get("discord_bot_token", ""))
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Paste your bot token here")
        self.token.textChanged.connect(self._update_invite)

        self.show_btn = QPushButton("Show")
        self.show_btn.setCheckable(True)
        self.show_btn.toggled.connect(lambda on: (
            self.token.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
            self.show_btn.setText("Hide" if on else "Show")))
        row = QHBoxLayout()
        row.addWidget(self.token, 1)
        row.addWidget(self.show_btn)

        self.invite = QPushButton("Invite to a server")
        self.invite.clicked.connect(self._open_invite)
        btns = QHBoxLayout()
        btns.addWidget(portal)
        btns.addWidget(self.invite)
        btns.addStretch(1)

        lay.addLayout(btns)
        lay.addLayout(row)

        names_lbl = QLabel("Music bot name(s) to follow, comma separated:")
        self.names = QLineEdit(", ".join(config.get("discord_music_bots") or ["Cloudy"]))
        lay.addWidget(names_lbl)
        lay.addWidget(self.names)

        self.recognize = QCheckBox("When the bot can't see it, recognize songs from Discord's audio "
                                   "(sends a short audio fingerprint to Shazam)")
        self.recognize.setChecked(bool(config.get("recognize_discord_audio", True)))
        lay.addWidget(self.recognize)

        self.status = QLabel()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        service.status.connect(self._set_status)
        self._set_status(service.status_text)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        save = QPushButton("Save && connect")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        bottom.addWidget(close)
        bottom.addWidget(save)
        lay.addLayout(bottom)
        self._update_invite()

    def _set_status(self, text: str):
        self.status.setText(f"Status: {text}")

    def _update_invite(self):
        self.invite.setEnabled(invite_url(self.token.text().strip()) is not None)

    def _open_invite(self):
        url = invite_url(self.token.text().strip())
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _save(self):
        names = [n.strip() for n in self.names.text().split(",") if n.strip()] or ["Cloudy"]
        self.config["discord_bot_token"] = self.token.text().strip()
        self.config["discord_music_bots"] = names
        self.config["recognize_discord_audio"] = self.recognize.isChecked()
        self.config.save()
        self.on_saved()
