import os, sys, json, time, math, random, queue, tkinter as tk
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "libs"))
from PIL import Image, ImageTk, ImageSequence

VERSION = "3.1-voice+layers"
FLAG = os.path.join(BASE, "active.flag")
FLAG_TTL = 60          # seconds; ssh helper refreshes every 30s while connected
POLL_MS = 2000         # state poll interval (cheap file stat only)
CFG = os.path.join(BASE, "pet-config.json")
LAYERS = os.path.join(BASE, "layers")
BENCH = os.environ.get("PET_BENCH") == "1"

cfg = {"x": None, "y": None, "size": 320, "version": VERSION, "voice": True}
try:
    cfg.update(json.load(open(CFG, encoding="utf-8")))
except Exception:
    pass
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
        phases = [(1.0, 0.0), (1.004, 0.5), (1.008, 0.0), (1.004, -0.5)]
        self.base_phases = [ImageTk.PhotoImage(_breath(base, s, a)) for s, a in phases]
        self.blink_phases = [ImageTk.PhotoImage(_breath(blink, s, a)) for s, a in phases]
        w, h = base.size
        lean = base.resize((int(w * 1.03), int(h * 1.03)), Image.LANCZOS)
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.paste(lean, ((w - lean.width) // 2, h - lean.height), lean)
        self.lean = ImageTk.PhotoImage(canvas)
        self.tilt = ImageTk.PhotoImage(base.rotate(-2.5, resample=Image.BICUBIC, center=(w // 2, h)))
        sq = base.resize((int(w * 1.05), int(h * 0.94)), Image.LANCZOS)
        canvas2 = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas2.paste(sq, ((w - sq.width) // 2, h - sq.height), sq)
        self.squash = ImageTk.PhotoImage(canvas2)
        self.mouth = [ImageTk.PhotoImage(load("mouth%d" % i)) for i in (1, 2, 3)]
        self.smile = ImageTk.PhotoImage(load("smile"))
        self.surprise = ImageTk.PhotoImage(load("surprise"))
        self.size = (w, h)
        self.phase = 0
        self.blink_until = 0.0
        self.next_blink = time.time() + 2.5
        self.poke_until = 0.0
        self.poke_stage = 0

    def poke(self):
        self.poke_stage = 1
        self.poke_until = time.time() + 0.18

    def frame(self, mode):
        """mode: idle|working|listening|thinking|speaking|session"""
        now = time.time()
        if self.poke_stage == 1 and now >= self.poke_until:
            self.poke_stage = 2
            self.poke_until = now + 0.7
        elif self.poke_stage == 2 and now >= self.poke_until:
            self.poke_stage = 0
        if self.poke_stage == 1:
            return self.surprise, 30
        if self.poke_stage == 2:
            return self.smile, 60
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
                return self.base_phases[self.phase], 90
            return self.mouth[lvl], 90
        if mode in ("listening", "session"):
            return (self.blink_phases[self.phase] if blinking else self.lean), 120
        if mode == "thinking":
            return (self.blink_phases[self.phase] if blinking else self.tilt), 160
        # idle / working: breathing cycle
        self.phase = (self.phase + 1) % len(self.base_phases)
        if blinking:
            return self.blink_phases[self.phase], 110
        return self.base_phases[self.phase], 110

root = tk.Tk()
root.overrideredirect(True)
root.attributes("-topmost", True)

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
strip = tk.Frame(root, height=28)
strip.pack(fill="x")
strip.pack_propagate(False)
bubble = tk.Label(strip, text="", bg="#fff7d6", fg="#333333",
                  font=("Microsoft YaHei", 11), padx=10, pady=4)
bubble.pack(fill="x")
first_img = layered.base_phases[0] if layered else idle_frames[0][0]
label = tk.Label(root, image=first_img, borderwidth=0)
label.pack()

sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
sprite_h = layered.size[1] if layered else cfg["size"] * 2
x = cfg["x"] if cfg["x"] is not None else sw - cfg["size"] - 20
y = cfg["y"] if cfg["y"] is not None else sh - sprite_h - 120
root.geometry("+%d+%d" % (x, y))
state = {"active": False, "idx": 0, "drag": None, "moved": False,
         "dragging": False, "voice": "off", "bubble_hold": False,
         "frames": 0, "bench_t": time.time()}

def save():
    cfg["x"], cfg["y"] = root.winfo_x(), root.winfo_y()
    try:
        json.dump(cfg, open(CFG, "w", encoding="utf-8"))
    except Exception:
        pass

def play(name):
    try:
        import ctypes
        path = os.path.join(BASE, "voice", name)
        ctypes.windll.winmm.mciSendStringW('close petvoice', None, 0, None)
        ctypes.windll.winmm.mciSendStringW('open "%s" alias petvoice' % path, None, 0, None)
        ctypes.windll.winmm.mciSendStringW('play petvoice', None, 0, None)
    except Exception:
        pass

def say(text, voice=None):
    if voice:
        play(voice)
    state["bubble_hold"] = False
    bubble.config(text=text)
    root.after(3000, lambda: None if state["bubble_hold"] else bubble.config(text=""))

def say_hold(text):
    state["bubble_hold"] = True
    bubble.config(text=text)

def sunny_active():
    try:
        return time.time() - os.path.getmtime(FLAG) < FLAG_TTL
    except Exception:
        return False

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

# ---- voice engine events (posted from the engine thread) ----
voice_events = queue.Queue()

def on_voice_event(kind, value):
    voice_events.put((kind, value))

def drain_voice_events():
    try:
        while True:
            kind, value = voice_events.get_nowait()
            if kind == "state":
                state["voice"] = value
                if value == "idle":
                    state["bubble_hold"] = False
                    bubble.config(text="")
            elif kind == "say":
                say_hold(value)
    except queue.Empty:
        pass

def tick():
    drain_voice_events()
    active = sunny_active()
    if active and not state["active"]:
        say("我来了，正在干活", "come.mp3")
    elif not active and state["active"]:
        say("我走了，休息啦", "leave.mp3")
    state["active"] = active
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
    save()
    if not state["moved"]:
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

# ---- start the wake-word voice engine (v3.x) ----
if cfg.get("voice", True):
    try:
        import pet_voice_engine
        pet_voice_engine.start(on_voice_event)
    except Exception:
        pass

animate()
tick()
root.mainloop()
