import sys, io, json
sys.path.insert(0, r"D:\sunny\pet\libs")
out = io.open(r"D:\sunny\pet\voice-devices.txt", "w", encoding="utf-8")
try:
    import sounddevice as sd
    out.write("default in=%s out=%s\n" % (sd.default.device[0], sd.default.device[1]))
    for i, d in enumerate(sd.query_devices()):
        out.write("%d | in=%d out=%d | %s | hostapi=%d rate=%s\n" % (
            i, d["max_input_channels"], d["max_output_channels"], d["name"],
            d["hostapi"], d["default_samplerate"]))
except Exception as e:
    out.write("ERR %r\n" % (e,))
out.close()
print("PROBE_DONE")
