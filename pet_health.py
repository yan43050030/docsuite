# Sunny pet startup health check (v3.2)
# Verifies the three things the voice chain needs before Jack relies
# on it: a usable microphone, the local models on disk, and a writable
# voice-inbox. Results are appended to pet-health.log; the pet shows
# the one-line summary in the tray tooltip and badges the tray icon
# with "!" when anything fails.

import os, sys, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "libs"))

INBOX = r"D:\sunny\voice-inbox"
LOG = os.path.join(BASE, "pet-health.log")


def check_mic():
    """(ok, detail): default input device exists and accepts the
    engine's settings (16 kHz mono)."""
    try:
        import sounddevice as sd
        dev = sd.default.device[0]
        if dev is None or dev < 0:
            return False, "no default input device"
        info = sd.query_devices(dev)
        sd.check_input_settings(device=dev, channels=1, samplerate=16000)
        return True, "input[%d] %s" % (dev, info["name"])
    except Exception as e:
        return False, "mic check failed: %r" % (e,)


def check_models():
    """(ok, detail): KWS + ASR model files and keywords are on disk
    (existence only; the engine still does the real load)."""
    try:
        import pet_voice_engine as eng
        missing = []
        for folder, pats in ((eng.KWS_DIR, ("encoder-*.onnx", "decoder-*.onnx",
                                            "joiner-*.onnx")),
                             (eng.ASR_DIR, ("encoder-*.onnx", "decoder-*.onnx",
                                            "joiner-*.onnx"))):
            for pat in pats:
                if not eng.find_file(folder, pat):
                    missing.append(os.path.basename(folder) + "/" + pat)
            if not os.path.exists(os.path.join(folder, "tokens.txt")):
                missing.append(os.path.basename(folder) + "/tokens.txt")
        if not os.path.exists(eng.KEYWORDS):
            missing.append("keywords.txt")
        if missing:
            return False, "missing: " + ", ".join(missing)
        return True, "kws+asr model files present"
    except Exception as e:
        return False, "model check failed: %r" % (e,)


def check_inbox():
    """(ok, detail): voice-inbox exists (or can be created) and a
    probe file can be written and removed."""
    probe = os.path.join(INBOX, ".health-probe")
    try:
        os.makedirs(INBOX, exist_ok=True)
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
        return True, INBOX + " writable"
    except Exception as e:
        return False, "inbox check failed: %r" % (e,)


def check_all():
    items = {}
    for name, fn in (("mic", check_mic), ("models", check_models),
                     ("inbox", check_inbox)):
        try:
            items[name] = fn()
        except Exception as e:
            items[name] = (False, "check crashed: %r" % (e,))
    bad = [n for n, (ok, _d) in items.items() if not ok]
    if bad:
        summary = "自检异常：" + "、".join(
            {"mic": "麦克风", "models": "模型", "inbox": "收件箱"}.get(n, n)
            for n in bad)
    else:
        summary = "自检正常"
    return {"ok": not bad, "items": items, "summary": summary}


def write_log(res):
    try:
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with open(LOG, "a", encoding="utf-8") as f:
            for name, (ok, detail) in res["items"].items():
                f.write("%s %s: %s (%s)\n" % (now, name,
                                              "OK" if ok else "FAIL", detail))
            f.write("%s summary: %s\n" % (now, res["summary"]))
    except Exception:
        pass
    return res
