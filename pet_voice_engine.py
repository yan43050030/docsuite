# Sunny pet voice engine (v3.0)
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
# UI: the engine never touches tkinter directly; it posts events through
# the callback given at start(): ("state", <name>) and ("say", <text>).

import os, sys, time, math, queue, threading, datetime, ctypes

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

MODELS = os.path.join(BASE, "models")
KWS_DIR = os.path.join(MODELS, "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01")
ASR_DIR = os.path.join(MODELS, "sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23")
KEYWORDS = os.path.join(BASE, "keywords.txt")
LOG = os.path.join(BASE, "voice-engine.log")

WAKE_WORDS = ("桑尼", "三尼", "桑泥", "sunny", "SUNNY", "Sunny")


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().isoformat(timespec="seconds"), msg))
    except Exception:
        pass


def sunny_present():
    try:
        return time.time() - os.path.getmtime(FLAG) < FLAG_TTL
    except Exception:
        return False


def play_blocking(path, alias):
    """Play an audio file with winmm MCI and wait until it finishes."""
    try:
        w = ctypes.windll.winmm
        w.mciSendStringW("close %s" % alias, None, 0, None)
        if w.mciSendStringW('open "%s" alias %s' % (path, alias), None, 0, None) != 0:
            return
        w.mciSendStringW("play %s wait" % alias, None, 0, None)
        w.mciSendStringW("close %s" % alias, None, 0, None)
    except Exception as e:
        log("play failed %s: %r" % (path, e))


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

    def __init__(self):
        import sounddevice as sd
        self.sd = sd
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
                                              callback=self._cb)
            self.stream.start()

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
        self.kws = None
        self.kws_stream = None
        self.asr = None
        self.mode = "kws"          # or "asr-fallback"
        self.mic = None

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
                    keywords_score=1.0, keywords_threshold=0.25,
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
            if e > max(0.02, floor * 3):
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
            if e > max(0.02, floor * 3):
                return pre
            floor = 0.95 * floor + 0.05 * e
        return None

    # ---------- wake listening ----------
    def listen_wake(self):
        """Returns True when the wake word is heard."""
        self.mic.drain()
        if self.kws is not None:
            stream = self.kws_stream
            # Energy gate: in a quiet room most chunks are silence; only
            # feed the spotter when there is plausible voice energy (plus
            # 0.5 s of pre-roll and 1 s of hangover). This keeps the KWS
            # CPU cost near zero when nobody is talking.
            pre = []
            hangover = 0.0
            fed = total = 0
            while not self.stop_flag.is_set():
                c = self.mic.read(timeout=0.3)
                if c is None:
                    continue
                total += 1
                e = rms(c)
                pre.append(c)
                if len(pre) > 5:
                    pre.pop(0)
                if e > 0.012:
                    hangover = 1.0
                if hangover > 0:
                    hangover -= len(c) / SR
                    for pc in pre:
                        stream.accept_waveform(SR, pc)
                        fed += 1
                    pre = []
                    while self.kws.is_ready(stream):
                        self.kws.decode_stream(stream)
                        r = self.kws.get_result(stream)
                        if r:
                            log("KWS hit: %s (gate fed %d/%d chunks)" % (r, fed, total))
                            self.kws.reset_stream(stream)
                            return True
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

    # ---------- one conversation round ----------
    def do_round(self, first):
        """Wake ack (only when first) + record + deliver + wait answer.
        Returns True if an answer was played."""
        present = sunny_present()
        if first:
            ack = os.path.join(BASE, "voice",
                               "wake-ack.mp3" if present else "wake-ack-away.mp3")
            self.emit("state", "speaking")
            self.emit("say", "我在呢，你说吧" if present else "Sunny还没来，我先记下来")
            play_blocking(ack, "ackvoice")
            time.sleep(0.15)
        self.emit("state", "listening")
        self.emit("say", "聆听中…你说吧")
        self.mic.drain()
        samples = self.record_utterance()
        if samples is None:
            self.emit("say", "没听清，再喊我一声")
            self.emit("state", "idle")
            return False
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
        if not present:
            lines.append("queued: yes")
        if failed:
            lines.append("local_asr_failed: yes")
        lines.append("text: %s" % text)
        lines.append("audio: req-%s.wav" % ts)
        with open(os.path.join(INBOX, "req-%s.txt" % ts), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        log("delivered req-%s present=%s failed=%s text=%s" % (ts, present, failed, text))
        # wait for the answer
        self.emit("state", "thinking")
        self.emit("say", "等 Sunny 回答…")
        ans_mp3 = os.path.join(INBOX, "ans-%s.mp3" % ts)
        ans_txt = os.path.join(INBOX, "ans-%s.txt" % ts)
        t0 = time.time()
        while time.time() - t0 < ANS_WAIT_CAP and not self.stop_flag.is_set():
            if os.path.exists(ans_mp3) and os.path.getsize(ans_mp3) > 0:
                time.sleep(0.3)   # let the writer finish
                self.emit("state", "speaking")
                play_blocking(ans_mp3, "ansvoice")
                for p in (ans_mp3, ans_txt,
                          os.path.join(INBOX, "req-%s.txt" % ts), wav_path):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
                log("answer played for req-%s" % ts)
                return True
            time.sleep(2)
        log("answer wait timed out for req-%s" % ts)
        return False

    # ---------- main loop ----------
    def run(self):
        try:
            self.load()
            self.mic = Mic()
            self.mic.start()
        except Exception as e:
            log("engine start failed: %r" % (e,))
            self.emit("say", "语音功能启动失败，看 voice-engine.log")
            return
        self.emit("state", "idle")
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
                    # reuse do_round machinery without the wake ack:
                    # stash samples by monkey-feeding record step
                    ok = self._round_with_samples(samples)
                    if ok:
                        deadline = time.time() + SESSION_WINDOW
                self.emit("state", "idle")
            else:
                self.emit("state", "idle")

    def _round_with_samples(self, samples):
        """Deliver already-recorded samples and play the answer."""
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
        os.makedirs(INBOX, exist_ok=True)
        wav_path = os.path.join(INBOX, "req-%s.wav" % ts)
        pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
        import wave
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
            wf.writeframes(pcm.tobytes())
        lines = ["time: %s" % datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                 "sunny_present: %s" % ("yes" if present else "no"),
                 "session: yes"]
        if not present:
            lines.append("queued: yes")
        if failed:
            lines.append("local_asr_failed: yes")
        lines.append("text: %s" % text)
        lines.append("audio: req-%s.wav" % ts)
        with open(os.path.join(INBOX, "req-%s.txt" % ts), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        log("delivered(session) req-%s text=%s" % (ts, text))
        ans_mp3 = os.path.join(INBOX, "ans-%s.mp3" % ts)
        ans_txt = os.path.join(INBOX, "ans-%s.txt" % ts)
        t0 = time.time()
        while time.time() - t0 < ANS_WAIT_CAP and not self.stop_flag.is_set():
            if os.path.exists(ans_mp3) and os.path.getsize(ans_mp3) > 0:
                time.sleep(0.3)
                self.emit("state", "speaking")
                play_blocking(ans_mp3, "ansvoice")
                for p in (ans_mp3, ans_txt,
                          os.path.join(INBOX, "req-%s.txt" % ts), wav_path):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
                return True
            time.sleep(2)
        return False


def start(on_event):
    eng = VoiceEngine(on_event)
    t = threading.Thread(target=eng.run, daemon=True, name="pet-voice")
    t.start()
    return eng
