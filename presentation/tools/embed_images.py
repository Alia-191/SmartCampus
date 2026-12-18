"""Make ONE self-contained file to send to teammates.

Run AFTER build_offline.py:
    python tools/build_offline.py
    python tools/embed_images.py

Reads  SmartCampus_Defense_offline.html
Writes SmartCampus_Defense_share.html  (images are inside it, no img/ folder needed)
"""
import base64, io, mimetypes, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "SmartCampus_Defense_offline.html"
DST = ROOT / "SmartCampus_Defense_share.html"
MAX_W = 1100          # shrink big photos so the file stays small; set to 0 to keep originals

try:
    from PIL import Image
except ImportError:
    Image = None

missing, done = [], set()

def encode(path: Path):
    data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    if Image and MAX_W and mime in ("image/jpeg", "image/png"):
        im = Image.open(io.BytesIO(data))
        if im.width > MAX_W:
            im = im.resize((MAX_W, round(im.height * MAX_W / im.width)))
            buf = io.BytesIO()
            if mime == "image/jpeg":
                im.convert("RGB").save(buf, "JPEG", quality=85)
            else:
                im.save(buf, "PNG", optimize=True)
            data = buf.getvalue()
    return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())

def sub(m):
    rel = m.group(1)
    p = ROOT / rel
    if not p.exists():
        missing.append(rel)
        return m.group(0)
    done.add(rel)
    return 'src="%s"' % encode(p)

html = SRC.read_text(encoding="utf-8")
html = re.sub(r'src="(img/[^"]+)"', sub, html)
DST.write_text(html, encoding="utf-8")
print("embedded %d images -> %s (%.1f MB)" % (len(done), DST.name, DST.stat().st_size / 1e6))
if missing:
    print("MISSING (not in img/ folder, still empty):", ", ".join(sorted(set(missing))))
