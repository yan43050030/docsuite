# Sunny pet system-tray icon (v3.2)
# pystray wrapper. The menu is REBUILT from a plain snapshot dict
# whenever something changes (voice on/off, mic choice, size, hidden,
# health), so menu items carry static checked/visible values and this
# module stays unit-testable without a running icon.
#
# Icon image: the pet's base sprite (or a placeholder disc) with a
# status dot in the bottom-right corner:
#   off -> grey, idle -> blue-grey, session -> green (listening
#   window), listening -> red (recording), thinking -> yellow,
#   speaking -> blue. A failed health check adds a red "!" badge;
#   flash=True draws the dot white (quiet-hours wake flash).

import os, sys, threading

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "libs"))

from PIL import Image, ImageDraw, ImageFont

STATE_COLORS = {
    "off": (150, 150, 150),
    "idle": (110, 140, 190),
    "session": (52, 190, 90),
    "listening": (235, 60, 50),
    "thinking": (245, 185, 40),
    "speaking": (70, 150, 255),
}
STATE_TEXT = {
    "off": "语音已关",
    "idle": "待机中",
    "session": "聆听中（会话窗口）",
    "listening": "录音中",
    "thinking": "思考中",
    "speaking": "说话中",
}
ICON_SIZE = 64


def state_color(state):
    return STATE_COLORS.get(state, STATE_COLORS["idle"])


def state_text(state):
    return STATE_TEXT.get(state, STATE_TEXT["idle"])


def make_icon_image(base_img, state, alert=False, flash=False):
    """base_img: PIL image or None. Returns a 64x64 RGBA image."""
    if base_img is not None:
        img = base_img.convert("RGBA").resize((ICON_SIZE, ICON_SIZE),
                                               Image.LANCZOS)
    else:
        img = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
        d0 = ImageDraw.Draw(img)
        d0.ellipse([6, 6, ICON_SIZE - 6, ICON_SIZE - 6],
                   fill=(255, 183, 197, 255))
        try:
            font = ImageFont.load_default(size=34)
        except Exception:
            font = ImageFont.load_default()
        d0.text((ICON_SIZE // 2, ICON_SIZE // 2), "S",
                fill=(120, 40, 60, 255), font=font, anchor="mm")
    d = ImageDraw.Draw(img)
    color = (255, 255, 255) if flash else state_color(state)
    d.ellipse([ICON_SIZE - 24, ICON_SIZE - 24, ICON_SIZE - 4, ICON_SIZE - 4],
              fill=color + (255,), outline=(255, 255, 255, 255), width=2)
    if alert:
        d.ellipse([2, 2, 22, 22], fill=(230, 40, 40, 255),
                  outline=(255, 255, 255, 255), width=2)
        try:
            font = ImageFont.load_default(size=15)
        except Exception:
            font = ImageFont.load_default()
        d.text((12, 12), "!", fill=(255, 255, 255, 255),
               font=font, anchor="mm")
    return img


def _chk(value):
    """pystray requires `checked` to be a callable(item) -> bool; the
    menu is rebuilt on every change, so a captured static bool is
    exactly right."""
    return lambda item: bool(value)


def _wrap(fn):
    """pystray actions receive (icon, item); our actions take nothing
    (or one pre-bound argument via closure)."""
    def _action(icon, item):
        try:
            fn()
        except Exception:
            pass
    return _action


def build_menu(actions, snap):
    """actions: dict of zero-arg callables with keys toggle_show,
    toggle_voice, toggle_sound, quit, plus mic_select(idx_or_None),
    set_size(px) (one-arg callables). snap: snapshot dict with keys
    hidden, voice, sound, mic_device, devices [(idx, name)],
    default_in, size, quiet_str.
    Returns a pystray.Menu (not yet attached to a running icon)."""
    import pystray
    mic_items = [pystray.MenuItem(
        "系统默认" + ("（当前 %d）" % snap["default_in"]
                      if snap.get("default_in") is not None else ""),
        _wrap(lambda: actions["mic_select"](None)),
        checked=_chk(snap.get("mic_device") is None), radio=True)]
    for idx, name in snap.get("devices", []):
        label = name if len(name) <= 38 else name[:37] + "…"
        mic_items.append(pystray.MenuItem(
            "%d · %s" % (idx, label),
            _wrap(lambda i=idx: actions["mic_select"](i)),
            checked=_chk(snap.get("mic_device") == idx), radio=True))
    size_items = [pystray.MenuItem(
        "%d px" % v, _wrap(lambda v=v: actions["set_size"](v)),
        checked=_chk(snap.get("size") == v), radio=True) for v in (240, 320, 420)]
    return pystray.Menu(
        pystray.MenuItem("显示桌宠" if snap.get("hidden") else "隐藏桌宠",
                         _wrap(actions["toggle_show"])),
        pystray.MenuItem("语音唤醒", _wrap(actions["toggle_voice"]),
                         checked=_chk(snap.get("voice"))),
        pystray.MenuItem("声音", _wrap(actions["toggle_sound"]),
                         checked=_chk(snap.get("sound"))),
        pystray.MenuItem("麦克风", pystray.Menu(*mic_items)),
        pystray.MenuItem("大小", pystray.Menu(*size_items)),
        pystray.MenuItem("免打扰时段 %s" % snap.get("quiet_str", ""),
                         _wrap(lambda: None), enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出桌宠", _wrap(actions["quit"])),
    )


class PetTray:
    """Owns the pystray Icon. All public methods are exception-safe:
    if the tray cannot run (e.g. non-interactive session), the pet
    keeps working without it."""

    def __init__(self, base_img, actions):
        import pystray
        self.base_img = base_img
        self.actions = actions
        self.state = "off"
        self.alert = False
        self.flash = False
        self.icon = pystray.Icon(
            "sunny-pet", make_icon_image(base_img, "off"),
            "Sunny桌宠", menu=build_menu(actions, {
                "hidden": False, "voice": True, "sound": False,
                "mic_device": None,
                "devices": [], "default_in": None, "size": 320,
                "quiet_str": ""}))

    def start(self):
        def _run():
            try:
                self.icon.run()
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True, name="pet-tray").start()

    def set_state(self, state, alert=False, flash=False, tooltip=None):
        self.state, self.alert, self.flash = state, alert, flash
        try:
            self.icon.icon = make_icon_image(self.base_img, state,
                                             alert=alert, flash=flash)
        except Exception:
            pass
        if tooltip:
            try:
                self.icon.title = tooltip[:127]
            except Exception:
                pass

    def rebuild(self, snap):
        try:
            self.icon.menu = build_menu(self.actions, snap)
            self.icon.update_menu()
        except Exception:
            pass

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass
