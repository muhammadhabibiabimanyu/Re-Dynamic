"""Volume control of Windows' default speakers, rebuilt only when the default
device changes. pycaw's GetSpeakers() reads every property of the device
(~25 ms); asking for the default device's id is ~2 ms."""
from __future__ import annotations

from ctypes import POINTER, cast

E_RENDER, E_MULTIMEDIA = 0, 1


class DefaultVolume:
    """Call get() from a thread that called CoInitialize, and keep it on that thread."""

    def __init__(self):
        self._enum = None
        self._id = None
        self.ev = None

    def get(self):
        """(IAudioEndpointVolume or None, True if the default device just changed)."""
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        if self._enum is None:
            self._enum = AudioUtilities.GetDeviceEnumerator()
        dev = self._enum.GetDefaultAudioEndpoint(E_RENDER, E_MULTIMEDIA)
        dev_id = dev.GetId()
        if dev_id == self._id and self.ev is not None:
            return self.ev, False
        self.ev = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                       POINTER(IAudioEndpointVolume))
        self._id = dev_id
        return self.ev, True

    def reset(self):
        self._enum = self._id = self.ev = None
