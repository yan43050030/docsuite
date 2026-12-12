import os, sys, glob
BASE = r"D:\sunny\pet"
sys.path.insert(0, os.path.join(BASE, "libs"))
from PIL import Image

for name, pat in [("pet-work.gif", "work-*.jpg"), ("pet-idle.gif", "idle-*.jpg")]:
    files = sorted(glob.glob(os.path.join(BASE, "frames", pat)))
    frames = []
    for p in files:
        f = Image.open(p).convert("RGB")
        frames.append(f.quantize(colors=128, method=Image.MEDIANCUT))
    out = os.path.join(BASE, name)
    frames[0].save(out, save_all=True, append_images=frames[1:],
                   duration=100, loop=0, optimize=True)
    print(name, len(frames), os.path.getsize(out))
