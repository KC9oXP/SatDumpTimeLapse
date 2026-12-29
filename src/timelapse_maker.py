"""
GOES Time-lapse Maker
Builds one compressed video per image type from <Live Output>/GOES/<sat>/<view>/<type>/
at the original image resolution, sorted by the timestamp in each file name.
Videos are updated incrementally: only new images are encoded, then the pieces are joined
without re-encoding.

Run with no arguments for the window, or:
  --update-all   update every video without a window
  --self-test    open the window, close it again and exit (used to check the packages)
  --version      print the version
"""
import json, os, re, shutil, struct, subprocess, sys, threading, time, queue, datetime, glob

VERSION = "1.2.0"
WINDOWS = os.name == "nt"
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
RES_DIR = getattr(sys, "_MEIPASS", APP_DIR)


def config_dir():
    """Settings live in the user's profile, or beside the app when portable.txt is there."""
    if os.path.exists(os.path.join(APP_DIR, "portable.txt")):
        return APP_DIR
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SatDumpTimeLapse")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                        "satdump-timelapse")


CONFIG_PATH = os.path.join(config_dir(), "config.json")
OLD_CONFIG_PATH = os.path.join(APP_DIR, "config.json")      # where v1.0.0 kept it
READ_ONLY = "--self-test" in sys.argv                       # the self-test never touches settings
DEFAULTS = {
    "source_root": "",
    "output_root": os.path.join(os.path.expanduser("~"), "Videos", "GOES Timelapses"),
    "legacy_scan": True,          # also read the old stock-SatDump layout (session\IMAGES\sat\view\time\)
    "legacy_root": "",
    "skip_folders": ["EMWIN", "NWS Charts", "Admin Messages", "_raw"],
    "fps": 15,
    "encoder": "nvenc_hevc",      # nvenc_hevc | x265 | x264
    "quality": 26,                # lower = better quality / bigger file
    "auto_update": False,
    "auto_minutes": 30,
    "min_file_age_sec": 60,       # ignore images still being written
    "ffmpeg": "",
    "parallel_jobs": 3,           # image types encoded at the same time (3 is fastest on an RTX 4070 Ti)
    "nvenc_split": True,          # split-frame NVENC encoding (needs a GPU with 2+ NVENC engines)
    "stamp": False,               # burn date/time from the file name into each frame
    "stamp_pos": "Bottom left",   # see STAMP_POSITIONS, or "Custom X/Y"
    "stamp_x": 20,                # pixels from the left (Custom X/Y only)
    "stamp_y": 20,                # pixels from the top (Custom X/Y only)
    "stamp_size": 0,              # font size in pixels, 0 = automatic (image height / 35)
    "stamp_color": "white",
    "stamp_font": "",             # font file, "" = pick one automatically
    "delete_photos": False,       # delete photos once they are in the video
    "delete_days": 0,             # days to keep a photo after it was added to the video, 0 = right away
    "delete_min_age_hours": 2,    # never delete newer photos: SatDump still reads them for composites
}
TS_RE = re.compile(r"_(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})Z", re.I)
CREATE_NO_WINDOW = 0x08000000 if WINDOWS else 0


def load_config():
    cfg = dict(DEFAULTS)
    for path in (CONFIG_PATH, OLD_CONFIG_PATH):
        if not READ_ONLY and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cfg.update(json.load(f))
                break
            except Exception:
                pass
    return cfg


def save_config(cfg):
    if READ_ONLY:
        return
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


def child_env():
    """Environment for other programs. A packaged Linux build points LD_LIBRARY_PATH at its own
    libraries, which would break the system ffmpeg and video player."""
    env = dict(os.environ)
    if FROZEN and not WINDOWS:
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if orig:
            env["LD_LIBRARY_PATH"] = orig
    return env


def open_path(path):
    """Open a file or folder with the system's default program."""
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", path], env=child_env(), stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)


def find_font(cfg):
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for p in (cfg.get("stamp_font"),
              os.path.join(fonts, "arial.ttf"), os.path.join(fonts, "segoeui.ttf"),
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
              "/usr/share/fonts/TTF/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        if p and os.path.exists(p):
            return p
    if not WINDOWS:
        try:
            p = subprocess.run(["fc-match", "-f", "%{file}", "sans"], env=child_env(),
                               capture_output=True, text=True, timeout=10).stdout.strip()
            if os.path.exists(p):
                return p
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def find_ffmpeg(cfg):
    if cfg.get("ffmpeg") and os.path.exists(cfg["ffmpeg"]):
        return cfg["ffmpeg"]
    p = shutil.which("ffmpeg")
    if p:
        return p
    pk = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    hits = glob.glob(os.path.join(pk, "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe"))
    if hits:
        return sorted(hits)[-1]
    local = os.path.join(APP_DIR, "ffmpeg.exe" if WINDOWS else "ffmpeg")
    return local if os.path.exists(local) else None


FFMPEG_HELP = ("ffmpeg not found. Install it with:  winget install Gyan.FFmpeg" if WINDOWS else
               "ffmpeg not found. Install it with your package manager, for example:  sudo apt install ffmpeg")


def nvenc_works(ffmpeg):
    """True if this PC can encode H.265 on an NVIDIA GPU."""
    try:
        return subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                               "color=black:s=640x480:d=0.2", "-c:v", "hevc_nvenc", "-f", "null", "-"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env=child_env(), timeout=30,
                              creationflags=CREATE_NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def file_ts(name):
    m = TS_RE.search(name)
    if not m:
        return None
    return f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}Z"


class ImageType:
    def __init__(self, cfg, sat, view, typ, imgs=None):
        self.cfg, self.sat, self.view, self.typ = cfg, sat, view, typ
        self.imgs = imgs or {}          # timestamp -> path
        self.out = os.path.join(cfg["output_root"], sat, view, typ)
        safe = f"{sat}_{view}_{typ}".replace(" ", "-")
        self.video = os.path.join(self.out, f"{safe}_timelapse.mp4")
        self.state_path = os.path.join(self.out, "state.json")

    @property
    def key(self):
        return f"{self.sat}|{self.view}|{self.typ}"

    def images(self):
        """All finished images as (timestamp, path), sorted by time."""
        return sorted(self.imgs.items())

    def state(self):
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return self.new_state()

    @staticmethod
    def new_state():
        # in_video: timestamp -> when it was added, for photos known to be in the video and not deleted
        return {"last_ts": "", "frames": 0, "segments": [], "width": 0, "height": 0,
                "encoder": "", "fps": 0, "first_ts": "", "in_video": {}, "deleted": 0}

    def photos_gone(self, st):
        """True if the video holds photos that are no longer on disk, so it can't be rebuilt."""
        have = sum(1 for ts in self.imgs if ts <= st["last_ts"])
        return (st.get("deleted", 0) > 0 or st["frames"] > have
                or any(ts not in self.imgs for ts in st.get("in_video", ())))

    def same_files(self, path):
        """Other names of this photo: the fork hard-links each photo to GOES/_raw/IMAGES|L2/<sat>/<view>/<time>/.
        The disk space is only freed when every name is gone."""
        info = os.stat(path)
        m = TS_RE.search(os.path.basename(path))
        if info.st_nlink < 2 or not m:
            return []
        folder = "{}_{}-{}-{}".format(*m.groups())
        out = []
        for kind in ("IMAGES", "L2"):
            d = os.path.join(self.cfg["source_root"], "_raw", kind, self.sat, self.view, folder)
            if os.path.isdir(d):
                out += [f.path for f in os.scandir(d)
                        if f.is_file() and os.path.samefile(f.path, path) and f.path != path]
        return out

    def save_state(self, st):
        os.makedirs(self.out, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(st, f, indent=2)
        os.replace(tmp, self.state_path)


# Old (stock SatDump 1.x) layout:
#   <Live Output>\<session>\IMAGES\<sat>\<view>\<YYYY-MM-DD_HH-MM-SS>\abi_rgb_<Name>[_map].png
#                                                                     \G19_<band>_<YYYYMMDDTHHMMSSZ>.png
#   (also ...\L2\<sat>\<view>\<time>\...).  Mapped to the same type names the organized layout uses,
#   so old and new images of one type end up in the same video.
TSDIR_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})(?:_dup\d+)?$")
CHAN_RE = re.compile(r"^G\d{2}_([A-Za-z0-9]+)_(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z\.png$", re.I)


def legacy_type_name(fname):
    m = CHAN_RE.match(fname)
    if m:
        band = m.group(1)
        ts = f"{m.group(2)}-{m.group(3)}-{m.group(4)}T{m.group(5)}:{m.group(6)}:{m.group(7)}Z"
        return ("Channel " + band if band.isdigit() else band.upper()), ts
    low = fname.lower()
    if not low.endswith(".png"):
        return None, None
    stem = fname[:-4]
    if stem.lower().startswith("abi_rgb_"):
        stem = stem[8:]
    is_map = stem.lower().endswith("_map")
    if is_map:
        stem = stem[:-4]
    name = stem.replace("_", " ").strip()
    if not name:
        return None, None
    return name + (" (map)" if is_map else ""), None


def _add(index, cfg, sat, view, typ, ts, entry, now):
    try:
        if now - entry.stat().st_mtime < cfg["min_file_age_sec"]:
            return
    except OSError:
        return
    index.setdefault((sat, view, typ), {}).setdefault(ts, entry.path)


def _subdirs(path):
    try:
        return [e for e in os.scandir(path) if e.is_dir()]
    except OSError:
        return []


def scan_legacy(cfg, index, now):
    root = cfg.get("legacy_root") or ""
    if not os.path.isdir(root):
        return
    # find IMAGES / L2 folders up to 3 levels down (root, session folders, GOES\_raw)
    found, level = [], [root]
    for _ in range(3):
        nxt = []
        for d in level:
            for e in _subdirs(d):
                if e.name.upper() in ("IMAGES", "L2"):
                    found.append(e.path)
                else:
                    nxt.append(e.path)
        level = nxt
    for base in found:
        for sat in _subdirs(base):
            for view in _subdirs(sat.path):
                for tsd in _subdirs(view.path):
                    m = TSDIR_RE.match(tsd.name)
                    if not m:
                        continue
                    dir_ts = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4)}Z"
                    try:
                        files = list(os.scandir(tsd.path))
                    except OSError:
                        continue
                    for f in files:
                        if not f.is_file():
                            continue
                        typ, ts = legacy_type_name(f.name)
                        if typ:
                            _add(index, cfg, sat.name, view.name, typ, ts or dir_ts, f, now)


def scan_types(cfg):
    """Find every image type in the organized layout and (optionally) the old SatDump layout."""
    now = time.time()
    index = {}
    root = cfg["source_root"]
    skip = set(cfg["skip_folders"])
    if os.path.isdir(root):
        for sat in _subdirs(root):
            if sat.name in skip:
                continue
            for view in _subdirs(sat.path):
                for typ in _subdirs(view.path):
                    index.setdefault((sat.name, view.name, typ.name), {})
                    try:
                        files = list(os.scandir(typ.path))
                    except OSError:
                        continue
                    for f in files:
                        if f.is_file() and f.name.lower().endswith(".png"):
                            ts = file_ts(f.name)
                            if ts:
                                _add(index, cfg, sat.name, view.name, typ.name, ts, f, now)
    if cfg.get("legacy_scan"):
        scan_legacy(cfg, index, now)
    # videos whose photos have all been deleted stay in the list
    for sat in _subdirs(cfg["output_root"]):
        for view in _subdirs(sat.path):
            for typ in _subdirs(view.path):
                if os.path.exists(os.path.join(typ.path, "state.json")):
                    index.setdefault((sat.name, view.name, typ.name), {})
    return [ImageType(cfg, s, v, t, imgs) for (s, v, t), imgs in sorted(index.items())]


def ffpath(path):
    """Path quoted for use inside an ffmpeg filter option."""
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def encoder_args(cfg, split=False):
    q = str(cfg["quality"])
    enc = cfg["encoder"]
    if enc == "x265":
        return ["-c:v", "libx265", "-preset", "medium", "-crf", q, "-tag:v", "hvc1",
                "-x265-params", "log-level=error"]
    if enc == "x264":
        return ["-c:v", "libx264", "-preset", "medium", "-crf", q]
    # p4 + split-frame encoding (uses both NVENC engines on RTX 40xx) is ~2x faster than p6
    # at these sizes with the same file size
    args = ["-c:v", "hevc_nvenc", "-preset", "p4", "-tune", "hq", "-rc", "vbr",
            "-cq", q, "-b:v", "0", "-tag:v", "hvc1"]
    if split:
        args += ["-split_encode_mode", "2"]
    return args


STAMP_POSITIONS = {
    "Top left": ("{m}", "{m}"),
    "Top center": ("(w-tw)/2", "{m}"),
    "Top right": ("w-tw-{m}", "{m}"),
    "Bottom left": ("{m}", "h-th-{m}"),
    "Bottom center": ("(w-tw)/2", "h-th-{m}"),
    "Bottom right": ("w-tw-{m}", "h-th-{m}"),
    "Custom X/Y": None,
}


def stamp_sig(cfg):
    if not cfg.get("stamp"):
        return "nostamp"
    return "stamp:{}:{}:{}:{}:{}".format(cfg["stamp_pos"], cfg["stamp_x"], cfg["stamp_y"],
                                       cfg["stamp_size"], cfg["stamp_color"])


def settings_from_sig(cfg, st):
    """The settings a video was started with, read back from its saved state."""
    old = dict(cfg)
    enc, quality, *stamp = st["encoder"].split(":")
    old.update(encoder=enc, quality=int(quality), fps=st["fps"], stamp=stamp[:1] == ["stamp"])
    if old["stamp"]:
        old.update(stamp_pos=stamp[1], stamp_x=int(stamp[2]), stamp_y=int(stamp[3]),
                   stamp_size=int(stamp[4]), stamp_color=":".join(stamp[5:]))
    return old


def stamp_filter(cfg, height, font):
    """drawtext filter that prints each frame's timestamp (from its file name)."""
    size = int(cfg.get("stamp_size") or 0) or max(16, height // 35)
    margin = max(8, size // 2)
    pos = STAMP_POSITIONS.get(cfg.get("stamp_pos"), STAMP_POSITIONS["Bottom left"])
    if pos is None:
        x, y = str(int(cfg.get("stamp_x", 20))), str(int(cfg.get("stamp_y", 20)))
    else:
        x, y = (s.format(m=margin) for s in pos)
    font = ffpath(font)
    return (f"drawtext=fontfile='{font}':text='':x={x}:y={y}:fontsize={size}"
            f":fontcolor={cfg.get('stamp_color', 'white')}:box=1:boxcolor=black@0.5"
            f":boxborderw={max(4, size // 5)}")


class Builder:
    def __init__(self, cfg, log, progress, stop_flag):
        self.cfg, self.log, self.progress, self.stop_flag = cfg, log, progress, stop_flag
        self.ffmpeg = find_ffmpeg(cfg)

    def run(self, args, stdin=subprocess.DEVNULL):
        return subprocess.Popen([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"] + args,
                                stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                env=child_env(), creationflags=CREATE_NO_WINDOW)

    def count_frames(self, path):
        """Number of frames in a video (reads the file, doesn't decode it), or None if it can't be read."""
        try:
            p = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path, "-map", "0:v:0",
                                "-c", "copy", "-f", "framecrc", "-"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                               env=child_env(), creationflags=CREATE_NO_WINDOW)
        except OSError:
            return None
        if p.returncode != 0 or p.stderr.strip():
            return None
        return sum(1 for line in p.stdout.splitlines() if line and not line.startswith("#"))    # one per frame

    def delete_photos(self, it, st):
        """Delete photos that are in the video, if that is turned on and they have been kept long enough."""
        cfg = self.cfg
        if not cfg.get("delete_photos") or self.stop_flag.is_set():
            return
        now = time.time()
        added_before = now - max(0, int(cfg.get("delete_days", 0))) * 86400
        saved_before = now - max(0, float(cfg.get("delete_min_age_hours", 2))) * 3600
        due = []
        for ts, added in st["in_video"].items():
            if added <= added_before and ts in it.imgs:
                try:
                    if os.path.getmtime(it.imgs[ts]) <= saved_before:
                        due.append(ts)
                except OSError:
                    pass
        if not due:
            return
        # make sure the finished video really holds every frame before anything is deleted
        if self.count_frames(it.video) != st["frames"]:
            if not self.join(it, st) or self.count_frames(it.video) != st["frames"]:
                self.log(f"{it.typ}: the video doesn't have the expected {st['frames']} frames, "
                         "so no photos were deleted")
                return
        n = size = failed = 0
        for ts in due:
            if self.stop_flag.is_set() or not cfg.get("delete_photos"):
                break
            path = it.imgs[ts]
            try:
                bytes_ = os.path.getsize(path)
                for other in it.same_files(path):
                    os.remove(other)
                os.remove(path)
            except OSError:
                failed += 1         # in use or protected: tried again next time
                continue
            del st["in_video"][ts], it.imgs[ts]
            st["deleted"] = st.get("deleted", 0) + 1
            n += 1
            size += bytes_
        it.save_state(st)
        self.log(f"{it.sat} / {it.view} / {it.typ}: deleted {n} photo(s) that are in the video, "
                 f"{size / 1048576:.1f} MB" + (f" ({failed} could not be deleted)" if failed else ""))

    def update(self, it, rebuild=False):
        if not self.ffmpeg:
            self.log(FFMPEG_HELP)
            return False
        cfg = self.cfg
        st = it.state()
        enc_sig = f"{cfg['encoder']}:{cfg['quality']}:{stamp_sig(cfg)}"
        changed = bool(st["segments"]) and (st["encoder"] != enc_sig or st["fps"] != cfg["fps"])
        if (changed or rebuild) and it.photos_gone(st):
            # a rebuild would lose every frame whose photo is gone
            if rebuild or any(ts > st["last_ts"] for ts in it.imgs):
                self.log(f"{it.typ}: some photos in this video are gone, so it can't be rebuilt. "
                         "Keeping it, with the settings it was made with")
            rebuild = False
            if changed:
                cfg = settings_from_sig(cfg, st)
                enc_sig = st["encoder"]
        elif changed:
            self.log(f"{it.typ}: encoder/fps/stamp settings changed, rebuilding from scratch")
            rebuild = True
        font = find_font(cfg) if cfg.get("stamp") else None
        if cfg.get("stamp") and not font:
            self.log("No font found for the date/time stamp. Set stamp_font in " + CONFIG_PATH)
            return False
        if rebuild:
            st = it.new_state()
            it.save_state(st)
            shutil.rmtree(os.path.join(it.out, "segments"), ignore_errors=True)
        if "in_video" not in st:
            # video from before v1.2.0: its photos are known only if the counts match
            old = [ts for ts in it.imgs if ts <= st["last_ts"]]
            st["in_video"] = {ts: int(time.time()) for ts in old} if len(old) == st["frames"] else {}
            if old and not st["in_video"]:
                self.log(f"{it.typ}: can't tell which older photos are in the video, so they will be kept")
            it.save_state(st)
        imgs = it.images()
        new = [p for ts, p in imgs if ts > st["last_ts"]]
        new_ts = [ts for ts, p in imgs if ts > st["last_ts"]]
        label = f"{it.sat} / {it.view} / {it.typ}"
        if not new:
            self.log(f"{label}: up to date ({st['frames']} frames)")
            self.delete_photos(it, st)
            return True
        if not st["width"]:
            sz = png_size(new[0])
            if not sz:
                self.log(f"{label}: cannot read {new[0]}")
                return False
            st["width"], st["height"] = sz[0] - sz[0] % 2, sz[1] - sz[1] % 2
            st["first_ts"] = new_ts[0]
        w, h = st["width"], st["height"]
        self.log(f"{label}: encoding {len(new)} new image(s) at {w}x{h}")

        segdir = os.path.join(it.out, "segments")
        os.makedirs(segdir, exist_ok=True)
        seg_name = f"seg_{int(time.time())}_{len(st['segments']):04d}.mp4"
        seg_path = os.path.join(segdir, seg_name)
        fps = cfg["fps"]
        vf = f"scale={w}:{h}:flags=lanczos"
        if cfg.get("stamp"):
            # one sendcmd line per frame swaps in that image's time (taken from its file name)
            cmdf = os.path.join(segdir, f"stamp_{seg_name}.txt")
            with open(cmdf, "w", encoding="utf-8") as f:
                for i, ts in enumerate(new_ts):
                    t0 = 0.0 if i == 0 else (i - 0.5) / fps
                    f.write(f"{t0:.6f} drawtext reinit 'text={ts[:10]} {ts[11:13]}\\:{ts[14:16]}\\:{ts[17:19]} UTC';\n")
            vf += ",sendcmd=f='" + ffpath(cmdf) + "'," + stamp_filter(cfg, h, font)
        vf += ",format=yuv420p"
        split = cfg["encoder"] == "nvenc_hevc" and cfg.get("nvenc_split", True)
        for attempt in (1, 2):
            args = ["-threads", "0", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "png", "-i", "-",
                    "-filter_threads", str(os.cpu_count() or 4), "-vf", vf, "-r", str(fps)] \
                + encoder_args(cfg, split) + [seg_path]
            p = self.run(args, stdin=subprocess.PIPE)
            err_buf = []
            t = threading.Thread(target=lambda: err_buf.append(p.stderr.read()), daemon=True)
            t.start()
            done = 0
            try:
                for path in new:
                    if self.stop_flag.is_set():
                        p.kill()
                        break
                    with open(path, "rb") as f:
                        p.stdin.write(f.read())
                    done += 1
                    self.progress(label, done, len(new))
                p.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            p.wait()
            t.join(5)
            if p.returncode != 0 and split and not self.stop_flag.is_set():
                self.log(f"{label}: split NVENC encoding not supported here, retrying without it")
                split = False
                self.cfg["nvenc_split"] = False
                continue
            break
        if cfg.get("stamp"):
            try:
                os.remove(cmdf)
            except OSError:
                pass
        err = (err_buf[0] if err_buf else b"").decode(errors="replace").strip()
        if p.returncode != 0 or self.stop_flag.is_set() or done != len(new):
            if os.path.exists(seg_path):
                os.remove(seg_path)
            if self.stop_flag.is_set():
                self.log(f"{label}: stopped")
            else:
                self.log(f"{label}: ffmpeg failed: {err[-400:]}")
                if cfg["encoder"] == "nvenc_hevc":
                    self.log("Tip: if NVENC keeps failing, switch the encoder to x265 in Settings.")
            return False

        # a damaged photo can be skipped by ffmpeg, so check before calling this batch "in the video"
        frames = self.count_frames(seg_path)
        if err or frames != done:
            self.log(f"{label}: ffmpeg had a problem with a photo, so this batch of {done} will not be deleted"
                     + (f": {err[-200:]}" if err else ""))
        else:
            st["in_video"].update((ts, int(time.time())) for ts in new_ts)
        st["segments"].append(seg_name)
        st["frames"] += done if frames is None else frames
        st["last_ts"] = new_ts[done - 1]
        st["encoder"], st["fps"] = enc_sig, cfg["fps"]
        result = self.join(it, st)
        if not result:
            st["segments"].pop()
            os.remove(seg_path)
            return False
        # keep the number of pieces small: fold everything into one base piece
        if len(st["segments"]) >= 20:
            base = f"base_{int(time.time())}.mp4"
            shutil.copyfile(result, os.path.join(segdir, base))
            old_segments, st["segments"] = st["segments"], [base]
            it.save_state(st)
            for s in old_segments:
                try:
                    os.remove(os.path.join(segdir, s))
                except OSError:
                    pass
        it.save_state(st)
        mb = os.path.getsize(result) / 1048576
        self.log(f"{label}: done, {st['frames']} frames, {mb:.1f} MB -> {result}")
        self.delete_photos(it, st)
        return True

    def join(self, it, st):
        """Join the pieces into the finished video. Returns its path, or None if that failed."""
        segdir = os.path.join(it.out, "segments")
        missing = [s for s in st["segments"] if not os.path.exists(os.path.join(segdir, s))]
        if missing:
            self.log(f"{it.typ}: {len(missing)} piece(s) of the video are missing from {segdir}")
            return None
        lst = os.path.join(segdir, "list.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for s in st["segments"]:
                f.write("file '" + os.path.join(segdir, s).replace("'", "'\\''") + "'\n")
        tmp = it.video + ".tmp.mp4"
        p = self.run(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
                      "-movflags", "+faststart", tmp])
        _, err = p.communicate()
        if p.returncode != 0:
            self.log(f"{it.typ}: joining failed: {err.decode(errors='replace')[-400:]}")
            return None
        for attempt in range(5):
            try:
                os.replace(tmp, it.video)
                return it.video
            except PermissionError:
                time.sleep(2)
        self.log(f"{it.typ}: video is open in a player, saved as {tmp} instead. Close the player and update again.")
        return tmp


# ---------------------------------------------------------------- headless
def headless_update_all():
    cfg = load_config()
    logp = os.path.join(cfg["output_root"], "timelapse_log.txt")
    os.makedirs(cfg["output_root"], exist_ok=True)

    def log(m):
        with open(logp, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {m}\n")
    run_jobs(cfg, scan_types(cfg), log, lambda *a: None, threading.Event())


def run_jobs(cfg, items, log, progress, stop_flag, rebuild=False, type_done=lambda it: None):
    """Update several image types at once (cfg["parallel_jobs"] at a time)."""
    from concurrent.futures import ThreadPoolExecutor

    def one(it):
        if stop_flag.is_set():
            return
        try:
            Builder(cfg, log, progress, stop_flag).update(it, rebuild)
        except Exception as e:
            log(f"{it.typ}: error {e}")
        finally:
            type_done(it)
    with ThreadPoolExecutor(max_workers=max(1, int(cfg.get("parallel_jobs", 3)))) as ex:
        list(ex.map(one, items))


# ---------------------------------------------------------------- GUI
def run_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox

    first_run = not os.path.exists(CONFIG_PATH) and not os.path.exists(OLD_CONFIG_PATH)
    cfg = load_config()
    root = tk.Tk()
    root.title(f"GOES Time-lapse Maker {VERSION}")
    try:
        root.iconphoto(True, tk.PhotoImage(file=os.path.join(RES_DIR, "assets", "icon.png")))
    except tk.TclError:
        pass
    root.geometry("1150x720")
    msgs = queue.Queue()
    stop_flag = threading.Event()
    busy = {"on": False}
    types = {}

    top = ttk.Frame(root, padding=6)
    top.pack(fill="x")
    fps_v = tk.IntVar(value=cfg["fps"])
    q_v = tk.IntVar(value=cfg["quality"])
    enc_v = tk.StringVar(value=cfg["encoder"])
    auto_v = tk.BooleanVar(value=cfg["auto_update"])
    mins_v = tk.IntVar(value=cfg["auto_minutes"])
    ttk.Label(top, text="FPS").pack(side="left")
    ttk.Spinbox(top, from_=1, to=60, width=4, textvariable=fps_v).pack(side="left", padx=(2, 10))
    ttk.Label(top, text="Encoder").pack(side="left")
    ttk.Combobox(top, values=["nvenc_hevc", "x265", "x264"], width=11, state="readonly",
                 textvariable=enc_v).pack(side="left", padx=(2, 10))
    par_v = tk.IntVar(value=cfg["parallel_jobs"])
    ttk.Label(top, text="Types at once").pack(side="left")
    ttk.Spinbox(top, from_=1, to=8, width=3, textvariable=par_v).pack(side="left", padx=(2, 10))
    ttk.Label(top, text="Quality (lower = better)").pack(side="left")
    ttk.Spinbox(top, from_=10, to=40, width=4, textvariable=q_v).pack(side="left", padx=(2, 10))
    ttk.Checkbutton(top, text="Auto-update every", variable=auto_v).pack(side="left")
    ttk.Spinbox(top, from_=5, to=1440, width=5, textvariable=mins_v).pack(side="left", padx=2)
    ttk.Label(top, text="min").pack(side="left")

    top2 = ttk.Frame(root, padding=(6, 0, 6, 6))
    top2.pack(fill="x")
    stamp_v = tk.BooleanVar(value=cfg["stamp"])
    spos_v = tk.StringVar(value=cfg["stamp_pos"])
    sx_v = tk.IntVar(value=cfg["stamp_x"])
    sy_v = tk.IntVar(value=cfg["stamp_y"])
    ssize_v = tk.IntVar(value=cfg["stamp_size"])
    scol_v = tk.StringVar(value=cfg["stamp_color"])
    ttk.Checkbutton(top2, text="Date/time stamp", variable=stamp_v).pack(side="left")
    ttk.Combobox(top2, values=list(STAMP_POSITIONS), width=13, state="readonly",
                 textvariable=spos_v).pack(side="left", padx=(2, 10))
    ttk.Label(top2, text="X").pack(side="left")
    ttk.Spinbox(top2, from_=0, to=20000, width=6, textvariable=sx_v).pack(side="left", padx=(2, 6))
    ttk.Label(top2, text="Y").pack(side="left")
    ttk.Spinbox(top2, from_=0, to=20000, width=6, textvariable=sy_v).pack(side="left", padx=(2, 10))
    ttk.Label(top2, text="Text size (0 = auto)").pack(side="left")
    ttk.Spinbox(top2, from_=0, to=500, width=5, textvariable=ssize_v).pack(side="left", padx=(2, 10))
    ttk.Label(top2, text="Color").pack(side="left")
    ttk.Combobox(top2, values=["white", "yellow", "cyan", "lime", "orange", "red", "black"], width=8,
                 textvariable=scol_v).pack(side="left", padx=2)
    ttk.Label(top2, text="(X/Y are used with \"Custom X/Y\", in pixels from the top-left corner)").pack(
        side="left", padx=8)

    from tkinter import filedialog
    top3 = ttk.Frame(root, padding=(6, 0, 6, 6))
    top3.pack(fill="x")
    src_v = tk.StringVar(value=cfg["source_root"])
    leg_v = tk.StringVar(value=cfg["legacy_root"])
    out_v = tk.StringVar(value=cfg["output_root"])
    legon_v = tk.BooleanVar(value=cfg["legacy_scan"])

    def folder_field(label, var):
        ttk.Label(top3, text=label).pack(side="left")
        ttk.Entry(top3, textvariable=var, width=16).pack(side="left", padx=2, fill="x", expand=True)
        ttk.Button(top3, text="...", width=3,
                   command=lambda: var.set(filedialog.askdirectory(initialdir=var.get()) or var.get())
                   ).pack(side="left", padx=(0, 10))
    folder_field("Organized GOES folder", src_v)
    ttk.Checkbutton(top3, text="Old SatDump layout in", variable=legon_v).pack(side="left")
    folder_field("", leg_v)
    folder_field("Videos to", out_v)

    top4 = ttk.Frame(root, padding=(6, 0, 6, 6))
    top4.pack(fill="x")
    del_v = tk.BooleanVar(value=cfg["delete_photos"])
    choices = {"Right away": 0, **{f"After {d} day" + "s" * (d > 1): d for d in (1, 2, 3, 7, 14, 30, 60, 90)}}
    days = max(0, int(cfg["delete_days"]))
    if days not in choices.values():
        choices[f"After {days} days"] = days
    when_v = tk.StringVar(value=next(k for k, d in choices.items() if d == days))

    def delete_clicked():
        if del_v.get():
            del_v.set(False)        # stays off until confirmed, an auto-update can run meanwhile
            del_v.set(messagebox.askyesno(
                "Delete photos", "Photos that are in a video will be permanently deleted, including the copy in "
                "SatDump's _raw folder. This also applies to photos already in your videos.\n\n"
                "Without its photos, a video can't be rebuilt with other settings.\n\n"
                f"When: {when_v.get().lower()}\n\nTurn this on?", icon="warning", default="no"))
        cur_cfg()
    ttk.Checkbutton(top4, text="Delete photos after they are added to a video", variable=del_v,
                    command=delete_clicked).pack(side="left")
    when = ttk.Combobox(top4, values=list(choices), width=14, state="readonly", textvariable=when_v)
    when.pack(side="left", padx=(6, 2))
    when.bind("<<ComboboxSelected>>", lambda e: cur_cfg())
    for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):     # scrolling must not change this one
        when.bind(ev, lambda e: "break")
    ttk.Label(top4, text="(photos SatDump saved in the last {:g} hours are always kept)".format(
        cfg["delete_min_age_hours"])).pack(side="left", padx=8)

    btns = ttk.Frame(root, padding=(6, 0))
    btns.pack(fill="x")

    cols = ("sat", "view", "type", "images", "video", "new", "size")
    heads = ("Satellite", "View", "Image type", "Images", "In video", "New", "Video size")
    widths = (80, 110, 380, 70, 70, 60, 90)
    mid = ttk.Frame(root, padding=6)
    mid.pack(fill="both", expand=True)
    tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
    for c, h, w in zip(cols, heads, widths):
        tree.heading(c, text=h)
        tree.column(c, width=w, anchor="w" if c in ("sat", "view", "type") else "e")
    sb = ttk.Scrollbar(mid, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    bottom = ttk.Frame(root, padding=6)
    bottom.pack(fill="x")
    status_v = tk.StringVar(value="Ready")
    ttk.Label(bottom, textvariable=status_v).pack(anchor="w")
    pbar = ttk.Progressbar(bottom, mode="determinate")
    pbar.pack(fill="x", pady=3)
    logbox = tk.Text(bottom, height=9, state="disabled", wrap="word")
    logbox.pack(fill="x")

    def cur_cfg():
        cfg.update(fps=int(fps_v.get()), quality=int(q_v.get()), encoder=enc_v.get(),
                   auto_update=bool(auto_v.get()), auto_minutes=max(5, int(mins_v.get())),
                   stamp=bool(stamp_v.get()), stamp_pos=spos_v.get(), stamp_x=int(sx_v.get()),
                   stamp_y=int(sy_v.get()), stamp_size=int(ssize_v.get()),
                   stamp_color=scol_v.get().strip() or "white",
                   source_root=src_v.get(), legacy_root=leg_v.get(), output_root=out_v.get(),
                   legacy_scan=bool(legon_v.get()), delete_photos=bool(del_v.get()),
                   delete_days=choices[when_v.get()], parallel_jobs=max(1, min(8, int(par_v.get()))))
        save_config(cfg)
        return cfg

    def log(m):
        msgs.put(("log", f"{datetime.datetime.now():%H:%M:%S}  {m}"))

    def progress(label, done, total):
        msgs.put(("prog", label, done, total))

    def refresh():
        tree.delete(*tree.get_children())
        types.clear()
        for it in scan_types(cur_cfg()):
            st = it.state()
            imgs = it.images()
            n_new = sum(1 for ts, _ in imgs if ts > st["last_ts"])
            size = f"{os.path.getsize(it.video) / 1048576:.1f} MB" if os.path.exists(it.video) else ""
            types[it.key] = it
            tree.insert("", "end", iid=it.key,
                        values=(it.sat, it.view, it.typ, len(imgs), st["frames"], n_new, size))
        status_v.set(f"{len(types)} image types found. Videos go to {cfg['output_root']}")

    def start(items, rebuild=False):
        if busy["on"]:
            messagebox.showinfo("Busy", "A build is already running.")
            return
        if not items:
            messagebox.showinfo("Nothing selected", "Select one or more image types first.")
            return
        c = cur_cfg()
        busy["on"] = True
        stop_flag.clear()

        keys = [it.key for it in items]

        def work():
            msgs.put(("status", "Scanning image folders..."))
            fresh = {t.key: t for t in scan_types(c)}
            todo = [fresh[k] for k in keys if k in fresh]
            msgs.put(("start", len(todo)))
            t0 = time.time()
            run_jobs(c, todo, log, progress, stop_flag, rebuild,
                     lambda it: msgs.put(("typedone", f"{it.sat} / {it.view} / {it.typ}")))
            log(f"Batch finished: {len(todo)} type(s) in {time.time() - t0:.0f} s")
            msgs.put(("done",))
        threading.Thread(target=work, daemon=True).start()

    def selected():
        return [types[k] for k in tree.selection() if k in types]

    def open_sel(folder=False):
        for it in selected()[:1]:
            path = it.out if folder else it.video
            if os.path.exists(path):
                open_path(path)
            else:
                messagebox.showinfo("Not built yet", "Build this type first.")

    def rebuild_sel():
        items = selected()
        if items and messagebox.askyesno("Rebuild", f"Re-encode {len(items)} video(s) from scratch?"):
            start(items, rebuild=True)

    for text, fn in [("Refresh list", refresh),
                     ("Build / update selected", lambda: start(selected())),
                     ("Build / update ALL", lambda: start(list(types.values()))),
                     ("Rebuild selected from scratch", rebuild_sel),
                     ("Stop", stop_flag.set),
                     ("Play video", lambda: open_sel(False)),
                     ("Open folder", lambda: open_sel(True))]:
        ttk.Button(btns, text=text, command=fn).pack(side="left", padx=3)
    tree.bind("<Double-1>", lambda e: open_sel(False))

    next_auto = {"t": time.time() + 60}
    job = {"total": 0, "done": 0, "active": {}}

    def pump():
        try:
            while True:
                m = msgs.get_nowait()
                if m[0] == "log":
                    logbox.configure(state="normal")
                    logbox.insert("end", m[1] + "\n")
                    logbox.see("end")
                    logbox.configure(state="disabled")
                elif m[0] == "start":
                    job["total"], job["done"], job["active"] = m[1], 0, {}
                    pbar["maximum"] = max(1, m[1]) * 1000
                elif m[0] in ("prog", "typedone"):
                    if m[0] == "prog":
                        job["active"][m[1]] = (m[2], m[3])
                    else:
                        job["active"].pop(m[1], None)
                        job["done"] += 1
                    frac = sum(d / max(1, t) for d, t in job["active"].values())
                    pbar["value"] = (job["done"] + frac) * 1000
                    act = ", ".join(f"{k.split(' / ')[-1]} {d}/{t}" for k, (d, t) in job["active"].items())
                    status_v.set(f"{job['done']}/{job['total']} types done.  Working on: {act}")
                elif m[0] == "status":
                    status_v.set(m[1])
                elif m[0] == "done":
                    busy["on"] = False
                    pbar["value"] = 0
                    refresh()
                    status_v.set("Finished. " + status_v.get())
        except queue.Empty:
            pass
        if auto_v.get() and not busy["on"] and time.time() >= next_auto["t"]:
            next_auto["t"] = time.time() + max(5, int(mins_v.get() or 30)) * 60
            refresh()
            log("Auto-update started")
            start(list(types.values()))
        root.after(300, pump)

    def setup():
        """First run: ask for the SatDump folder and pick an encoder this PC can use."""
        ff = find_ffmpeg(cfg)
        if ff and not nvenc_works(ff):
            enc_v.set("x265")
            log("No NVIDIA H.265 encoder found, using x265 (CPU).")
        messagebox.showinfo("Welcome", "Pick the folder SatDump saves its live output in.\n\n"
                            "It is the Live Processing Directory in SatDump's settings.")
        d = filedialog.askdirectory(title="SatDump live output folder")
        if d:
            if os.path.basename(os.path.normpath(d)).upper() == "GOES":
                src_v.set(d)
                leg_v.set(os.path.dirname(os.path.normpath(d)))
            else:
                src_v.set(os.path.join(d, "GOES"))
                leg_v.set(d)
        refresh()

    def offer_ffmpeg():
        if messagebox.askyesno("ffmpeg is needed", "This app uses ffmpeg to make the videos, and it is not "
                               "installed.\n\nInstall it now with winget?"):
            subprocess.Popen(["cmd", "/k", "winget install --id Gyan.FFmpeg -e"],
                             creationflags=0x00000010)      # CREATE_NEW_CONSOLE

    refresh()
    if not find_ffmpeg(cfg):
        log(FFMPEG_HELP)
    else:
        log(f"Using ffmpeg: {find_ffmpeg(cfg)}")
    root.after(300, pump)
    if READ_ONLY:
        root.after(1500, root.destroy)
    else:
        if WINDOWS and not find_ffmpeg(cfg):
            root.after(400, offer_ffmpeg)
        if first_run:
            root.after(500, setup)
    root.protocol("WM_DELETE_WINDOW", lambda: (stop_flag.set(), cur_cfg(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    if "--version" in sys.argv:
        if sys.stdout:
            print(VERSION)
    elif "--update-all" in sys.argv:
        headless_update_all()
    else:
        run_gui()
