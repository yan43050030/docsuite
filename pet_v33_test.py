# v3.3 offscreen render test: builds one present frame and one away
# frame with the exact helper functions from sunny-pet.py (extracted
# via ast, so no Tk window is needed) and asserts the visual markers.
import ast, json, os, sys

BASE = r"D:\sunny\pet"
sys.path.insert(0, os.path.join(BASE, "libs"))
from PIL import Image

SRC = os.path.join(BASE, "sunny-pet.py")
tree = ast.parse(open(SRC, encoding="utf-8").read())
wanted = {"_breath", "to_gray", "make_moon", "draw_marker", "_keyed"}
ns = {"Image": Image, "ImageDraw": __import__("PIL.ImageDraw", fromlist=["ImageDraw"]),
      "ImageEnhance": __import__("PIL.ImageEnhance", fromlist=["ImageEnhance"]),
      "ImageChops": __import__("PIL.ImageChops", fromlist=["ImageChops"]),
      "KEY_RGB": (255, 0, 255)}
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in wanted:
        exec(compile(ast.Module(body=[node], type_ignores=[]), SRC, "exec"), ns)
missing = wanted - {k for k in ns if callable(ns.get(k))}
print("HELPERS", "OK" if not missing else "MISSING %s" % missing)

try:
    width = json.load(open(os.path.join(BASE, "pet-config.json"),
                           encoding="utf-8")).get("size", 240)
except Exception:
    width = 240

def load(name):
    im = Image.open(os.path.join(BASE, "layers", name + ".webp")).convert("RGBA")
    if im.width != width:
        im = im.resize((width, int(im.height * width / im.width)),
                       Image.LANCZOS)
    return im

base = load("base")
blink = load("blink")
w, h = base.size
sleep_src = blink.rotate(-2.0, resample=Image.BICUBIC, center=(w // 2, h))

present = ns["draw_marker"](ns["_breath"](base, 1.0, 0.0), True)
away = ns["draw_marker"](ns["to_gray"](ns["_breath"](sleep_src, 1.0, 0.0)),
                          False)
mid = ns["draw_marker"](Image.blend(ns["to_gray"](base), base, 0.5), True)

p_path = os.path.join(BASE, "v33-frame-present.png")
a_path = os.path.join(BASE, "v33-frame-away.png")
m_path = os.path.join(BASE, "v33-frame-fade.png")
present.save(p_path)
away.save(a_path)
mid.save(m_path)

def mean_sat(img):
    hsv = img.convert("RGB").convert("HSV")
    alpha = img.getchannel("A")
    spx = list(hsv.getchannel("S").getdata())
    apx = list(alpha.getdata())
    vals = [s for s, a in zip(spx, apx) if a > 200]
    return sum(vals) / max(1, len(vals))

def has_color(img, pred):
    px = img.convert("RGBA").load()
    for yy in range(img.height):
        for xx in range(img.width):
            if pred(px[xx, yy]):
                return True
    return False

ps, asat = mean_sat(present), mean_sat(away)
print("SAT present=%.1f away=%.1f" % (ps, asat))
print("GRAY_OK", asat < ps * 0.25)
print("DOT_OK", has_color(present, lambda p: p[1] > 150 and p[0] < 110
                          and p[2] < 130 and p[3] > 200))
print("MOON_OK", has_color(away, lambda p: p[0] > 220 and 160 < p[1] < 235
                           and p[2] < 140 and p[3] > 200))
print("SAVED", p_path, os.path.getsize(p_path))
print("SAVED", a_path, os.path.getsize(a_path))
print("SAVED", m_path, os.path.getsize(m_path))

# --- transparency: key the present frame and lay it over a fake
# desktop colour; corners must come out as desktop (no rectangle),
# the sprite body must survive.
ImageChops = ns["ImageChops"]
keyed = ns["_keyed"](present)
desk_color = (58, 68, 92)
diff = ImageChops.difference(
    keyed, Image.new("RGB", keyed.size, (255, 0, 255))).convert("L")
alpha = diff.point(lambda v: 255 if v else 0)
fr = keyed.convert("RGBA")
fr.putalpha(alpha)
comp = Image.alpha_composite(
    Image.new("RGBA", keyed.size, desk_color + (255,)), fr).convert("RGB")
d_path = os.path.join(BASE, "v33-frame-desktop.png")
comp.save(d_path)
print("DESK_CORNER_OK", comp.getpixel((2, 2)) == desk_color
      and comp.getpixel((keyed.width - 3, keyed.height - 3)) == desk_color)
print("DESK_BODY_OK", comp.getpixel((keyed.width // 2,
                                     keyed.height // 2)) != desk_color)
print("SAVED", d_path, os.path.getsize(d_path))
