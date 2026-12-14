import os, sys, json, time, math, random, queue, threading, ctypes, subprocess
import tkinter as tk
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "libs"))
from PIL import Image, ImageTk, ImageSequence, ImageDraw, ImageEnhance, \
    ImageChops

VERSION = "3.3"
FLAG = os.path.join(BASE, "active.flag")
FLAG_TTL = 60          # seconds; ssh helper refreshes every 30s while connected
POLL_MS = 1000         # presence poll (cheap file stat); v3.3: 2 s -> 1 s
CFG = os.path.join(BASE, "pet-config.json")
LAYERS = os.path.join(BASE, "layers")
INBOX = r"D:\sunny\voice-inbox"
BENCH = os.environ.get("PET_BENCH") == "1"
SELFTEST = os.environ.get("PET_SELFTEST") == "1"
KEY = "#ff00ff"        # chroma key for window transparency (v3.3 fix)
KEY_RGB = (255, 0, 255)

cfg = {"x": None, "y": None, "size": 320, "version": VERSION, "voice": True,
       "quiet_hours": ["23:00", "07:00"], "mic_device": None}
try:
    cfg.update(json.load(open(CFG, encoding="utf-8")))
except Exception:
    pass
cfg.setdefault("quiet_hours", ["23:00", "07:00"])
cfg.setdefault("mic_device", None)
cfg["version"] = VERSION

# ---------------------------------------------------------------- GIF mode
def load_gif(path, width):
    """Pre-decode every frame once at startup; animation never decodes."""
    frames = []
    im = Image.open(path)
    for fr in ImageSequence.Iterator(im):
        f = fr.convert("RGBA")
        if f.width != width:
            f = f.resize((width, int(f.height * width / f.width)), Image.LANCZOS)
        dur = fr.info.get("duration", 100) or 100
        frames.append((ImageTk.PhotoImage(f), max(30, int(dur))))
    return frames

def load_jpgs(pat, width):
    import glob
    frames = []
    for p in sorted(glob.glob(os.path.join(BASE, "frames", pat))):
        f = Image.open(p).convert("RGBA")
        if f.width != width:
            f = f.resize((width, int(f.height * width / f.width)), Image.LANCZOS)
        frames.append((ImageTk.PhotoImage(f), 100))
    return frames

def load_anim(gif_name, jpg_pat):
    g = os.path.join(BASE, gif_name)
    if os.path.exists(g):
        return load_gif(g, cfg["size"])
    return load_jpgs(jpg_pat, cfg["size"])

# ------------------------------------------------------- layered mode (v3.1)
def _scaled(img, width):
    if img.width != width:
        img = img.resize((width, int(img.height * width / img.width)), Image.LANCZOS)
    return img

def _breath(img, scale, angle):
    """One breathing/sway phase: vertical scale anchored at the bottom
    plus a micro rotation (whole-sprite sway; the source art is a single
    flat illustration, so hair sway is approximated this way)."""
    w, h = img.size
    nh = max(1, int(h * scale))
    im = img.resize((w, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    canvas.paste(im, (0, h - nh), im)
    if angle:
        canvas = canvas.rotate(angle, resample=Image.BICUBIC, center=(w // 2, h))
    return canvas

# ------------------------------------------- presence visuals (v3.3)
def _flag_fresh():
    try:
        return time.time() - os.path.getmtime(FLAG) < FLAG_TTL
    except Exception:
        return False

# --------------------------------- real reachability probe (2026-12-13)
# Display presence used to be active.flag alone. That flag is refreshed
# as a side effect of ANY ssh/scp connection from Sunny's side (the
# voice-inbox hook polls every 20 s), so the pet showed Sunny "present"
# through the whole 2026-12-13 main-chat outage: the flag proves a
# connection happened, not that Sunny is reachable from this machine.
# The pet now ALSO probes Sunny's VM itself over the tailnet; the
# DISPLAYED presence requires flag-fresh AND probe-alive. Thresholds are
# constants: probe every PROBE_INTERVAL_SEC, declare the VM unreachable
# after PROBE_FAIL_THRESHOLD_SEC without a success, recover at once on
# the first success. Display only: pet_voice_engine keeps its own
# flag-only check for wake/queue decisions, unchanged.
VM_HOST = "100.95.38.127"        # Sunny's VM (tailnet device "muse")
PROBE_INTERVAL_SEC = 30
PROBE_FAIL_THRESHOLD_SEC = 150   # ~2.5 min of failed probes -> away
PROBE_PING_TIMEOUT_MS = 2000
_probe_state = {"last_ok": time.time(), "started": False}


def _probe_once():
    try:
        r = subprocess.run(
            ["ping", "-n", "2", "-w", str(PROBE_PING_TIMEOUT_MS), VM_HOST],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=PROBE_PING_TIMEOUT_MS / 1000.0 * 2 + 3,
            creationflags=0x08000000)  # CREATE_NO_WINDOW: no console flash
        return r.returncode == 0 and b"TTL=" in (r.stdout or b"")
    except Exception:
        return False


def _probe_loop():
    while True:
        if _probe_once():
            _probe_state["last_ok"] = time.time()
        time.sleep(PROBE_INTERVAL_SEC)


def _vm_reachable():
    if not _probe_state["started"]:
        _probe_state["started"] = True
        threading.Thread(target=_probe_loop, daemon=True).start()
    return time.time() - _probe_state["last_ok"] <= PROBE_FAIL_THRESHOLD_SEC


def _display_present():
    """What the pet SHOWS as Sunny being here: flag fresh AND VM probed
    reachable from this machine. (The voice engine's own presence check
    for wake/queue behaviour is separate and stays flag-only.)"""
    return _flag_fresh() and _vm_reachable()

def to_gray(img):
    """Desaturated, slightly dimmed copy of a sprite (alpha preserved).
    Used for the 'Sunny is away' look."""
    g = img.convert("RGB").convert("L").convert("RGB")
    g = ImageEnhance.Brightness(g).enhance(0.88)
    out = g.convert("RGBA")
    out.putalpha(img.getchannel("A"))
    return out

def make_moon(d):
    """Pale-gold crescent moon as an RGBA tile, d x d px."""
    full = Image.new("L", (d, d), 0)
    ImageDraw.Draw(full).ellipse([1, 1, d - 2, d - 2], fill=255)
    cut = Image.new("L", (d, d), 0)
    off = max(2, int(d * 0.38))
    up = int(d * 0.18)
    ImageDraw.Draw(cut).ellipse([off, -up, off + d - 3, d - 2 - up],
                                fill=255)
    moon = Image.new("RGBA", (d, d), (255, 207, 92, 255))
    moon.putalpha(ImageChops.subtract(full, cut))
    return moon

def draw_marker(img, present):
    """Bake the presence badge into a frame: green dot (white ring) at
    the top-right when Sunny is here, crescent moon when she is away.
    Returns a new image; the source is left untouched."""
    out = img.copy()
    w, _h = out.size
    if present:
        r = max(6, w // 24)
        cx, cy = w - r - 8, r + 8
        d = ImageDraw.Draw(out)
        d.ellipse([cx - r - 2, cy - r - 2, cx + r + 2, cy + r + 2],
                  fill=(255, 255, 255, 255))
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=(46, 204, 92, 255))
    else:
        md = max(18, w // 8)
        out.alpha_composite(make_moon(md), (w - md - 6, 6))
    return out

def _keyed(img):
    """Flatten an RGBA frame onto the chroma-key colour: pixels with
    alpha >= 128 keep their colour, all others become exactly KEY_RGB
    so the window's -transparentcolor attribute cuts them out.
    Tkinter on Windows has no per-pixel window alpha; without this
    the sprite's transparent surround renders as a solid
    window-coloured rectangle on the desktop (v3.3 fix)."""
    mask = img.getchannel("A").point(lambda a: 255 if a >= 128 else 0)
    out = Image.new("RGB", img.size, KEY_RGB)
    out.paste(img.convert("RGB"), (0, 0), mask)
    return out

class Layered:
    """Pre-rendered full-sprite variants + derived phases. Per-frame work
    is a single label image swap, so CPU stays negligible."""
    def __init__(self, width):
        def load(name):
            for ext in (".webp", ".png"):
                p = os.path.join(LAYERS, name + ext)
                if os.path.exists(p):
                    return _scaled(Image.open(p).convert("RGBA"), width)
            raise FileNotFoundError(name)
        base = load("base")
        blink = load("blink")
        # v3.3 fix: no whole-sprite rotation sway (on video it read as
        # the whole picture rocking). Breathing is scale-only, <= 0.3%,
        # and the phase advances every 4th idle frame (~2.6 s cycle).
        # The source art is one flat illustration - there is no
        # separate hair layer that could drift on its own.
        phases = [(1.0, 0.0), (1.001, 0.0), (1.002, 0.0),
                  (1.003, 0.0), (1.002, 0.0), (1.001, 0.0)]
        w, h = base.size
        lean = base.resize((int(w * 1.03), int(h * 1.03)), Image.LANCZOS)
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.paste(lean, ((w - lean.width) // 2, h - lean.height), lean)
        sq = base.resize((int(w * 1.05), int(h * 0.94)), Image.LANCZOS)
        canvas2 = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas2.paste(sq, ((w - sq.width) // 2, h - sq.height), sq)
        # v3.3: keep PIL sources in colour + grey and compose PhotoImages
        # on demand, so presence (Sunny here / away) can crossfade in
        # ~300 ms instead of hard-cutting. "sleep" = eyes closed + a
        # slight head bow, used for every away frame.
        sleep_src = blink.rotate(-2.0, resample=Image.BICUBIC,
                                 center=(w // 2, h))
        self.pil = {"lean": canvas,
                    "tilt": base.rotate(-2.5, resample=Image.BICUBIC,
                                        center=(w // 2, h)),
                    "squash": canvas2,
                    "smile": load("smile"),
                    "surprise": load("surprise")}
        for i, (s, a) in enumerate(phases):
            self.pil[("base", i)] = _breath(base, s, a)
            self.pil[("blink", i)] = _breath(blink, s, a)
            self.pil[("sleep", i)] = _breath(sleep_src, s, a)
        for i in (1, 2, 3):
            self.pil[("mouth", i - 1)] = load("mouth%d" % i)
        self.gray = {k: to_gray(v) for k, v in self.pil.items()}
        self._photos = {}
        self.n_phases = len(phases)
        self.present = _display_present()
        self.fade = 1.0 if self.present else 0.0
        self.size = (w, h)
        self.phase = 0
        self.blink_until = 0.0
        self.next_blink = time.time() + 2.5
        self.poke_until = 0.0
        self.poke_stage = 0

    def poke(self):
        self.poke_stage = 1
        self.poke_until = time.time() + 0.18

    def set_present(self, present):
        """Presence target, driven by the active.flag poll (tick)."""
        self.present = bool(present)

    def _advance_fade(self, dur_ms):
        target = 1.0 if self.present else 0.0
        if self.fade != target:
            step = max(0.05, dur_ms / 300.0)   # ~300 ms crossfade
            if self.fade < target:
                self.fade = min(target, self.fade + step)
            else:
                self.fade = max(target, self.fade - step)

    def _photo(self, key):
        a = round(self.fade * 4) / 4.0         # 5 fade buckets, cached
        ck = (key, a)
        ph = self._photos.get(ck)
        if ph is None:
            if a >= 1.0:
                img = self.pil[key]
            elif a <= 0.0:
                img = self.gray[key]
            else:
                img = Image.blend(self.gray[key], self.pil[key], a)
            ph = ImageTk.PhotoImage(_keyed(draw_marker(img, a >= 0.5)))
            self._photos[ck] = ph
        return ph

    def _frame_key(self, mode):
        """Pick the sprite key + frame duration for a mode (the v3.2
        selection logic, returning keys into self.pil/self.gray)."""
        now = time.time()
        if self.poke_stage == 1 and now >= self.poke_until:
            self.poke_stage = 2
            self.poke_until = now + 0.7
        elif self.poke_stage == 2 and now >= self.poke_until:
            self.poke_stage = 0
        if self.poke_stage == 1:
            return "surprise", 30
        if self.poke_stage == 2:
            return "smile", 60
        # blink scheduling (suppressed-ish while listening)
        blinking = now < self.blink_until
        if now >= self.next_blink:
            self.blink_until = now + 0.14
            gap = random.uniform(4.0, 6.0) if mode in ("listening", "session") \
                else random.uniform(2.4, 4.5)
            self.next_blink = now + gap
            blinking = True
        if mode == "speaking":
            lvl = int(abs(math.sin(now * 6.0)) * 2.4 + random.uniform(0, 0.7))
            lvl = max(0, min(2, lvl))
            if random.random() < 0.12:
                return ("base", self.phase), 90
            return ("mouth", lvl), 90
        if mode in ("listening", "session"):
            return (("blink", self.phase) if blinking else "lean"), 120
        if mode == "thinking":
            return (("blink", self.phase) if blinking else "tilt"), 160
        # idle / working: breathing cycle (slow: phase steps every
        # 4th call, full cycle ~2.6 s, amplitude <= 0.3% - v3.3 fix)
        self._breath_tick = getattr(self, "_breath_tick", 0) + 1
        if self._breath_tick % 4 == 0:
            self.phase = (self.phase + 1) % self.n_phases
        if blinking:
            return ("blink", self.phase), 110
        return ("base", self.phase), 110

    def frame(self, mode):
        """mode: idle|working|listening|thinking|speaking|session.
        While Sunny is away every frame collapses to the sleeping
        sprite (eyes closed, head bowed); colour crossfades via
        self.fade, and _photo bakes in the green dot / moon badge."""
        key, dur = self._frame_key(mode)
        if not self.present:
            key = ("sleep", self.phase)
        self._advance_fade(dur)
        return self._photo(key), dur

root = tk.Tk()
root.overrideredirect(True)
root.attributes("-topmost", True)
root.configure(bg=KEY)
try:
    root.attributes("-transparentcolor", KEY)
except Exception:
    pass

layered = None
idle_frames = work_frames = None
if os.path.exists(os.path.join(LAYERS, "manifest.json")):
    try:
        layered = Layered(cfg["size"])
    except Exception:
        layered = None
if layered is None:
    idle_frames = load_anim("pet-idle.gif", "idle-*.jpg")
    work_frames = load_anim("pet-work.gif", "work-*.jpg")

# Fixed-height bubble strip: showing/hiding text never resizes the window.
strip = tk.Frame(root, height=28, bg=KEY)
strip.pack(fill="x")
strip.pack_propagate(False)
bubble = tk.Label(strip, text="", bg=KEY, fg="#333333",
                  font=("Microsoft YaHei", 11), padx=10, pady=4)
bubble.pack(fill="x")
first_img = layered._photo(("base", 0)) if layered else idle_frames[0][0]
label = tk.Label(root, image=first_img, borderwidth=0, bg=KEY)
label.pack()

sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
sprite_h = layered.size[1] if layered else cfg["size"] * 2
x = cfg["x"] if cfg["x"] is not None else sw - cfg["size"] - 20
y = cfg["y"] if cfg["y"] is not None else sh - sprite_h - 120
root.geometry("+%d+%d" % (x, y))
state = {"active": False, "idx": 0, "drag": None, "moved": False,
         "dragging": False, "voice": "off", "bubble_hold": False,
         "frames": 0, "bench_t": time.time(),
         "hidden": False, "health_ok": None, "health_msg": "自检中…",
         "pending_ans": None, "pending_playing": None,
         "flash_left": 0, "flash_phase": False, "tray_last": None,
         "devices": [], "default_in": None}

def save():
    cfg["x"], cfg["y"] = root.winfo_x(), root.winfo_y()
    try:
        json.dump(cfg, open(CFG, "w", encoding="utf-8"))
    except Exception:
        pass

def play(name):
    try:
        path = os.path.join(BASE, "voice", name)
        ctypes.windll.winmm.mciSendStringW('close petvoice', None, 0, None)
        ctypes.windll.winmm.mciSendStringW('open "%s" alias petvoice' % path, None, 0, None)
        ctypes.windll.winmm.mciSendStringW('play petvoice', None, 0, None)
    except Exception:
        pass

def set_bubble(text):
    """Bubble text with a readable backing only while there is text;
    empty text keys the strip out, so no pale bar floats on the
    desktop when the pet is quiet (v3.3 transparency fix)."""
    bubble.config(text=text, bg=("#fff7d6" if text else KEY))

def say(text, voice=None):
    if voice:
        play(voice)
    state["bubble_hold"] = False
    set_bubble(text)
    root.after(3000, lambda: None if state["bubble_hold"] else set_bubble(""))

def say_hold(text):
    state["bubble_hold"] = True
    set_bubble(text)

def show_transcript(text):
    """Bubble shows what the recogniser heard, for ~4 s (v3.2)."""
    state["bubble_hold"] = False
    set_bubble(("你说：" + text) if text else "没听清，已把录音发给 Sunny 重听")
    root.after(4000, lambda: None if state["bubble_hold"] else set_bubble(""))

def sunny_active():
    return _display_present()

def busy():
    return state["active"] or state["voice"] in (
        "listening", "thinking", "speaking", "session")

def animate():
    if state["dragging"]:
        root.after(60, animate)
        return
    if layered is not None:
        v = state["voice"]
        if v in ("listening", "thinking", "speaking", "session"):
            mode = v
        elif state["active"]:
            mode = "working"
        else:
            mode = "idle"
        photo, dur = layered.frame(mode)
        label.config(image=photo)
        if BENCH:
            state["frames"] += 1
            now = time.time()
            if now - state["bench_t"] >= 5:
                fps = state["frames"] / (now - state["bench_t"])
                try:
                    with open(os.path.join(BASE, "bench.txt"), "a") as f:
                        f.write("fps=%.1f mode=%s\n" % (fps, mode))
                except Exception:
                    pass
                state["frames"] = 0
                state["bench_t"] = now
        root.after(dur, animate)
        return
    frames = work_frames if busy() else idle_frames
    state["idx"] = (state["idx"] + 1) % len(frames)
    photo, dur = frames[state["idx"]]
    label.config(image=photo)
    root.after(dur, animate)

# ------------------------------------------- recording privacy dot (v3.2)
dot = tk.Toplevel(root)
dot.overrideredirect(True)
dot.attributes("-topmost", True)
try:
    dot.attributes("-transparentcolor", "white")
except Exception:
    pass
_dot_cv = tk.Canvas(dot, width=18, height=18, bg="white", highlightthickness=0)
_dot_cv.create_oval(2, 2, 16, 16, fill="#e62e2e", outline="#8f1414")
_dot_cv.pack()
dot.withdraw()

def sync_dot():
    try:
        if state["voice"] == "listening" and not state["hidden"]:
            dot.geometry("+%d+%d" % (root.winfo_x() + root.winfo_width() - 24,
                                     root.winfo_y() + 32))
            dot.deiconify()
        else:
            dot.withdraw()
    except Exception:
        pass

# ------------------------------------------------------ edge snap (v3.2)
def _work_area(cx, cy):
    """Work area (left, top, right, bottom) of the monitor containing
    the point, via MonitorFromPoint/GetMonitorInfoW."""
    try:
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", RECT),
                        ("rcWork", RECT), ("dwFlags", ctypes.c_ulong)]
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        u = ctypes.windll.user32
        h = u.MonitorFromPoint(POINT(cx, cy), 2)   # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if u.GetMonitorInfoW(h, ctypes.byref(mi)):
            r = mi.rcWork
            return (r.left, r.top, r.right, r.bottom)
    except Exception:
        pass
    return None

def snap_and_clamp():
    """Snap to the nearest work-area edge within 28 px (8 px margin),
    then clamp fully inside that monitor's work area."""
    try:
        root.update_idletasks()
        px, py = root.winfo_x(), root.winfo_y()
        w, h = root.winfo_width(), root.winfo_height()
        if w <= 1 or h <= 1:
            return
        wa = _work_area(px + w // 2, py + h // 2)
        if not wa:
            return
        l, t, r, b = wa
        nx, ny = px, py
        TH, M = 28, 8
        if abs(px - l) <= TH:
            nx = l + M
        if abs(px + w - r) <= TH:
            nx = r - w - M
        if abs(py - t) <= TH:
            ny = t + M
        if abs(py + h - b) <= TH:
            ny = b - h - M
        nx = max(l, min(nx, max(l, r - w)))
        ny = max(t, min(ny, max(t, b - h)))
        if (nx, ny) != (px, py):
            root.geometry("+%d+%d" % (nx, ny))
    except Exception:
        pass

# ---- voice engine events (posted from the engine thread) ----
voice_events = queue.Queue()
voice_engine = None

def on_voice_event(kind, value):
    voice_events.put((kind, value))

def start_engine():
    global voice_engine
    if voice_engine is not None:
        return
    try:
        import pet_voice_engine
        voice_engine = pet_voice_engine.start(on_voice_event)
    except Exception:
        voice_engine = None

def stop_engine():
    global voice_engine
    if voice_engine is not None:
        try:
            voice_engine.stop()
        except Exception:
            pass
        voice_engine = None
    state["voice"] = "off"

def drain_voice_events():
    try:
        while True:
            kind, value = voice_events.get_nowait()
            if kind == "state":
                state["voice"] = value
                if value == "idle":
                    state["bubble_hold"] = False
                    set_bubble("")
            elif kind == "say":
                say_hold(value)
            elif kind == "transcript":
                show_transcript(value)
            elif kind == "quiet_wake":
                flash_tray(6)
            elif kind == "answer_ready":
                state["pending_ans"] = value
                flash_tray(4)
    except queue.Empty:
        pass

# ------------------------------------- quiet-hours pending answer (v3.2)
def _ans_files(ts):
    return [os.path.join(INBOX, "ans-%s.mp3" % ts),
            os.path.join(INBOX, "ans-%s.txt" % ts),
            os.path.join(INBOX, "req-%s.txt" % ts),
            os.path.join(INBOX, "req-%s.wav" % ts)]

def _finish_pending(ts):
    for p in _ans_files(ts):
        try:
            os.remove(p)
        except Exception:
            pass
    if voice_engine is not None:
        try:
            voice_engine.answer_played(ts)
        except Exception:
            pass

def stop_pending_playback():
    ts = state["pending_playing"]
    if not ts:
        return
    state["pending_playing"] = None
    try:
        ctypes.windll.winmm.mciSendStringW("close petans", None, 0, None)
    except Exception:
        pass
    _finish_pending(ts)
    state["voice"] = "session"

def play_pending_answer():
    ts = state["pending_ans"]
    if not ts:
        return
    state["pending_ans"] = None
    path = os.path.join(INBOX, "ans-%s.mp3" % ts)
    if not os.path.exists(path):
        _finish_pending(ts)
        return
    state["pending_playing"] = ts
    state["voice"] = "speaking"
    try:
        w = ctypes.windll.winmm
        w.mciSendStringW("close petans", None, 0, None)
        if w.mciSendStringW('open "%s" alias petans' % path, None, 0, None) != 0:
            raise RuntimeError("mci open failed")
        w.mciSendStringW("play petans", None, 0, None)
    except Exception:
        state["pending_playing"] = None
        state["voice"] = "session"
        _finish_pending(ts)
        return

    def _poll():
        if state["pending_playing"] != ts:
            return    # stopped/finished elsewhere
        try:
            buf = ctypes.create_unicode_buffer(32)
            ctypes.windll.winmm.mciSendStringW("status petans mode", buf, 32, None)
            if buf.value == "playing":
                root.after(300, _poll)
                return
            ctypes.windll.winmm.mciSendStringW("close petans", None, 0, None)
        except Exception:
            pass
        state["pending_playing"] = None
        state["voice"] = "session"
        _finish_pending(ts)
    root.after(300, _poll)

# ------------------------------------------------------------- tray (v3.2)
tray = None
ui_cmds = queue.Queue()

def tray_snapshot():
    try:
        import pet_voice_engine
        devs, din = pet_voice_engine.list_input_devices()
        state["devices"], state["default_in"] = devs, din
    except Exception:
        pass
    qh = cfg.get("quiet_hours") or ["23:00", "07:00"]
    return {"hidden": state["hidden"], "voice": bool(cfg.get("voice", True)),
            "mic_device": cfg.get("mic_device"),
            "devices": state["devices"], "default_in": state["default_in"],
            "size": cfg["size"], "quiet_str": "%s-%s" % (qh[0], qh[1])}

def rebuild_tray():
    if tray is not None:
        tray.rebuild(tray_snapshot())

def flash_tray(n=6):
    state["flash_left"] = n

def update_tray():
    if tray is None:
        return
    v = state["voice"]
    alert = state["health_ok"] is False
    flash = state["flash_left"] > 0 and state["flash_phase"]
    try:
        import pet_tray
        tip = "Sunny桌宠 · %s · %s" % (pet_tray.state_text(v),
                                       state["health_msg"])
    except Exception:
        tip = "Sunny桌宠"
    if state["pending_ans"]:
        tip += " · 有回复待播放"
    tip += " · Sunny在" if state["active"] else " · Sunny不在"
    key = (v, alert, flash, tip)
    if key != state["tray_last"]:
        state["tray_last"] = key
        tray.set_state(v, alert=alert, flash=flash, tooltip=tip)

def _tray_actions():
    return {
        "toggle_show": lambda: ui_cmds.put(("toggle_show", None)),
        "toggle_voice": lambda: ui_cmds.put(("toggle_voice", None)),
        "mic_select": lambda idx: ui_cmds.put(("mic", idx)),
        "set_size": lambda v: ui_cmds.put(("size", v)),
        "quit": lambda: ui_cmds.put(("quit", None)),
    }

def quit_pet():
    if tray is not None:
        tray.stop()
    stop_engine()
    root.destroy()

def drain_ui_cmds():
    try:
        while True:
            cmd, val = ui_cmds.get_nowait()
            if cmd == "toggle_show":
                state["hidden"] = not state["hidden"]
                if state["hidden"]:
                    root.withdraw()
                    dot.withdraw()
                else:
                    root.deiconify()
                rebuild_tray()
            elif cmd == "toggle_voice":
                cfg["voice"] = not cfg.get("voice", True)
                save()
                if cfg["voice"]:
                    start_engine()
                else:
                    stop_engine()
                rebuild_tray()
            elif cmd == "mic":
                cfg["mic_device"] = val
                save()
                if voice_engine is not None:
                    voice_engine.set_input_device(val)
                say("麦克风已切换" + ("（系统默认）" if val is None
                                      else "：设备 %d" % val))
                rebuild_tray()
            elif cmd == "size":
                set_size(val)
                rebuild_tray()
            elif cmd == "quit":
                quit_pet()
                return
    except queue.Empty:
        pass

def cmd_tick():
    """Fast loop (150 ms): engine/UI events, tray icon, red dot."""
    drain_voice_events()
    drain_ui_cmds()
    if state["flash_left"] > 0:
        state["flash_phase"] = not state["flash_phase"]
        if not state["flash_phase"]:
            state["flash_left"] -= 1
    update_tray()
    sync_dot()
    root.after(150, cmd_tick)

def tick():
    active = sunny_active()
    if active and not state["active"]:
        say("我来了，正在干活", "come.mp3")
    elif not active and state["active"]:
        say("我走了，休息啦", "leave.mp3")
    state["active"] = active
    if layered is not None:
        layered.set_present(active)
    root.after(POLL_MS, tick)

def drag_start(e):
    state["drag"] = (e.x_root - root.winfo_x(), e.y_root - root.winfo_y())
    state["moved"] = False
    state["dragging"] = True

def drag_move(e):
    if state["drag"]:
        state["moved"] = True
        root.geometry("+%d+%d" % (e.x_root - state["drag"][0], e.y_root - state["drag"][1]))

def drag_end(e):
    state["dragging"] = False
    if state["moved"]:
        snap_and_clamp()
        save()
        return
    # plain click:
    if state["pending_playing"]:
        stop_pending_playback()          # click stops the held answer
        return
    if state["voice"] == "speaking" and voice_engine is not None:
        voice_engine.interrupt_playback()   # v3.2: click = stop talking
        say("好，我停下，继续听你说")
        return
    if state["pending_ans"]:
        play_pending_answer()               # quiet hours: click to play
        return
    if layered is not None:
        layered.poke()
    say(random.choice(["戳我干嘛", "我在呢", "今天也要加油", "喝口水吧"]),
        random.choice(["poke1.mp3", "poke2.mp3"]))

def set_size(size):
    cfg["size"] = size
    save()
    say("大小已保存，重启桌宠生效")

menu = tk.Menu(root, tearoff=0)
menu.add_command(label="小一点(重启生效)", command=lambda: set_size(240))
menu.add_command(label="正常大小(重启生效)", command=lambda: set_size(320))
menu.add_command(label="大一点(重启生效)", command=lambda: set_size(420))
menu.add_separator()
menu.add_command(label="关闭桌宠", command=root.destroy)

label.bind("<ButtonPress-1>", drag_start)
label.bind("<B1-Motion>", drag_move)
label.bind("<ButtonRelease-1>", drag_end)
label.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

# ---- startup health check (v3.2): mic / models / inbox -> pet-health.log
def _health_thread():
    try:
        import pet_health
        res = pet_health.check_all()
        pet_health.write_log(res)
        state["health_ok"] = res["ok"]
        state["health_msg"] = res["summary"]
    except Exception:
        state["health_ok"] = False
        state["health_msg"] = "自检异常"
    rebuild_tray()

threading.Thread(target=_health_thread, daemon=True, name="pet-health").start()

# ---- system tray (v3.2) ----
try:
    import pet_tray
    _base_img = None
    for _ext in (".webp", ".png"):
        _p = os.path.join(LAYERS, "base" + _ext)
        if os.path.exists(_p):
            _base_img = Image.open(_p).convert("RGBA")
            break
    tray = pet_tray.PetTray(_base_img, _tray_actions())
    tray.start()
    rebuild_tray()
except Exception:
    tray = None

# ---- start the wake-word voice engine (v3.x) ----
if cfg.get("voice", True):
    start_engine()

root.after(700, snap_and_clamp)
root.after(900, save)   # persist version + new config keys

if SELFTEST:
    def _selftest():
        lines = ["tray=%s" % (tray is not None)]
        on_voice_event("state", "listening")
        on_voice_event("transcript", "自检测试句子")
        root.after(4500, lambda: on_voice_event("state", "idle"))

        def _finish():
            lines.append("health_ok=%s health=%s"
                         % (state["health_ok"], state["health_msg"]))
            lines.append("voice_state=%s" % state["voice"])
            try:
                with open(os.path.join(BASE, "pet-selftest.log"), "w",
                          encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
            except Exception:
                pass
            root.destroy()
        root.after(6500, _finish)
    root.after(1500, _selftest)

animate()
tick()
cmd_tick()
root.mainloop()
