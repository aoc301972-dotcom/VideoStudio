# -*- coding: utf-8 -*-
"""
استوديو الفيديو — تحرير الفيديو وصناعة الشروحات.
قص ودمج، تسريع وإبطاء، فلاتر وتنقية، صوت إضافي، نصوص وأشكال ومؤشر ماوس متحرك،
تكبير منطقة، تمويه، ترجمة نصية، علامة مائية، مقدمة وخاتمة، وتسجيل الشاشة — والتصدير عبر FFmpeg المضمّن.
"""
import base64
import functools
import hashlib
import json
import math
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid

APP_NAME = "استوديو الفيديو"
APP_VERSION = "1.0.1"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".3gp", ".mpg", ".mpeg", ".ts", ".mts")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


# ================================================================ مساعدات
def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def data_dir():
    d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "VideoStudio")
    os.makedirs(d, exist_ok=True)
    return d


def videos_dir():
    d = os.path.join(os.path.expanduser("~"), "Videos", "استوديو الفيديو")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        d = data_dir()
    return d


def log(msg):
    try:
        with open(os.path.join(data_dir(), "debug.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def tool(name):
    exe = name + (".exe" if sys.platform == "win32" else "")
    p = resource_path("ffmpeg", exe)
    if os.path.isfile(p):
        return p
    return shutil.which(name)


def safe(fn):
    @functools.wraps(fn)
    def w(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            log(traceback.format_exc())
            return {"__error": str(e) or e.__class__.__name__}
    return w


def run(cmd, timeout=None, cwd=None):
    return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, cwd=cwd)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def unique_path(p):
    if not os.path.exists(p):
        return p
    b, e = os.path.splitext(p)
    i = 1
    while os.path.exists(f"{b} ({i}){e}"):
        i += 1
    return f"{b} ({i}){e}"


def fkey(path):
    return hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]


# ================================================================ فحص الوسائط
def probe(path):
    exe = tool("ffprobe")
    if not exe:
        raise RuntimeError("ffprobe غير موجود")
    r = run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], timeout=60)
    d = json.loads(r.stdout.decode("utf-8", "ignore") or "{}")
    st = d.get("streams", [])
    v = next((s for s in st if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in st if s.get("codec_type") == "audio"), None)
    try:
        dur = float(d.get("format", {}).get("duration") or 0)
    except Exception:
        dur = 0.0
    ext = os.path.splitext(path)[1].lower()
    kind = "image" if ext in IMAGE_EXT else ("video" if v is not None and ext not in AUDIO_EXT else "audio")
    w = h = 0
    fps = 30.0
    rot = 0
    if v is not None:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        try:
            n, dd = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "30/1").split("/")
            fps = float(n) / float(dd) if float(dd) else 30.0
        except Exception:
            fps = 30.0
        for sd in v.get("side_data_list") or []:
            if "rotation" in sd:
                rot = int(sd["rotation"])
        rot = int((v.get("tags") or {}).get("rotate", rot) or 0)
        if abs(rot) in (90, 270):
            w, h = h, w
    if kind == "image":
        dur = 5.0
    return {"kind": kind, "dur": round(dur, 3), "w": w, "h": h, "fps": round(fps, 3), "hasAudio": a is not None,
            "vcodec": v.get("codec_name") if v else None, "acodec": a.get("codec_name") if a else None}


# ================================================================ خادم الوسائط المحلي (للمعاينة)
class MediaServer:
    def __init__(self):
        from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
        self.files = {}
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                key = self.path.split("/")[-1].split("?")[0]
                p = srv.files.get(key)
                if not p or not os.path.isfile(p):
                    self.send_response(404)
                    self.end_headers()
                    return
                size = os.path.getsize(p)
                ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
                rng = self.headers.get("Range")
                a, b = 0, size - 1
                if rng and rng.startswith("bytes="):
                    x, _, y = rng[6:].partition("-")
                    a = int(x) if x else 0
                    b = min(int(y) if y else size - 1, size - 1)
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    with open(p, "rb") as f:
                        f.seek(a)
                        left = b - a + 1
                        while left > 0:
                            ch = f.read(min(262144, left))
                            if not ch:
                                break
                            self.wfile.write(ch)
                            left -= len(ch)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        self.port = free_port()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path):
        k = fkey(path) + os.path.splitext(path)[1].lower()
        self.files[k] = path
        return f"http://127.0.0.1:{self.port}/m/{k}?v={int(os.path.getmtime(path))}"


# ================================================================ الصور المصغرة والموجة والنسخ الخفيفة
def cache_dir(sub):
    d = os.path.join(data_dir(), "cache", sub)
    os.makedirs(d, exist_ok=True)
    return d


def make_strip(path, dur):
    out = os.path.join(cache_dir("strips"), fkey(path) + ".jpg")
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    n = int(max(4, min(40, dur / 4 if dur else 8)))
    if dur and dur > 0:
        vf = f"fps={n / dur:.6f},scale=-2:60,tile={n}x1"
    else:
        vf = "scale=-2:60"
    r = run([tool("ffmpeg"), "-hide_banner", "-y", "-i", path, "-vf", vf, "-frames:v", "1", "-q:v", "5", out], timeout=600)
    return out if os.path.isfile(out) else None


def make_wave(path):
    out = os.path.join(cache_dir("waves"), fkey(path) + ".png")
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    run([tool("ffmpeg"), "-hide_banner", "-y", "-i", path, "-filter_complex", "aformat=channel_layouts=mono,showwavespic=s=1600x80:colors=#8a6417", "-frames:v", "1", out], timeout=600)
    return out if os.path.isfile(out) else None


def make_proxy(path, progress=None):
    """نسخة MP4 خفيفة للمعاينة عندما لا يستطيع المتصفح تشغيل الملف الأصلي (مثل MKV أو AVI أو WMV)."""
    out = os.path.join(cache_dir("proxy"), fkey(path) + ".mp4")
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(path):
        return out
    info = probe(path)
    tmp = out + ".part.mp4"
    cmd = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?", "-vf", "scale=-2:min(720\\,ih)",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "15", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
           "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", tmp]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    for raw in p.stdout:
        line = raw.decode("utf-8", "ignore").strip()
        if line.startswith("out_time_us=") and progress and info["dur"]:
            try:
                progress(min(99, int(line.split("=")[1]) / 1e6 / info["dur"] * 100))
            except ValueError:
                pass
    p.wait()
    if p.returncode != 0 or not os.path.isfile(tmp):
        raise RuntimeError("تعذر تجهيز نسخة المعاينة")
    os.replace(tmp, out)
    return out


# ================================================================ الترجمة النصية (ASS)
def ass_time(t):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_color(hexc, alpha=0):
    hexc = (hexc or "#ffffff").lstrip("#")
    if len(hexc) != 6:
        hexc = "ffffff"
    r, g, b = hexc[0:2], hexc[2:4], hexc[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def write_ass(path, cues, st, W, H):
    font = st.get("font") or "Noto Naskh Arabic"
    size = int(H * float(st.get("size", 0.055)))
    pos = st.get("pos", "bottom")
    align = 2 if pos == "bottom" else 8
    margin = int(H * 0.06)
    box = st.get("box", True)
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,{font},{size},{ass_color(st.get('color', '#ffffff'))},&H000000FF,{ass_color(st.get('bg', '#000000'), 0x50 if box else 0)},{ass_color(st.get('bg', '#000000'), 0x50)},{-1 if st.get('bold', True) else 0},0,0,0,100,100,0,0,{3 if box else 1},{max(2, size // 10) if box else max(2, size // 14)},0,{align},{int(W * .06)},{int(W * .06)},{margin},178",
             "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for c in cues:
        txt = str(c.get("text", "")).replace("‫", "").replace("‬", "").replace("\r", "").replace("\n", "\\N").replace("{", "(").replace("}", ")")
        if not txt.strip():
            continue
        lines.append(f"Dialogue: 0,{ass_time(float(c['t0']))},{ass_time(float(c['t1']))},Default,,0,0,0,,‫{txt}")
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(lines) + "\n")


def parse_srt(text):
    cues = []
    blocks = re.split(r"\n\s*\n", text.replace("\r", "").strip())
    for b in blocks:
        ls = [x for x in b.split("\n") if x.strip()]
        for i, l in enumerate(ls):
            m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", l.strip())
            if m:
                g = [int(x) for x in m.groups()]
                t0 = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / (1000 if len(m.group(4)) == 3 else 100)
                t1 = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / (1000 if len(m.group(8)) == 3 else 100)
                txt = " ".join(ls[i + 1:]).replace("‫", "").replace("‬", "").strip()
                if txt:
                    cues.append({"t0": round(t0, 3), "t1": round(t1, 3), "text": txt})
                break
    return cues


# ================================================================ بناء أمر التصدير
def even(x):
    return max(2, int(round(x / 2)) * 2)


def atempo_chain(s):
    out = []
    while s > 2.0:
        out.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        out.append("atempo=0.5")
        s /= 0.5
    out.append(f"atempo={s:.6f}")
    return ",".join(out)


def clip_dur(c, media):
    if c.get("type") == "card":
        return float(c.get("dur", 4))
    m = media.get(c.get("media"), {})
    if m.get("kind") == "image":
        return float(c.get("dur", 5))
    return max(0.05, (float(c["out"]) - float(c["in"])) / float(c.get("speed", 1) or 1))


def lerp_expr(pts, key, offset):
    """تعبير FFmpeg يحرك قيمة خطياً بين نقاط زمنية: [(t, v), ...]."""
    if len(pts) == 1:
        return f"{pts[0][1] - offset:.1f}"
    expr = f"{pts[-1][1] - offset:.1f}"
    for i in range(len(pts) - 2, -1, -1):
        (t0, v0), (t1, v1) = pts[i], pts[i + 1]
        dt = max(1e-3, t1 - t0)
        seg = f"({v0 - offset:.1f}+({v1 - v0:.1f})*(t-{t0:.3f})/{dt:.3f})"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    return f"if(lt(t,{pts[0][0]:.3f}),{pts[0][1] - offset:.1f},{expr})"


def build_export(proj, plan, out_path, opts, tmp):
    """يبني أمر FFmpeg كاملاً من المشروع وخطة الطبقات المرسومة في الواجهة. يعيد (الأمر، المدة الكلية)."""
    media = proj.get("media", {})
    clips = proj.get("clips", [])
    if not clips:
        raise RuntimeError("أضف مقطعاً واحداً على الأقل إلى المخطط الزمني")
    W, H = int(proj["out"]["w"]), int(proj["out"]["h"])
    res = opts.get("res")
    if res and str(res).isdigit():
        k = int(res) / min(W, H)
        W, H = even(W * k), even(H * k)
    W, H = even(W), even(H)
    fps = float(opts.get("fps") or proj["out"].get("fps") or 30)
    fmt = opts.get("format", "mp4")
    audio_only = fmt in ("mp3", "m4a", "wav")
    gif = fmt == "gif"

    inputs, fg = [], []

    def add_input(args):
        inputs.append(args)
        return len(inputs) - 1

    def png_file(name, data_url):
        p = os.path.join(tmp, name)
        with open(p, "wb") as f:
            f.write(base64.b64decode(data_url.split(",", 1)[1]))
        return p

    fit = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    T = 0.0
    cat = []
    cards = plan.get("cards", {})
    for i, c in enumerate(clips):
        d = clip_dur(c, media)
        f = c.get("filters", {}) or {}
        vf, af = [], []
        m = media.get(c.get("media"), {})
        if c.get("type") == "card" or m.get("kind") == "image":
            src = png_file(f"card_{i}.png", cards[c["id"]]) if c.get("type") == "card" else m["path"]
            idx = add_input(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{d:.3f}", "-i", src])
            vf.append(f"[{idx}:v]{fit},fps={fps:g},format=yuv420p")
            has_a = False
        else:
            idx = add_input(["-i", m["path"]])
            sp = float(c.get("speed", 1) or 1)
            vf.append(f"[{idx}:v]trim=start={float(c['in']):.3f}:end={float(c['out']):.3f},setpts=PTS-STARTPTS")
            if abs(sp - 1) > 1e-3:
                vf.append(f"setpts=PTS/{sp:.5f}")
            has_a = m.get("hasAudio") and not c.get("mute")
            if has_a:
                af.append(f"[{idx}:a]atrim=start={float(c['in']):.3f}:end={float(c['out']):.3f},asetpts=PTS-STARTPTS")
                if abs(sp - 1) > 1e-3:
                    af.append(atempo_chain(sp))
        # الفلاتر
        if f.get("rotate"):
            vf.append({90: "transpose=1", 180: "transpose=1,transpose=1", 270: "transpose=2"}.get(int(f["rotate"]) % 360, "null"))
        if f.get("flipH"):
            vf.append("hflip")
        if f.get("flipV"):
            vf.append("vflip")
        if f.get("denoise"):
            vf.append(f"hqdn3d={2 + 4 * float(f['denoise']):.2f}")
        b, ct, sa, ga = float(f.get("bright", 0)), float(f.get("contrast", 1)), float(f.get("sat", 1)), float(f.get("gamma", 1))
        if abs(b) > .001 or abs(ct - 1) > .001 or abs(sa - 1) > .001 or abs(ga - 1) > .001:
            vf.append(f"eq=brightness={b:.3f}:contrast={ct:.3f}:saturation={sa:.3f}:gamma={ga:.3f}")
        if f.get("gray"):
            vf.append("hue=s=0")
        if f.get("sepia"):
            vf.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")
        if f.get("sharpen"):
            vf.append(f"unsharp=5:5:{float(f['sharpen']) * 1.5:.2f}")
        if f.get("blur"):
            vf.append(f"boxblur={max(1, int(float(f['blur']) * 10))}:1")
        if f.get("vignette"):
            vf.append("vignette=PI/4")
        vf.append(f"{fit},fps={fps:g},format=yuv420p")
        if f.get("fadeIn"):
            vf.append(f"fade=t=in:st=0:d={float(f['fadeIn']):.2f}")
        if f.get("fadeOut"):
            vf.append(f"fade=t=out:st={max(0, d - float(f['fadeOut'])):.3f}:d={float(f['fadeOut']):.2f}")
        vf.append(f"trim=duration={d:.3f},setpts=PTS-STARTPTS")
        fg.append(",".join(vf) + f"[v{i}]")
        if has_a:
            vol = float(c.get("vol", 1))
            if abs(vol - 1) > .001:
                af.append(f"volume={vol:.3f}")
            if f.get("adenoise"):
                af.append(f"afftdn=nr={10 + 20 * float(f['adenoise']):.1f}:nf=-30")
            if f.get("norm"):
                af.append("loudnorm=I=-16:TP=-1.5:LRA=11")
            af.append("aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo")
            if f.get("fadeIn"):
                af.append(f"afade=t=in:st=0:d={float(f['fadeIn']):.2f}")
            if f.get("fadeOut"):
                af.append(f"afade=t=out:st={max(0, d - float(f['fadeOut'])):.3f}:d={float(f['fadeOut']):.2f}")
            af.append(f"apad,atrim=duration={d:.3f}")
            fg.append(",".join(af) + f"[a{i}]")
        else:
            fg.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.3f}[a{i}]")
        cat.append(f"[v{i}][a{i}]")
        T += d
    fg.append("".join(cat) + f"concat=n={len(clips)}:v=1:a=1[vc][ac]")
    cur = "vc"
    n = 0

    def nl():
        nonlocal n
        n += 1
        return f"x{n}"

    anns = proj.get("anns", [])
    # التكبير (قبل الطبقات حتى لا تتكبّر الشروحات معه)
    for a in anns:
        if a.get("type") != "zoom":
            continue
        t0, t1 = float(a["t0"]), float(a["t1"])
        e = min(float(a.get("ease", .6)), (t1 - t0) / 2)
        rw, rh = max(.05, float(a["w"])), max(.05, float(a["h"]))
        k = min(1 / rw, 1 / rh, 6)
        cx, cy = float(a["x"]) + rw / 2, float(a["y"]) + rh / 2
        P = f"max(0,min(1,min((t-{t0:.3f})/{e:.3f},({t1:.3f}-t)/{e:.3f})))"
        S = f"(1+{k - 1:.4f}*{P})"
        o = nl()
        fg.append(f"[{cur}]scale=w='trunc({W}*{S}/2)*2':h='trunc({H}*{S}/2)*2':eval=frame,"
                  f"crop={W}:{H}:x='max(0,min(iw-{W},(0.5+({cx:.4f}-0.5)*{P})*iw-{W / 2}))':y='max(0,min(ih-{H},(0.5+({cy:.4f}-0.5)*{P})*ih-{H / 2}))',setsar=1[{o}]")
        cur = o
    # التمويه
    for a in anns:
        if a.get("type") != "blur":
            continue
        x, y = int(float(a["x"]) * W), int(float(a["y"]) * H)
        w, h = even(float(a["w"]) * W), even(float(a["h"]) * H)
        w, h = min(w, W - x), min(h, H - y)
        if w < 4 or h < 4:
            continue
        s1, s2, bb, o = nl(), nl(), nl(), nl()
        r = max(2, int(min(w, h) * float(a.get("strength", .5)) * .25))
        fg.append(f"[{cur}]split[{s1}][{s2}];[{s2}]crop={w}:{h}:{x}:{y},boxblur={r}:3[{bb}];[{s1}][{bb}]overlay={x}:{y}:enable='between(t,{float(a['t0']):.3f},{float(a['t1']):.3f})'[{o}]")
        cur = o
    # الطبقات المرسومة: نصوص وأشكال وصور ومؤشر ونقرات وعلامة مائية
    for j, ov in enumerate(plan.get("overlays", [])):
        p = png_file(f"ov_{j}.png", ov["png"])
        t0, t1 = float(ov["t0"]), min(float(ov["t1"]), T)
        if t1 <= t0:
            continue
        idx = add_input(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{t1 + .1:.3f}", "-i", p])
        fi, fo = float(ov.get("fadeIn", 0)), float(ov.get("fadeOut", 0))
        chain = f"[{idx}:v]format=rgba"
        if fi > 0:
            chain += f",fade=t=in:st={t0:.3f}:d={fi:.2f}:alpha=1"
        if fo > 0:
            chain += f",fade=t=out:st={max(t0, t1 - fo):.3f}:d={fo:.2f}:alpha=1"
        il, o = nl(), nl()
        fg.append(chain + f"[{il}]")
        if ov.get("path"):
            pts = [(float(q["t"]), float(q["x"]) * W) for q in ov["path"]]
            ptsy = [(float(q["t"]), float(q["y"]) * H) for q in ov["path"]]
            hx, hy = float(ov.get("hx", 0)), float(ov.get("hy", 0))
            xe, ye = lerp_expr(pts, "x", hx), lerp_expr(ptsy, "y", hy)
        else:
            xe, ye = f"{float(ov['x']):.1f}", f"{float(ov['y']):.1f}"
        fg.append(f"[{cur}][{il}]overlay=x='{xe}':y='{ye}':enable='between(t,{t0:.3f},{t1:.3f})':eof_action=pass:format=auto[{o}]")
        cur = o
    # الترجمة النصية
    subs = proj.get("subs") or {}
    if subs.get("burn") and subs.get("cues"):
        write_ass(os.path.join(tmp, "subs.ass"), subs["cues"], subs.get("style", {}), W, H)
        fd = os.path.join(tmp, "fonts")
        os.makedirs(fd, exist_ok=True)
        src_fonts = resource_path("fonts")
        if os.path.isdir(src_fonts):
            for fn in os.listdir(src_fonts):
                if fn.lower().endswith((".ttf", ".otf")):
                    shutil.copy2(os.path.join(src_fonts, fn), fd)
        o = nl()
        fg.append(f"[{cur}]subtitles=subs.ass:fontsdir=fonts[{o}]")
        cur = o
    # الصوت الإضافي
    acur = "ac"
    tracks = proj.get("audio", [])
    mix = []
    for k2, a in enumerate(tracks):
        m = media.get(a.get("media"), {})
        if not m:
            continue
        st = float(a.get("start", 0))
        if st >= T:
            continue
        idx = add_input((["-stream_loop", "-1"] if a.get("loop") else []) + ["-i", m["path"]])
        ain, aout = float(a.get("in", 0)), a.get("out")
        dur = (float(aout) - ain) if (aout is not None and not a.get("loop")) else (T - st)
        dur = min(dur, T - st)
        ch = f"[{idx}:a]atrim=start={ain:.3f}:duration={dur:.3f},asetpts=PTS-STARTPTS,volume={float(a.get('vol', .6)):.3f}"
        if a.get("fadeIn"):
            ch += f",afade=t=in:st=0:d={float(a['fadeIn']):.2f}"
        if a.get("fadeOut"):
            ch += f",afade=t=out:st={max(0, dur - float(a['fadeOut'])):.3f}:d={float(a['fadeOut']):.2f}"
        ch += f",aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,adelay={int(st * 1000)}|{int(st * 1000)}"
        lb = f"m{k2}"
        fg.append(ch + f"[{lb}]")
        mix.append(f"[{lb}]")
    if mix:
        o = nl()
        fg.append(f"[{acur}]" + "".join(mix) + f"amix=inputs={len(mix) + 1}:normalize=0:duration=first:dropout_transition=0[{o}]")
        acur = o
    # الإخراج
    cmd = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-y"]
    for a in inputs:
        cmd += a
    if gif:
        gw = even(min(W, int(opts.get("gifw", 640))))
        o1, o2, pal, o = nl(), nl(), nl(), nl()
        fg.append(f"[{cur}]fps={min(fps, 12):g},scale={gw}:-2:flags=lanczos,split[{o1}][{o2}];[{o1}]palettegen=stats_mode=diff[{pal}];[{o2}][{pal}]paletteuse=dither=bayer:bayer_scale=4[{o}]")
        cur = o
    if gif:
        fg.append(f"[{acur}]anullsink")
    if audio_only:
        fg.append(f"[{cur}]nullsink")
    cmd += ["-filter_complex", ";".join(fg)]
    q = {"high": 18, "medium": 23, "small": 28}.get(opts.get("quality", "medium"), 23)
    if audio_only:
        cmd += ["-map", f"[{acur}]"]
        cmd += {"mp3": ["-c:a", "libmp3lame", "-b:a", "192k"], "m4a": ["-c:a", "aac", "-b:a", "192k"], "wav": ["-c:a", "pcm_s16le"]}[fmt]
    elif gif:
        cmd += ["-map", f"[{cur}]", "-loop", "0"]
    else:
        cmd += ["-map", f"[{cur}]", "-map", f"[{acur}]"]
        if fmt == "webm":
            cmd += ["-c:v", "libvpx-vp9", "-crf", str(q + 10), "-b:v", "0", "-deadline", "realtime", "-cpu-used", "6", "-row-mt", "1", "-c:a", "libopus", "-b:a", "128k"]
        else:
            cmd += ["-c:v", "libx264", "-preset", opts.get("preset", "medium"), "-crf", str(q), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
            if fmt in ("mp4", "mov"):
                cmd += ["-movflags", "+faststart"]
        if not subs.get("burn") and subs.get("cues") and fmt in ("mkv", "mp4") and opts.get("softsubs"):
            srt = os.path.join(tmp, "soft.srt")
            with open(srt, "w", encoding="utf-8") as fsrt:
                for i, c in enumerate(subs["cues"], 1):
                    fsrt.write(f"{i}\n{srt_t(c['t0'])} --> {srt_t(c['t1'])}\n{c['text']}\n\n")
            si = len(inputs)
            cmd[cmd.index("-filter_complex"):cmd.index("-filter_complex")] = ["-i", "soft.srt"]
            cmd += ["-map", f"{si}:s", "-c:s", "mov_text" if fmt == "mp4" else "srt", "-metadata:s:s:0", "language=ara"]
    cmd += ["-r", f"{fps:g}"] if not audio_only and not gif else []
    cmd += ["-t", f"{T:.3f}", "-progress", "pipe:1", "-nostats", out_path]
    return cmd, T


def srt_t(t):
    t = max(0.0, float(t))
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d},{int(round((t - int(t)) * 1000)) % 1000:03d}"


# ================================================================ تسجيل الشاشة (ويندوز)
def dshow_audio_devices():
    if sys.platform != "win32":
        return []
    r = run([tool("ffmpeg"), "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"], timeout=20)
    txt = r.stderr.decode("utf-8", "ignore")
    out = []
    for line in txt.splitlines():
        m = re.search(r'"([^"]+)"\s*\(audio\)', line)
        if m:
            out.append(m.group(1))
    if not out:   # صيغة قديمة: قسم «DirectShow audio devices»
        sec = False
        for line in txt.splitlines():
            if "audio devices" in line:
                sec = True
                continue
            if sec:
                m = re.search(r'\]\s+"([^"]+)"', line)
                if m and "Alternative name" not in line:
                    out.append(m.group(1))
    return out


class ScreenRecorder:
    def __init__(self):
        self.proc = None
        self.path = None
        self.t0 = 0
        self.events = []
        self.moves = []
        self.screen = (1920, 1080)
        self._stop = threading.Event()

    def _cmd(self, mic, fps):
        # gdigrab يلتقط الشاشة؛ والقص إلى أبعاد زوجية ضروري لأن H.264 يرفض العرض أو الارتفاع الفردي
        cmd = [tool("ffmpeg"), "-hide_banner", "-nostdin", "-nostats", "-loglevel", "warning", "-y",
               "-thread_queue_size", "1024", "-rtbufsize", "512M", "-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", "1", "-i", "desktop"]
        if mic:
            cmd += ["-thread_queue_size", "1024", "-rtbufsize", "64M", "-f", "dshow", "-audio_buffer_size", "50", "-i", f"audio={mic}"]
        cmd += ["-map", "0:v:0"] + (["-map", "1:a:0"] if mic else [])
        cmd += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p"]
        if mic:
            cmd += ["-c:a", "aac", "-b:a", "160k"]
        return cmd + [self.path]

    def _log_tail(self, n=6):
        try:
            with open(self.log_path, encoding="utf-8", errors="ignore") as f:
                lines = [l.strip() for l in f if l.strip()]
            return "\n".join(lines[-n:])
        except Exception:
            return ""

    def start(self, mic=None, fps=30, on_hotkey=None):
        if sys.platform != "win32":
            raise RuntimeError("تسجيل الشاشة متاح في ويندوز فقط")
        import ctypes
        u = ctypes.windll.user32
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
        self.screen = (u.GetSystemMetrics(0), u.GetSystemMetrics(1))
        folder = videos_dir()
        os.makedirs(folder, exist_ok=True)
        self.log_path = os.path.join(data_dir(), "recording_log.txt")
        self.mic_failed = False
        self.events, self.moves = [], []
        for attempt_mic in ([mic, None] if mic else [None]):
            self.path = os.path.join(folder, "تسجيل_الشاشة_" + time.strftime("%Y-%m-%d_%H-%M-%S") + ".mkv")
            self._logf = open(self.log_path, "w", encoding="utf-8", errors="ignore")
            # السجل يُكتب إلى ملف لا إلى أنبوب: الأنبوب غير المقروء يمتلئ فيتجمد FFmpeg ولا يُحفظ التسجيل
            self.proc = subprocess.Popen(self._cmd(attempt_mic, fps), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._logf, creationflags=NO_WINDOW)
            t_start = time.time()
            time.sleep(1.5)
            if self.proc.poll() is None:
                break
            self._logf.close()
            err = self._log_tail()
            log("recording failed to start: " + err)
            self.proc = None
            if attempt_mic:
                self.mic_failed = True   # نعيد المحاولة دون الميكروفون
                continue
            raise RuntimeError("تعذر بدء تسجيل الشاشة:\n" + (err or "سبب غير معروف"))
        self._stop.clear()
        self.t0 = t_start + 0.35   # تأخير تقريبي لبدء التقاط أول إطار
        threading.Thread(target=self._track, args=(on_hotkey,), daemon=True).start()
        return self.path

    def _track(self, on_hotkey):
        import ctypes
        import ctypes.wintypes as wt
        u = ctypes.windll.user32
        pt = wt.POINT()
        down = False
        last_move = 0
        while not self._stop.is_set() and self.proc and self.proc.poll() is None:
            u.GetCursorPos(ctypes.byref(pt))
            t = time.time() - self.t0
            st = u.GetAsyncKeyState(0x01) & 0x8000
            if st and not down:
                self.events.append({"t": round(t, 3), "x": pt.x / self.screen[0], "y": pt.y / self.screen[1]})
            down = bool(st)
            if t - last_move > 0.1:
                self.moves.append({"t": round(t, 3), "x": pt.x / self.screen[0], "y": pt.y / self.screen[1]})
                last_move = t
            if (u.GetAsyncKeyState(0x78) & 0x8000) and on_hotkey:   # F9 لإيقاف التسجيل
                on_hotkey()
                return
            time.sleep(1 / 60)

    def stop(self):
        self._stop.set()
        if not self.proc:
            return None
        try:
            self.proc.stdin.write(b"q")
            self.proc.stdin.flush()
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=30)
        except Exception:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
        self.proc = None
        try:
            self._logf.close()
        except Exception:
            pass
        src = self.path
        if not src or not os.path.isfile(src) or os.path.getsize(src) < 1024:
            err = self._log_tail()
            log("recording not saved: " + err)
            raise RuntimeError("تعذر حفظ التسجيل" + (":\n" + err if err else ""))
        mp4 = os.path.splitext(src)[0] + ".mp4"
        r = run([tool("ffmpeg"), "-hide_banner", "-y", "-i", src, "-c", "copy", "-movflags", "+faststart", mp4], timeout=600)
        if r.returncode == 0 and os.path.isfile(mp4) and os.path.getsize(mp4) > 1024:
            try:
                os.remove(src)
            except Exception:
                pass
            return mp4
        return src


# ================================================================ واجهة البرنامج
class Api:
    def __init__(self, dev=False):
        self._dev = dev
        self._window = None
        self._media = MediaServer()
        self._rec = ScreenRecorder()
        self._events = []
        self._lock = threading.Lock()
        self._job = None
        self._cancel = threading.Event()
        self._last_dir = None
        self._settings_path = os.path.join(data_dir(), "settings.json")

    def _ev(self, kind, val=None):
        with self._lock:
            self._events.append([kind, val])

    @safe
    def poll(self):
        with self._lock:
            ev, self._events = self._events, []
        return {"events": ev, "busy": bool(self._job), "recording": self._rec.proc is not None}

    @safe
    def info(self):
        return {"version": APP_VERSION, "ffmpeg": bool(tool("ffmpeg")), "win": sys.platform == "win32", "videos_dir": videos_dir()}

    @safe
    def get_settings(self):
        try:
            with open(self._settings_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    @safe
    def set_settings(self, d):
        cur = self.get_settings() or {}
        cur.update(d or {})
        with open(self._settings_path, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False)
        return True

    def _dlg(self, kind, **kw):
        if self._dev:
            return None
        import webview
        fd = getattr(webview, "FileDialog", None)
        const = getattr(fd, kind) if fd is not None else getattr(webview, kind + "_DIALOG")
        for o in (dict(kw, directory=self._last_dir or os.path.expanduser("~")), kw):
            try:
                return self._window.create_file_dialog(const, **o)
            except Exception as e:
                log("dialog: " + repr(e))
        return None

    # ----- الوسائط
    @safe
    def pick_media(self, kind="all"):
        types = {"all": ("الوسائط (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.m4v;*.wmv;*.mp3;*.wav;*.m4a;*.aac;*.ogg;*.flac;*.png;*.jpg;*.jpeg;*.webp)", "كل الملفات (*.*)"),
                 "image": ("صور (*.png;*.jpg;*.jpeg;*.webp;*.bmp)",), "audio": ("صوت (*.mp3;*.wav;*.m4a;*.aac;*.ogg;*.flac;*.opus)",),
                 "subs": ("ترجمة (*.srt;*.json)",)}[kind]
        res = self._dlg("OPEN", allow_multiple=kind not in ("subs",), file_types=types)
        paths = list(res) if isinstance(res, (list, tuple)) else ([res] if res else [])
        if paths:
            self._last_dir = os.path.dirname(paths[0])
        return paths

    @safe
    def add_media(self, paths):
        out = []
        for p in paths or []:
            if not os.path.isfile(p):
                continue
            ext = os.path.splitext(p)[1].lower()
            if ext not in VIDEO_EXT + AUDIO_EXT + IMAGE_EXT:
                continue
            info = probe(p)
            m = {"id": "m" + fkey(p)[:10], "path": p, "name": os.path.basename(p), **info, "url": self._media.url(p)}
            out.append(m)
            threading.Thread(target=self._thumbs, args=(m,), daemon=True).start()
        return out

    def _thumbs(self, m):
        try:
            if m["kind"] == "video":
                s = make_strip(m["path"], m["dur"])
                if s:
                    self._ev("strip", {"id": m["id"], "url": self._media.url(s)})
            if m["kind"] in ("video", "audio") and m.get("hasAudio", True):
                w = make_wave(m["path"])
                if w:
                    self._ev("wave", {"id": m["id"], "url": self._media.url(w)})
            if m["kind"] == "image":
                self._ev("strip", {"id": m["id"], "url": self._media.url(m["path"])})
        except Exception as e:
            log("thumbs: " + repr(e))

    @safe
    def refresh_media(self, mlist):
        """بعد فتح مشروع: روابط جديدة للمعاينة، وتنبيه بالملفات المفقودة."""
        out = []
        for m in mlist or []:
            p = m.get("path")
            if p and os.path.isfile(p):
                m["url"] = self._media.url(p)
                m["missing"] = False
                threading.Thread(target=self._thumbs, args=(m,), daemon=True).start()
            else:
                m["missing"] = True
            out.append(m)
        return out

    @safe
    def proxy(self, mid, path):
        def job():
            try:
                p = make_proxy(path, lambda pct: self._ev("proxyprog", {"id": mid, "pct": pct}))
                self._ev("proxy", {"id": mid, "url": self._media.url(p)})
            except Exception as e:
                self._ev("proxyerr", {"id": mid, "err": str(e)})
        threading.Thread(target=job, daemon=True).start()
        return True

    @safe
    def read_subs(self, path):
        with open(path, encoding="utf-8-sig", errors="ignore") as f:
            txt = f.read()
        if path.lower().endswith(".json"):
            d = json.loads(txt)
            cues = []
            for r in d if isinstance(d, list) else [d]:
                for s in r.get("segments", []):
                    cues.append({"t0": s["start"], "t1": s["end"], "text": s["text"]})
            return cues
        return parse_srt(txt)

    @safe
    def image_data(self, path):
        with open(path, "rb") as f:
            b = f.read()
        ext = os.path.splitext(path)[1].lower().lstrip(".").replace("jpg", "jpeg")
        return f"data:image/{ext};base64," + base64.b64encode(b).decode()

    # ----- تسجيل الشاشة
    @safe
    def audio_devices(self):
        return dshow_audio_devices()

    @safe
    def rec_start(self, mic=None, fps=30):
        if self._window and not self._dev:
            try:
                self._window.minimize()
            except Exception:
                pass
        time.sleep(0.6)
        try:
            self._rec.start(mic or None, int(fps or 30), on_hotkey=lambda: threading.Thread(target=self._hot_stop, daemon=True).start())
        except Exception:
            self._restore()
            raise
        return {"path": self._rec.path, "mic_failed": self._rec.mic_failed}

    def _restore(self):
        try:
            if self._window and not self._dev:
                self._window.restore()
        except Exception:
            pass

    def _hot_stop(self):
        r = self.rec_stop()
        if isinstance(r, dict) and r.get("__error"):
            self._ev("recerr", r["__error"])
            r = None
        self._ev("recdone", r)
        try:
            self._window.restore()
        except Exception:
            pass

    @safe
    def rec_stop(self):
        if self._rec.proc is None:
            return None
        p = self._rec.stop()
        if not p:
            raise RuntimeError("تعذر حفظ التسجيل")
        self._restore()
        media = self.add_media([p])
        return {"media": media[0] if isinstance(media, list) and media else None, "clicks": self._rec.events, "moves": self._rec.moves}

    # ----- المشروع
    @safe
    def save_project(self, text, path=None):
        if not path:
            res = self._dlg("SAVE", save_filename="مشروع فيديو.vidproj", file_types=("مشروع استوديو الفيديو (*.vidproj)",))
            path = res[0] if isinstance(res, (list, tuple)) else res
            if not path:
                return None
            if not path.lower().endswith(".vidproj"):
                path += ".vidproj"
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    @safe
    def open_project(self):
        res = self._dlg("OPEN", allow_multiple=False, file_types=("مشروع استوديو الفيديو (*.vidproj)",))
        p = res[0] if isinstance(res, (list, tuple)) else res
        if not p:
            return None
        with open(p, encoding="utf-8") as f:
            return {"path": p, "text": f.read()}

    @safe
    def autosave(self, text):
        with open(os.path.join(data_dir(), "autosave.vidproj"), "w", encoding="utf-8") as f:
            f.write(text)
        return True

    @safe
    def load_autosave(self):
        p = os.path.join(data_dir(), "autosave.vidproj")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read()
        return None

    # ----- التصدير
    @safe
    def export(self, proj, plan, opts):
        if self._job:
            raise RuntimeError("هناك تصدير قيد التنفيذ")
        ext = "." + opts.get("format", "mp4")
        name = re.sub(r'[\\/:*?"<>|]+', " ", proj.get("title") or "فيديو").strip() + ext
        if self._dev:
            out = os.path.join(data_dir(), name)
        else:
            res = self._dlg("SAVE", save_filename=name, directory=videos_dir(), file_types=(f"{ext[1:].upper()} (*{ext})",))
            out = res[0] if isinstance(res, (list, tuple)) else res
            if not out:
                return None
            if not out.lower().endswith(ext):
                out += ext
        self._cancel.clear()
        self._job = threading.Thread(target=self._export, args=(proj, plan, opts, out), daemon=True)
        self._job.start()
        return out

    def _export(self, proj, plan, opts, out):
        tmp = tempfile.mkdtemp(prefix="vstudio_")
        t0 = time.time()
        try:
            cmd, T = build_export(proj, plan, out + ".part" + os.path.splitext(out)[1], opts, tmp)
            log("EXPORT: " + " ".join(cmd))
            self._ev("expstart", {"dur": T})
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW, cwd=tmp)
            err = []

            def rd():
                for line in p.stderr:
                    err.append(line.decode("utf-8", "ignore").rstrip())
                    del err[:-30]
            threading.Thread(target=rd, daemon=True).start()
            for raw in p.stdout:
                line = raw.decode("utf-8", "ignore").strip()
                if line.startswith("out_time_us="):
                    try:
                        sec = int(line.split("=")[1]) / 1e6
                        el = time.time() - t0
                        pct = min(99.5, sec / T * 100) if T else 0
                        self._ev("expprog", {"pct": pct, "eta": (el / pct * (100 - pct)) if pct > 1 else None})
                    except ValueError:
                        pass
                if self._cancel.is_set():
                    p.kill()
                    break
            p.wait()
            part = out + ".part" + os.path.splitext(out)[1]
            if self._cancel.is_set():
                if os.path.exists(part):
                    os.remove(part)
                self._ev("expcancel")
                return
            if p.returncode != 0 or not os.path.isfile(part):
                time.sleep(.3)
                msg = "\n".join(l for l in err[-8:] if l)
                log("EXPORT ERR: " + "\n".join(err))
                raise RuntimeError("فشل التصدير:\n" + msg)
            if os.path.exists(out):
                os.remove(out)
            os.replace(part, out)
            self._ev("expdone", {"path": out, "size": os.path.getsize(out), "secs": round(time.time() - t0, 1)})
        except Exception as e:
            log(traceback.format_exc())
            self._ev("experr", str(e))
        finally:
            self._job = None
            shutil.rmtree(tmp, ignore_errors=True)

    @safe
    def cancel_export(self):
        self._cancel.set()
        return True

    @safe
    def show_in_folder(self, path):
        if sys.platform == "win32" and path:
            if os.path.isfile(path):
                subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                os.startfile(path if os.path.isdir(path) else os.path.dirname(path))
        return True

    @safe
    def open_file(self, path):
        if sys.platform == "win32":
            os.startfile(path)
        return True


# ================================================================ اختبار ذاتي (يُشغَّل أثناء البناء)
def selftest(out_path):
    lines = []
    try:
        ff = tool("ffmpeg")
        lines.append(f"OK   ffmpeg: {ff}")
        tmpd = os.path.join(data_dir(), "selftest")
        shutil.rmtree(tmpd, ignore_errors=True)
        os.makedirs(tmpd)
        v = os.path.join(tmpd, "clip.mp4")
        run([ff, "-hide_banner", "-y", "-f", "lavfi", "-i", "testsrc=s=640x360:d=6:r=30", "-f", "lavfi", "-i", "sine=f=440:d=6", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", v], timeout=120)
        mus = os.path.join(tmpd, "music.mp3")
        run([ff, "-hide_banner", "-y", "-f", "lavfi", "-i", "sine=f=220:d=3", mus], timeout=60)
        png = os.path.join(tmpd, "ov.png")
        run([ff, "-hide_banner", "-y", "-f", "lavfi", "-i", "color=c=red@0.6:s=160x60,format=rgba", "-frames:v", "1", png], timeout=60)
        with open(png, "rb") as f:
            durl = "data:image/png;base64," + base64.b64encode(f.read()).decode()
        info = probe(v)
        lines.append(("OK   " if abs(info["dur"] - 6) < .2 and info["hasAudio"] else "FAIL ") + f"probe {info}")
        api_media = {"m1": {"path": v, **info}, "m2": {"path": mus, **probe(mus)}}
        proj = {"title": "اختبار", "out": {"w": 640, "h": 360, "fps": 30}, "media": api_media,
                "clips": [{"id": "c0", "type": "card", "dur": 1.5},
                          {"id": "c1", "media": "m1", "in": 0, "out": 4, "speed": 2, "vol": 1, "filters": {"bright": .05, "denoise": .5, "adenoise": .5, "fadeIn": .3}},
                          {"id": "c2", "media": "m1", "in": 4, "out": 6, "speed": .5, "vol": .8, "filters": {"gray": True, "sharpen": .5}}],
                "anns": [{"type": "zoom", "t0": 1.6, "t1": 3.4, "x": .2, "y": .2, "w": .5, "h": .5},
                         {"type": "blur", "t0": 2, "t1": 5, "x": .6, "y": .6, "w": .3, "h": .3}],
                "audio": [{"media": "m2", "start": 1, "in": 0, "out": 3, "vol": .5, "fadeIn": .5}],
                "subs": {"burn": True, "cues": [{"t0": .5, "t1": 3, "text": "مرحباً بكم في الدرس"}], "style": {}}}
        plan = {"cards": {"c0": durl}, "overlays": [{"png": durl, "x": 20, "y": 20, "t0": 1, "t1": 4, "fadeIn": .3, "fadeOut": .3},
                                                     {"png": durl, "t0": 2, "t1": 5, "path": [{"t": 2, "x": .1, "y": .1}, {"t": 3, "x": .5, "y": .5}, {"t": 5, "x": .8, "y": .2}]}]}
        for fmt in ("mp4", "gif", "mp3", "webm"):
            out = os.path.join(tmpd, "out." + fmt)
            cmd, T = build_export(proj, plan, out, {"format": fmt, "quality": "small", "preset": "ultrafast"}, tmpd)
            r = run(cmd, timeout=600, cwd=tmpd)
            ok = r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1000
            d = probe(out)["dur"] if ok and fmt != "gif" else 0
            lines.append(("OK   " if ok and (fmt == "gif" or abs(d - T) < .6) else "FAIL ") + f"export {fmt} T={T:.2f} got={d:.2f} " + ("" if ok else r.stderr.decode("utf-8", "ignore")[-600:]))
        lines.append(("OK   " if len(parse_srt("1\n00:00:01,000 --> 00:00:02,500\n‫نص‬\n")) == 1 else "FAIL ") + "srt")
    except Exception as e:
        lines.append("FAIL " + repr(e) + traceback.format_exc())
    try:
        import webview  # noqa: F401
        lines.append("OK   import webview")
    except Exception as e:
        lines.append("FAIL import webview: " + repr(e))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def run_dev(port=8768):
    from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
    api = Api(dev=True)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path.split("?")[0].lstrip("/") or "index.html"
            f = resource_path(*p.split("/"))
            if not os.path.isfile(f):
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(f)[0] or "application/octet-stream")
            self.end_headers()
            with open(f, "rb") as fh:
                self.wfile.write(fh.read())

        def do_POST(self):
            name = self.path.split("/api/")[-1]
            args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
            fn = getattr(api, name, None)
            res = fn(*args) if fn and not name.startswith("_") else {"__error": "unknown"}
            out = json.dumps(res, ensure_ascii=False, default=str).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json; charset=utf-8"); self.end_headers(); self.wfile.write(out)

    print(f"dev on http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()


def main():
    if "--selftest" in sys.argv:
        selftest(sys.argv[sys.argv.index("--selftest") + 1])
        return
    if "--dev" in sys.argv:
        run_dev()
        return
    import webview
    api = Api()
    window = webview.create_window(APP_NAME, url=resource_path("index.html"), js_api=api, width=1440, height=900,
                                   min_size=(1100, 700), background_color="#F6F3EA", maximized=True)
    api._window = window

    def bind_drop():
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
                if paths:
                    window.evaluate_js(f"window.onDroppedPaths({json.dumps(paths, ensure_ascii=False)})")
            window.dom.document.events.dragover += DOMEventHandler(lambda e: None, True, True)
            window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception as e:
            log("drop bind failed: " + repr(e))
    window.events.loaded += bind_drop
    webview.start(gui="edgechromium", private_mode=False, http_port=free_port(), storage_path=os.path.join(data_dir(), "webview"))


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:
        try:
            _f = open(os.path.join(data_dir(), "debug.log"), "a", encoding="utf-8", buffering=1)
        except Exception:
            _f = open(os.devnull, "w")
        sys.stdout = sys.stdout or _f
        sys.stderr = sys.stderr or _f
    main()
