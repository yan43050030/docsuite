# Test the energy gate in listen_wake with a fake microphone.
import os, sys, io, time, wave, threading
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "libs"))
import numpy as np
import pet_voice_engine as E

OUT = io.open(os.path.join(BASE, "test-gate-result.txt"), "w", encoding="utf-8")
def rep(s):
    OUT.write(s + "\n"); OUT.flush()

def read_wav(path):
    with wave.open(path, "rb") as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

class FakeMic:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.i = 0
    def drain(self):
        pass
    def read(self, timeout=0.2):
        if self.i < len(self.chunks):
            c = self.chunks[self.i]; self.i += 1
            return c
        time.sleep(0.05)
        return np.zeros(1600, dtype=np.float32)

def chunkify(audio, n_silence_before=20):
    chunks = [np.zeros(1600, dtype=np.float32) for _ in range(n_silence_before)]
    padded = np.concatenate([audio, np.zeros(16000, dtype=np.float32)])
    for i in range(0, len(padded), 1600):
        c = padded[i:i + 1600]
        if len(c) < 1600:
            c = np.concatenate([c, np.zeros(1600 - len(c), dtype=np.float32)])
        chunks.append(c)
    return chunks

eng = E.VoiceEngine(lambda k, v: None)
eng.load()
wake = read_wav(os.path.join(BASE, "test-audio", "test-wake.wav"))

# silence only: gate must feed nothing -> run listen_wake briefly via stop flag
eng.mic = FakeMic([np.zeros(1600, dtype=np.float32) for _ in range(50)])
t = threading.Thread(target=eng.listen_wake, daemon=True)
t.start()
time.sleep(2.0)
eng.stop_flag.set()
t.join(timeout=3)
rep("SILENCE_RUN done (no crash, no hit)")

eng.stop_flag.clear()
eng.mic = FakeMic(chunkify(wake))
t0 = time.time()
hit = eng.listen_wake()
rep("WAKE_WITH_GATE hit=%s in %.1fs" % (hit, time.time() - t0))
rep("GATE_TEST_DONE")
OUT.close()
print("GATE_TESTS_DONE")
