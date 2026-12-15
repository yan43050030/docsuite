# Sunny pet voice engine (v3.2.1)
# Wake-word ("Sunny / sang ni") voice call chain, fully local until a
# request is delivered to D:\sunny\voice-inbox for Sunny (cloud) to read.
#
# State machine (single worker thread):
#   IDLE      - KWS (sherpa-onnx keyword spotting) listens on the mic.
#               Audio is processed locally only; nothing is recorded to
#               disk and nothing leaves this machine in this state.
#               Fallback: if KWS fails to initialise, streaming ASR runs
#               instead and we string-match the transcript.
#   WAKE      - keyword heard. Check D:\sunny\pet\active.flag freshness:
#                 fresh  -> play voice\wake-ack.mp3       ("wo zai ne...")
#                 stale  -> play voice\wake-ack-away.mp3  (Sunny away,
#                          request will be marked queued)
#   RECORD    - record Jack's utterance; 1.5 s of silence ends it
#               (energy VAD, max 30 s).
#   DELIVER   - local streaming-ASR transcription + always save the raw
#               wav next to the request (Jack approved sending the
#               recording to Sunny; cloud transcription is authoritative
#               when the local one fails -> "local_asr_failed: yes").
#               Writes D:\sunny\voice-inbox\req-<ts>.txt (+ .wav).
#   WAIT_ANS  - poll every 2 s for ans-<ts>.mp3; play it, delete the
#               req/ans files, then enter SESSION.
#   SESSION   - 180 s continuous-conversation window: no wake word
#               needed; VAD voice onset starts a new RECORD round.
#               Every finished round refreshes the 180 s timer.
#               Timeout -> back to IDLE.
#
# v3.2 additions:
#   - Playback is interruptible: the UI calls interrupt_playback()
#     (single click on the pet) and _play() returns at once; the round
#     still counts as answered, so the pet falls back to the session
#     listening window.
#   - After transcription the engine emits ("transcript", text) and
#     pauses ~4 s so the UI bubble can show what was heard before the
#     "waiting for answer" bubble replaces it.
#   - Quiet hours (pet-config.json "quiet_hours", default 23:00-07:00):
#     wake ack is NOT played aloud; the engine emits ("quiet_wake", "")
#     so the UI flashes the tray icon and shows the bubble instead.
#     Recording/delivery are unchanged. When the answer arrives it is
#     NOT played either: the engine emits ("answer_ready", ts) and
#     waits for the UI to play it on click and call answer_played(ts).
#   - Microphone selection: pet-config.json "mic_device" (sounddevice
#     index or null = system default); set_input_device() switches the
#     live stream, falling back to the default device on failure.
#
# UI: the engine never touches tkinter directly; it posts events through
# the callback given at start(): ("state", <name>), ("say", <text>),
# ("transcript", <text>), ("quiet_wake", ""), ("answer_ready", <ts>).

import os, sys, time, math, json, queue, threading, datetime, ctypes

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "libs"))

import numpy as np

SR = 16000
CHUNK = 1600                      # 100 ms
INBOX = r"D:\sunny\voice-inbox"
FLAG = os.path.join(BASE, "active.flag")
FLAG_TTL = 60
SESSION_WINDOW = 180              # seconds of continuous-conversation mode
SILENCE_END = 1.5                 # seconds of silence that end an utterance
MAX_UTTER = 30                    # seconds, hard cap per utterance
ANS_WAIT_CAP = 600                # give up waiting for an answer after 10 min
QUIET_ANS_CAP = 1800              # quiet hours: wait up to 30 min for a click
CFG_PATH = os.path.join(BASE, "pet-config.json")
DEFAULT_QUIET = ["23:00", "07:00"]

MODELS = os.path.join(BASE, "models")
KWS_DIR = os.path.join(MODELS, "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01")
ASR_DIR = os.path.join(MODELS, "sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23")
KEYWORDS = os.path.join(BASE, "keywords.txt")
LOG = os.path.join(BASE, "voice-engine.log")
LEVEL_LOG = os.path.join(BASE, "mic-level.log")
# Wake-gate (v3.2.1): the fixed RMS > 0.012 gate starved the spotter on
# the Intel Smart Sound mic array (log showed only ~20% of chunks fed,
# speech shredded into loud fragments -> wake misses). The gate is now
# adaptive: threshold = clamp(noise_floor * 3, GATE_FLOOR, GATE_CEIL),
# the floor being an EMA of chunk RMS while the gate is closed.
GATE_FLOOR = 0.0035               # most sensitive the gate may get
GATE_CEIL = 0.012                 # never worse than the old fixed value
GATE_MULT = 3.0
HANGOVER_S = 1.5                  # keep feeding this long after onset

WAKE_WORDS = ("桑尼", "三尼", "桑泥", "sunny", "SUNNY", "Sunny")


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), msg))
    except Exception:
        pass


def load_pet_config():
    """Read pet-config.json fresh (cheap; called at most once a round)."""
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


_diag_cache = {"t": 0.0, "on": False}


def diag_on():
    """pet-config.json "diag": true enables the mic level probe.
    The config is re-read at most every 5 s so toggling the flag does
    not need an engine restart to take effect (it does need the new
    code, i.e. one pet restart after this build is deployed)."""
    now = time.time()
    if now - _diag_cache["t"] > 5.0:
        _diag_cache["t"] = now
        _diag_cache["on"] = bool(load_pet_config().get("diag"))
    return _diag_cache["on"]


def level_log(peak, last, gate_open, floor, thr, fed, total, device):
    """Append one per-second mic level line (diag probe)."""
    try:
        with open(LEVEL_LOG, "a", encoding="utf-8") as f:
            f.write("%s peak=%.4f last=%.4f gate=%s floor=%.4f thr=%.4f "
                    "fed=%d/%d dev=%s\n"
                    % (datetime.datetime.now().isoformat(timespec="seconds"),
                       peak, last, "open" if gate_open else "shut",
                       floor, thr, fed, total, device))
    except Exception:
        pass


def _parse_hm(s):
    try:
        h, m = str(s).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def in_quiet_hours(when=None, qh=None):
    """True if `when` (datetime, default now) falls inside the quiet
    window qh = ["23:00", "07:00"]. Cross-midnight windows work; a
    window whose start == end is treated as disabled."""
    if qh is None:
        qh = load_pet_config().get("quiet_hours") or DEFAULT_QUIET
    try:
        start, end = _parse_hm(qh[0]), _parse_hm(qh[1])
    except Exception:
        return False
    if start is None or end is None or start == end:
        return False
    if when is None:
        when = datetime.datetime.now()
    cur = when.hour * 60 + when.minute
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def sound_on():
    """Master sound-output switch (pet-config.json "sound").
    Default OFF (Jack, 2026-12-15): the pet plays nothing aloud
    unless he turns sound on in the tray menu. Read fresh from the
    config file on every call, so toggling takes effect at once."""
    return bool(load_pet_config().get("sound", False))


def silent_now():
    """True when nothing may be played aloud right now: the sound
    switch is off, or we are inside quiet hours. Silent mode reuses
    the quiet-hours flow: bubble + tray flash, no wake ack sound,
    answers held until Jack clicks the pet to play them."""
    return in_quiet_hours() or not sound_on()


def list_input_devices():
    """Returns ([(index, name), ...], default_input_index_or_None)."""
    import sounddevice as sd
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            out.append((i, d["name"]))
    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = None
    return out, default_in


def sunny_present():
    try:
        return time.time() - os.path.getmtime(FLAG) < FLAG_TTL
    except Exception:
        return False


def play_blocking(path, alias, stop_event=None):
    """Play an audio file with winmm MCI. Polls the MCI status so a
    stop_event can interrupt playback. Returns True if the clip played
    to the end, False if it was interrupted or failed to open."""
    try:
        w = ctypes.windll.winmm
        w.mciSendStringW("close %s" % alias, None, 0, None)
        if w.mciSendStringW('open "%s" alias %s' % (path, alias), None, 0, None) != 0:
            return False
        w.mciSendStringW("play %s" % alias, None, 0, None)
        buf = ctypes.create_unicode_buffer(32)
        done = False
        while True:
            if stop_event is not None and stop_event.is_set():
                w.mciSendStringW("stop %s" % alias, None, 0, None)
                break
            buf.value = ""
            w.mciSendStringW("status %s mode" % alias, buf, 32, None)
            if buf.value != "playing":
                done = True
                break
            time.sleep(0.1)
        w.mciSendStringW("close %s" % alias, None, 0, None)
        return done
    except Exception as e:
        log("play failed %s: %r" % (path, e))
        return False


def find_file(folder, *names):
    for n in names:
        p = os.path.join(folder, n)
        if os.path.exists(p):
            return p
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            for n in names:
                if f.startswith(n.split("*")[0]) and "*" in n:
                    return os.path.join(folder, f)
    return None


class Mic:
    """One shared microphone stream; consumers read 100 ms chunks."""

    def __init__(self, device=None):
        import sounddevice as sd
        self.sd = sd
        self.device = device        # sounddevice index or None (default)
        self.q = queue.Queue()
        self.stream = None

    def _cb(self, indata, frames, t, status):
        # Some sessions/devices deliver NaN samples; never let them
        # poison the VAD or the recogniser.
        self.q.put(np.nan_to_num(indata[:, 0].copy(), nan=0.0))

    def start(self):
        if self.stream is None:
            self.stream = self.sd.InputStream(samplerate=SR, channels=1,
                                              dtype="float32", blocksize=CHUNK,
                                              device=self.device,
                                              callback=self._cb)
            self.stream.start()

    def stop(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.drain()

    def set_device(self, device):
        """Switch the live input device. Raises if the new device
        cannot be opened (the old stream is already closed then)."""
        self.stop()
        self.device = device
        self.start()

    def device_label(self):
        """Human-readable label of the device this stream opened."""
        try:
            idx = self.device
            if idx is None:
                idx = self.sd.default.device[0]
            d = self.sd.query_devices(idx)
            return "input[%s] %s" % (idx, d["name"])
        except Exception as e:
            return "input[%r] (label failed: %r)" % (self.device, e)

    def read(self, timeout=0.2):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self):
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass


def rms(chunk):
    if chunk is None or len(chunk) == 0:
        return 0.0
    c = np.nan_to_num(chunk.astype(np.float64), nan=0.0)
    return float(np.sqrt(np.mean(c ** 2)))


class VoiceEngine:
    def __init__(self, on_event):
        self.on_event = on_event
        self.stop_flag = threading.Event()
        self.play_stop = threading.Event()
        self._ans_acks = {}         # ts -> Event, quiet-hours click flow
        self.kws = None
        self.kws_stream = None
        self.asr = None
        self.mode = "kws"          # or "asr-fallback"
        self.mic = None

    # ---------- external controls (called from the UI thread) ----------
    def stop(self):
        self.stop_flag.set()
        self.play_stop.set()
        for ev in list(self._ans_acks.values()):
            ev.set()

    def interrupt_playback(self):
        """Single click on the pet while it is speaking: stop the
        current clip at once (the round still counts as answered)."""
        self.play_stop.set()
        log("playback interrupted by user")

    def answer_played(self, ts):
        """Quiet hours: the UI played the pending answer on click."""
        self._ans_acks.setdefault(ts, threading.Event()).set()

    def set_input_device(self, device):
        """Switch microphone live. Returns True on success; on failure
        falls back to the system default device and returns False."""
        if self.mic is None:
            return True
        try:
            self.mic.set_device(device)
            log("mic device set to %r" % (device,))
            return True
        except Exception as e:
            log("mic device %r failed: %r; back to default" % (device, e))
            try:
                self.mic.set_device(None)
            except Exception:
                pass
            self.emit("say", "这个麦克风打不开，已切回系统默认")
            return False

    def _play(self, path, alias):
        self.play_stop.clear()
        return play_blocking(path, alias, self.play_stop)

    # ---------- model loading ----------
    def load(self):
        import sherpa_onnx
        enc = (find_file(KWS_DIR, "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
               or find_file(KWS_DIR, "encoder-*.int8.onnx", "encoder-*.onnx"))
        dec = (find_file(KWS_DIR, "decoder-epoch-12-avg-2-chunk-16-left-64.onnx")
               or find_file(KWS_DIR, "decoder-*.onnx"))
        joi = (find_file(KWS_DIR, "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
               or find_file(KWS_DIR, "joiner-*.int8.onnx", "joiner-*.onnx"))
        tok = os.path.join(KWS_DIR, "tokens.txt")
        if enc and dec and joi and os.path.exists(KEYWORDS):
            try:
                self.kws = sherpa_onnx.KeywordSpotter(
                    tokens=tok, encoder=enc, decoder=dec, joiner=joi,
                    keywords_file=KEYWORDS, num_threads=1,
                    keywords_score=1.0, keywords_threshold=0.20,
                    num_trailing_blanks=1, max_active_paths=4,
                    provider="cpu")
                self.kws_stream = self.kws.create_stream()
                log("KWS ready enc=%s" % os.path.basename(enc))
            except Exception as e:
                log("KWS init failed, fallback to ASR wake: %r" % (e,))
                self.kws = None
        # streaming ASR (utterance transcription + optional wake fallback)
        enc2 = find_file(ASR_DIR, "encoder-*.int8.onnx", "encoder-*.onnx")
        dec2 = find_file(ASR_DIR, "decoder-*.onnx")
        joi2 = find_file(ASR_DIR, "joiner-*.int8.onnx", "joiner-*.onnx")
        tok2 = os.path.join(ASR_DIR, "tokens.txt")
        self.asr = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=tok2, encoder=enc2, decoder=dec2, joiner=joi2,
            num_threads=1, sample_rate=SR, feature_dim=80,
            decoding_method="greedy_search", provider="cpu")
        log("ASR ready enc=%s mode=%s" % (os.path.basename(enc2),
              "kws" if self.kws else "asr-fallback"))

    # ---------- helpers ----------
    def emit(self, kind, value):
        try:
            self.on_event(kind, value)
        except Exception:
            pass

    def transcribe(self, samples):
        """samples: float32 numpy array at 16 kHz. Returns text."""
        s = self.asr.create_stream()
        s.accept_waveform(SR, np.nan_to_num(samples, nan=0.0))
        tail = np.zeros(int(0.3 * SR), dtype=np.float32)
        s.accept_waveform(SR, tail)
        s.input_finished()
        while self.asr.is_ready(s):
            self.asr.decode_stream(s)
        return self.asr.get_result(s).strip()

    def record_utterance(self, pre_roll=None):
        """Energy-VAD recording. Returns float32 samples or None."""
        chunks = list(pre_roll or [])
        voiced = bool(chunks)
        silence = 0.0
        total = 0.0
        floor = 0.008
        # calibrate noise floor briefly if nothing pre-rolled
        while total < MAX_UTTER:
            c = self.mic.read(timeout=0.3)
            if c is None:
                continue
            chunks.append(c)
            total += len(c) / SR
            e = rms(c)
            if e > max(0.012, floor * 2.5):
                voiced = True
                silence = 0.0
            elif voiced:
                silence += len(c) / SR
                if silence >= SILENCE_END:
                    break
            else:
                floor = 0.95 * floor + 0.05 * e
                if total > 6 and not voiced:   # nobody spoke
                    return None
        if not voiced:
            return None
        return np.concatenate(chunks) if chunks else None

    def wait_vad_trigger(self, deadline):
        """Session mode: wait for voice onset until deadline.
        Returns pre-roll chunks on trigger, else None."""
        pre = []
        floor = 0.008
        while time.time() < deadline and not self.stop_flag.is_set():
            c = self.mic.read(timeout=0.3)
            if c is None:
                continue
            pre.append(c)
            if len(pre) > 5:
                pre.pop(0)
            e = rms(c)
            if e > max(0.012, floor * 2.5):
                return pre
            floor = 0.95 * floor + 0.05 * e
        return None

    # ---------- wake listening ----------
    def listen_wake(self):
        """Returns True when the wake word is heard."""
        self.mic.drain()
        if self.kws is not None:
            stream = self.kws_stream
            # Energy gate (v3.2.1, adaptive): in a quiet room most chunks
            # are silence; only feed the spotter when there is plausible
            # voice energy (plus 0.5 s of pre-roll and 1.5 s of hangover).
            # The old fixed RMS > 0.012 threshold sat above most of this
            # mic array's speech, so the spotter received shredded audio
            # (~20% of chunks) and missed the wake word. The threshold now
            # tracks the measured noise floor: thr = clamp(floor * 3,
            # 0.0035, 0.012). CPU stays near zero in a silent room because
            # the floor (and therefore the threshold) stays low but the
            # gate still only opens on a real energy rise.
            pre = []
            hangover = 0.0
            fed = total = 0
            floor = 0.002
            sec_peak = 0.0
            sec_last = 0.0
            sec_open = False
            sec_n = 0
            dev_label = None
            while not self.stop_flag.is_set():
                c = self.mic.read(timeout=0.3)
                if c is None:
                    continue
                total += 1
                e = rms(c)
                thr = max(GATE_FLOOR, min(GATE_CEIL, floor * GATE_MULT))
                pre.append(c)
                if len(pre) > 5:
                    pre.pop(0)
                if e > thr:
                    hangover = HANGOVER_S
                else:
                    # gate (mostly) closed: track the room's noise floor
                    floor = 0.98 * floor + 0.02 * e
                if hangover > 0:
                    hangover -= len(c) / SR
                    sec_open = True
                    for pc in pre:
                        stream.accept_waveform(SR, pc)
                        fed += 1
                    pre = []
                    while self.kws.is_ready(stream):
                        self.kws.decode_stream(stream)
                        r = self.kws.get_result(stream)
                        if r:
                            log("KWS hit: %s (gate fed %d/%d chunks, "
                                "floor=%.4f thr=%.4f)"
                                % (r, fed, total, floor, thr))
                            self.kws.reset_stream(stream)
                            return True
                # diag probe: one line per second of audio
                if e > sec_peak:
                    sec_peak = e
                sec_last = e
                sec_n += 1
                if sec_n >= 10:
                    if diag_on():
                        if dev_label is None:
                            dev_label = self.mic.device_label()
                        level_log(sec_peak, sec_last, sec_open, floor, thr,
                                  fed, total, dev_label)
                    sec_peak = 0.0
                    sec_open = False
                    sec_n = 0
            return False
        # fallback: streaming ASR + keyword match on partial results
        s = self.asr.create_stream()
        last_reset = time.time()
        while not self.stop_flag.is_set():
            c = self.mic.read(timeout=0.3)
            if c is None:
                continue
            s.accept_waveform(SR, c)
            while self.asr.is_ready(s):
                self.asr.decode_stream(s)
            text = self.asr.get_result(s)
            low = text.lower()
            if any(w.lower() in low for w in WAKE_WORDS):
                log("ASR-wake hit: %s" % text)
                return True
            if self.asr.is_endpoint(s) or time.time() - last_reset > 8:
                self.asr.reset(s)
                last_reset = time.time()
        return False

    # ---------- delivery + answer ----------
    def _deliver(self, samples, session=False):
        """Transcribe, show the transcript in the UI bubble, write the
        req files. Returns (ts, wav_path)."""
        present = sunny_present()
        self.emit("state", "thinking")
        self.emit("say", "记下了，正在想…")
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        text, failed = "", False
        try:
            text = self.transcribe(samples)
        except Exception as e:
            log("ASR failed: %r" % (e,))
        if not text or len(text) < 2:
            failed = True
        # Let Jack confirm what was heard before the bubble moves on.
        self.emit("transcript", "" if failed else text)
        time.sleep(1.0 if failed else 4.0)
        os.makedirs(INBOX, exist_ok=True)
        wav_path = os.path.join(INBOX, "req-%s.wav" % ts)
        pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
        import wave
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())
        lines = ["time: %s" % datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                 "sunny_present: %s" % ("yes" if present else "no")]
        if session:
            lines.append("session: yes")
        if not present:
            lines.append("queued: yes")
        if failed:
            lines.append("local_asr_failed: yes")
        lines.append("text: %s" % text)
        lines.append("audio: req-%s.wav" % ts)
        with open(os.path.join(INBOX, "req-%s.txt" % ts), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        log("delivered%s req-%s present=%s failed=%s text=%s"
            % ("(session)" if session else "", ts, present, failed, text))
        return ts, wav_path

    def _cleanup(self, ts, wav_path):
        for p in (os.path.join(INBOX, "ans-%s.mp3" % ts),
                  os.path.join(INBOX, "ans-%s.txt" % ts),
                  os.path.join(INBOX, "req-%s.txt" % ts), wav_path):
            try:
                os.remove(p)
            except Exception:
                pass

    def _wait_answer(self, ts, wav_path):
        """Wait for ans-<ts>.mp3. Normal hours: play it here
        (interruptible by click). Quiet hours: emit answer_ready and
        wait until the UI reports the click-play via answer_played().
        Returns True if the round completed with an answer."""
        quiet = silent_now()
        ans_mp3 = os.path.join(INBOX, "ans-%s.mp3" % ts)
        self.emit("state", "thinking")
        self.emit("say", "等 Sunny 回答…")
        cap = QUIET_ANS_CAP if quiet else ANS_WAIT_CAP
        t0 = time.time()
        announced = False
        while time.time() - t0 < cap and not self.stop_flag.is_set():
            if os.path.exists(ans_mp3) and os.path.getsize(ans_mp3) > 0:
                if quiet:
                    if not announced:
                        announced = True
                        self.emit("answer_ready", ts)
                        self.emit("say", "有回复啦，点桌宠就能听")
                        log("silent mode: answer %s held for click" % ts)
                    ack = self._ans_acks.setdefault(ts, threading.Event())
                    if ack.wait(0.5):
                        log("silent mode: answer %s played by click" % ts)
                        return True
                    continue
                time.sleep(0.3)   # let the writer finish
                self.emit("state", "speaking")
                done = self._play(ans_mp3, "ansvoice")
                self._cleanup(ts, wav_path)
                log("answer played for req-%s (completed=%s)" % (ts, done))
                return True
            time.sleep(1 if quiet else 2)
        self._cleanup(ts, wav_path)
        log("answer wait timed out for req-%s" % ts)
        return False

    def _round_tail(self, samples, session=False):
        ts, wav_path = self._deliver(samples, session=session)
        return self._wait_answer(ts, wav_path)

    # ---------- one conversation round ----------
    def do_round(self, first):
        """Wake ack (only when first) + record + deliver + wait answer.
        Returns True if an answer was played."""
        present = sunny_present()
        if first:
            ack_text = "我在呢，你说吧" if present else "Sunny还没来，我先记下来"
            if silent_now():
                # No sound: bubble + tray flash only (UI handles both).
                self.emit("say", ack_text)
                self.emit("quiet_wake", "")
                log("silent mode: silent wake ack")
            else:
                ack = os.path.join(BASE, "voice",
                                   "wake-ack.mp3" if present else "wake-ack-away.mp3")
                self.emit("state", "speaking")
                self.emit("say", ack_text)
                self._play(ack, "ackvoice")
                time.sleep(0.15)
        self.emit("state", "listening")
        self.emit("say", "聆听中…你说吧")
        self.mic.drain()
        samples = self.record_utterance()
        if samples is None:
            self.emit("say", "没听清，再喊我一声")
            self.emit("state", "idle")
            return False
        return self._round_tail(samples, session=False)

    def _round_with_samples(self, samples):
        """Deliver already-recorded samples and play the answer."""
        return self._round_tail(samples, session=True)

    # ---------- main loop ----------
    def run(self):
        try:
            self.load()
            self.mic = Mic(device=load_pet_config().get("mic_device"))
            self.mic.start()
            log("mic open: %s (diag=%s)"
                % (self.mic.device_label(), diag_on()))
        except Exception as e:
            log("engine start failed: %r" % (e,))
            self.emit("say", "语音功能启动失败，看 voice-engine.log")
            return
        self.emit("state", "idle")
        try:
            while not self.stop_flag.is_set():
                if not self.listen_wake():
                    break
                answered = self.do_round(first=True)
                if answered:
                    # continuous conversation window
                    deadline = time.time() + SESSION_WINDOW
                    while not self.stop_flag.is_set():
                        self.emit("state", "session")
                        self.emit("say", "会话中…直接说就行")
                        pre = self.wait_vad_trigger(deadline)
                        if pre is None:
                            break
                        self.emit("state", "listening")
                        samples = self.record_utterance(pre_roll=pre)
                        if samples is None:
                            continue
                        ok = self._round_with_samples(samples)
                        if ok:
                            deadline = time.time() + SESSION_WINDOW
                    self.emit("state", "idle")
                else:
                    self.emit("state", "idle")
        finally:
            if self.mic is not None:
                self.mic.stop()


def start(on_event):
    eng = VoiceEngine(on_event)
    t = threading.Thread(target=eng.run, daemon=True, name="pet-voice")
    t.start()
    return eng
