# Self-test for pet_voice_engine. Writes UTF-8 results to test-result.txt.
import os, sys, io, time, wave, threading, glob
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "libs"))
import numpy as np

OUT = io.open(os.path.join(BASE, "test-result.txt"), "w", encoding="utf-8")
def rep(s):
    OUT.write(s + "\n"); OUT.flush()

def read_wav(path):
    with wave.open(path, "rb") as wf:
        sr = wf.getframerate(); n = wf.getnframes()
        data = wf.readframes(n)
    a = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return sr, a

import pet_voice_engine as E

eng = E.VoiceEngine(lambda k, v: None)
t0 = time.time()
try:
    eng.load()
    rep("LOAD_OK mode=%s (%.1fs)" % ("kws" if eng.kws else "asr-fallback", time.time() - t0))
except Exception as e:
    rep("LOAD_FAIL %r" % (e,))
    OUT.close(); sys.exit(1)

TD = os.path.join(BASE, "test-audio")
sr, wake_audio = read_wav(os.path.join(TD, "test-wake.wav"))
sr2, ack_audio = read_wav(os.path.join(TD, "wake-ack.wav"))
sr3, utter_audio = read_wav(os.path.join(TD, "test-utter.wav"))
rep("audio sr=%d wake=%.2fs ack=%.2fs utter=%.2fs" % (sr, len(wake_audio)/sr, len(ack_audio)/sr, len(utter_audio)/sr))

# ---- Test A: KWS trigger on wake wav, no trigger on ack wav ----
def kws_feed(audio):
    stream = eng.kws.create_stream()
    hits = []
    step = 1600
    padded = np.concatenate([audio, np.zeros(16000, dtype=np.float32)])
    for i in range(0, len(padded), step):
        stream.accept_waveform(16000, padded[i:i+step])
        while eng.kws.is_ready(stream):
            eng.kws.decode_stream(stream)
            r = eng.kws.get_result(stream)
            if r:
                hits.append(r)
                eng.kws.reset_stream(stream)
    return hits

if eng.kws is not None:
    t0 = time.time()
    hits = kws_feed(wake_audio)
    dt = time.time() - t0
    rep("KWS_WAKE hits=%s process=%.2fs audio=%.2fs RTF=%.3f" % (hits, dt, len(wake_audio)/sr, dt/(len(wake_audio)/sr)))
    hits2 = kws_feed(ack_audio)
    rep("KWS_NEGATIVE hits=%s (expect empty)" % (hits2,))
else:
    rep("KWS_SKIPPED engine in asr-fallback mode")

# ---- Test B: ASR transcription of the utterance wav ----
try:
    txt = eng.transcribe(utter_audio)
    rep("ASR_UTTER text=%s" % txt)
    txtw = eng.transcribe(wake_audio)
    rep("ASR_WAKE text=%s" % txtw)
except Exception as e:
    rep("ASR_FAIL %r" % (e,))

# ---- Test C: record 3 s while playing the utterance through speakers ----
try:
    import sounddevice as sd
    rec_holder = {}
    def do_rec():
        rec = sd.rec(int(3 * 16000), samplerate=16000, channels=1, dtype="float32")
        sd.wait()
        rec_holder["data"] = rec[:, 0]
    th = threading.Thread(target=do_rec); th.start()
    time.sleep(0.3)
    sd.play(utter_audio, 16000)
    sd.wait()
    th.join(timeout=6)
    data = rec_holder.get("data")
    if data is not None:
        rep("REC_OK rms=%.4f peak=%.4f" % (float(np.sqrt(np.mean(data**2))), float(np.max(np.abs(data)))))
        try:
            rtxt = eng.transcribe(data)
            rep("REC_ASR text=%s" % rtxt)
        except Exception as e:
            rep("REC_ASR_FAIL %r" % (e,))
    else:
        rep("REC_NO_DATA")
except Exception as e:
    rep("REC_FAIL %r" % (e,))

# ---- Test D: deliver + answer polling end-to-end (simulated Sunny) ----
try:
    os.makedirs(E.INBOX, exist_ok=True)
    for old in glob.glob(os.path.join(E.INBOX, "*")):
        os.remove(old)
    result = {}
    def run_round():
        result["ok"] = eng._round_with_samples(utter_audio)
    th = threading.Thread(target=run_round); th.start()
    ts_found = None
    t0 = time.time()
    while time.time() - t0 < 30:
        reqs = glob.glob(os.path.join(E.INBOX, "req-*.txt"))
        if reqs:
            name = os.path.basename(reqs[0])
            ts_found = name[4:-4]
            rep("DELIVER req=%s" % name)
            with io.open(reqs[0], encoding="utf-8") as f:
                rep("DELIVER content: " + " | ".join(f.read().splitlines()))
            break
        time.sleep(0.5)
    if ts_found:
        # simulate Sunny answering
        import shutil
        shutil.copy(os.path.join(TD, "wake-ack.mp3"), os.path.join(E.INBOX, "ans-%s.mp3" % ts_found))
        with io.open(os.path.join(E.INBOX, "ans-%s.txt" % ts_found), "w", encoding="utf-8") as f:
            f.write("simulated answer\n")
        th.join(timeout=30)
        rep("ROUND ok=%s" % (result.get("ok"),))
        left = sorted(os.path.basename(p) for p in glob.glob(os.path.join(E.INBOX, "*")))
        rep("INBOX_AFTER (expect empty): %s" % (left,))
    else:
        rep("DELIVER_FAIL no req file appeared")
except Exception as e:
    rep("ROUND_FAIL %r" % (e,))

# ---- Test E: presence check both ways ----
try:
    rep("PRESENT_NOW (flag fresh, ssh helper active): %s" % (E.sunny_present(),))
    import os as _os
    bak = E.FLAG + ".bak"
    _os.rename(E.FLAG, bak)
    try:
        rep("PRESENT_MISSING_FLAG: %s (expect False)" % (E.sunny_present(),))
    finally:
        _os.rename(bak, E.FLAG)
    old = time.time() - 3600
    _os.utime(E.FLAG, (old, old))
    rep("PRESENT_STALE_FLAG: %s (expect False)" % (E.sunny_present(),))
except Exception as e:
    rep("PRESENT_FAIL %r" % (e,))

rep("ALL_TESTS_DONE")
OUT.close()
print("TESTS_DONE")
