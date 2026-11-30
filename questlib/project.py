"""Base-game quest project: game folders, pristine arcs, edits, build/install.

Layout of the workspace folder (default: ./workspace next to the app):

  <region>/original/<pack>.arc        pristine copy of the game's arc
  <region>/edits/<pack>/q_NNNNN.quest edited quest records (only changed ones)
  <region>/build/<pack>.arc           rebuilt arc = original + edits

Installing copies the built arc over the game's arc in every configured game
folder; the first install backs the game's file up as <pack>.arc.orig.
Restore puts the .orig back. Cemu reads the arc at boot, so restart the
game after installing.

Cha-Cha (the native PC port; it plays the US and the European game, both on
the US code) reads the game where it is and lays <data>/mods/content over it:
for every Cha-Cha found, the arcs are also written to
<data>/mods/content/nativeCafe/arc/quest/us/, an EU build with its entry
names moved to quest\\us\\ (Restore deletes them). Its event quest packs
are <data>/save/80000001/quest1..4.
"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from . import mt_arc
from .quest_format import Quest

QUEST_TYPE = 0x1BBFD18E      # rQuestData (DTI hash) = 'QTDS' records
PACKS = ("quest00", "quest01")
TITLE_REGIONS = {"10118300": "us", "10117200": "eu", "10104d00": "jp"}
REGION_TITLES = {v: k for k, v in TITLE_REGIONS.items()}
QUEST_ENTRY = re.compile(r"q_(\d+)$")


class ProjectError(RuntimeError):
    pass


# ----------------------------------------------------------- game folders

def content_dir(path):
    """Accept a title folder, its content folder, or anything inside
    content/; return the content folder (or None)."""
    p = Path(path)
    for cand in (p, p / "content", *p.parents):
        if (cand / "nativeCafe" / "arc" / "quest").is_dir():
            return cand
    return None


def regions_in(content):
    q = Path(content) / "nativeCafe" / "arc" / "quest"
    return sorted(d.name for d in q.iterdir()
                  if d.is_dir() and (d / "quest00.arc").exists()) if q.is_dir() else []


def title_id_of(content):
    meta = Path(content).parent / "meta" / "meta.xml"
    try:
        m = re.search(r"<title_id[^>]*>([0-9A-Fa-f]{16})<", meta.read_text(
            encoding="utf8", errors="replace"))
    except OSError:
        return None
    return m.group(1).lower() if m else None


def default_region(content):
    tid = title_id_of(content)
    regions = regions_in(content)
    guess = TITLE_REGIONS.get(tid[-8:]) if tid else None
    if guess in regions:
        return guess
    return "us" if "us" in regions else (regions[0] if regions else None)


def _mlc_from_settings(settings_xml):
    try:
        txt = Path(settings_xml).read_text(encoding="utf8", errors="replace")
    except OSError:
        return None
    m = re.search(r"<mlc_path>([^<]+)</mlc_path>", txt)
    return Path(m.group(1).strip()) if m and m.group(1).strip() else None


def mlc_of_cemu_dir(cemu_dir):
    """mlc01 folder of a Cemu install folder (portable or not)."""
    d = Path(cemu_dir)
    for s in (d / "portable" / "settings.xml", d / "settings.xml"):
        m = _mlc_from_settings(s)
        if m and (m / "usr").is_dir():
            return m
    for c in (d / "portable" / "mlc01", d / "mlc01"):
        if (c / "usr").is_dir():
            return c
    return None


def running_cemu_dirs():
    """Folders of running Cemu*.exe processes, which finds portable installs
    (Windows only, no extra modules)."""
    return running_exe_dirs(("cemu",))


def running_exe_dirs(prefixes):
    """Folders of running processes whose exe name starts with one of
    `prefixes` (lowercase)."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    try:
        psapi, k32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    except OSError:
        return []
    pids = (wintypes.DWORD * 8192)()
    got = wintypes.DWORD()
    if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got)):
        return []
    out = []
    for pid in pids[:got.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                exe = Path(buf.value)
                if exe.name.lower().startswith(tuple(prefixes)) and exe.suffix.lower() == ".exe":
                    out.append(exe.parent)
        finally:
            k32.CloseHandle(h)
    return out


def cemu_mlc_dirs(cemu_dirs=(), game_dirs=()):
    """mlc01 folders to look in: the default install (%APPDATA%/Cemu), any
    running Cemu, Cemu folders the user added, and the mlc01 a configured
    game folder lives in."""
    out = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        cemu = Path(appdata) / "Cemu"
        m = _mlc_from_settings(cemu / "settings.xml")
        if m:
            out.append(m)
        out.append(cemu / "mlc01")
    for d in list(running_cemu_dirs()) + [Path(c) for c in cemu_dirs]:
        m = mlc_of_cemu_dir(d)
        if m:
            out.append(m)
    for g in game_dirs:
        for p in Path(g).parents:
            if (p / "usr" / "title").is_dir() and (p / "usr" / "save").is_dir():
                out.append(p)
                break
    seen, res = set(), []
    for p in out:
        key = str(p.resolve()).lower() if p.exists() else None
        if key and p.is_dir() and key not in seen:
            seen.add(key)
            res.append(p)
    return res


def _is_chacha_data(d):
    return (d / "config.ini").is_file() or (d / "save").is_dir()


def chacha_data_of_dir(d):
    """Cha-Cha's data folder for a folder the user picked: a Cha-Cha folder
    (Cha-Cha.exe inside; data next to it when portable.txt is there), a data
    folder itself, or an MH3U Revival bundle (ChaCha/data). Or None."""
    d = Path(d)
    if (d / "Cha-Cha.exe").is_file():
        if (d / "portable.txt").is_file():
            return d / "data" if (d / "data").is_dir() else None
        appdata = os.environ.get("APPDATA")
        return Path(appdata) / "Cha-Cha" if appdata else None
    for c in (d / "ChaCha" / "data", d):
        if c.is_dir() and _is_chacha_data(c):
            return c
    return None


def chacha_data_dirs(extra_dirs=()):
    """Data folders of Cha-Cha installs: any running Cha-Cha, the default
    (%APPDATA%/Cha-Cha) and folders the user added (also Cemu folders: an
    MH3U Revival bundle keeps Cha-Cha in ChaCha/ next to its Cemu)."""
    out = []
    for d in list(running_exe_dirs(("cha-cha", "chacha"))) + [Path(c) for c in extra_dirs]:
        m = chacha_data_of_dir(d)
        if m:
            out.append(m)
    appdata = os.environ.get("APPDATA")
    if appdata and _is_chacha_data(Path(appdata) / "Cha-Cha"):
        out.append(Path(appdata) / "Cha-Cha")
    seen, res = set(), []
    for p in out:
        key = str(p.resolve()).lower()
        if p.is_dir() and key not in seen:
            seen.add(key)
            res.append(p)
    return res


def chacha_game_contents(data_dir):
    """Content folders of the unpacked games a Cha-Cha plays (config.ini game
    lines and its "game" folders; .wua files can't be read here)."""
    data_dir = Path(data_dir)
    tops = [data_dir / "game", data_dir.parent / "game"]
    try:
        for line in (data_dir / "config.ini").read_text(encoding="utf8",
                                                         errors="replace").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "game" and v.strip():
                tops.append(Path(v.strip()))
    except OSError:
        pass
    out = []
    for t in tops:
        if not t.is_dir():
            continue
        try:
            subs = [e for e in sorted(t.iterdir()) if e.is_dir()][:50]
        except OSError:
            subs = []
        for c in [t] + subs:
            cd = content_dir(c) if (c / "content").is_dir() or c.name == "content" else None
            if cd and cd not in out and regions_in(cd):
                out.append(cd)
    return out


def chacha_mods_dirs(extra_dirs=()):
    """[Cha-Cha data/mods/content folder] for every Cha-Cha found."""
    return [d / "mods" / "content" for d in chacha_data_dirs(extra_dirs)]


def install_label(mlc):
    """Short name for a Cemu install from its mlc01 path."""
    d = Path(mlc).parent
    if d.name.lower() == "portable":
        d = d.parent
    appdata = os.environ.get("APPDATA")
    if appdata and str(d).lower() == str(Path(appdata) / "Cemu").lower():
        return "Cemu (default install)"
    return str(d)


def detect_game_dirs(cemu_dirs=()):
    """MH3U titles installed into a Cemu mlc01 (US/EU/JP); when there is
    none, the game a Cha-Cha plays (unpacked only)."""
    found = []
    for mlc in cemu_mlc_dirs(cemu_dirs):
        for tid in TITLE_REGIONS:
            c = mlc / "usr" / "title" / "00050000" / tid / "content"
            if (c / "nativeCafe" / "arc" / "quest").is_dir():
                found.append(c)
    if not found:
        for d in chacha_data_dirs(cemu_dirs):
            found += [c for c in chacha_game_contents(d) if c not in found]
    return found


def cemu_save_dirs(cemu_dirs=(), game_dirs=()):
    """[(install label, region, user folder)] for every save folder holding
    event quest packs (quest1..quest4)."""
    out = []
    for mlc in cemu_mlc_dirs(cemu_dirs, game_dirs):
        for tid, region in TITLE_REGIONS.items():
            base = mlc / "usr" / "save" / "00050000" / tid / "user"
            if base.is_dir():
                out += [(install_label(mlc), region.upper(), d)
                        for d in sorted(base.iterdir())
                        if d.is_dir() and (d / "quest1").exists()]
    for data in chacha_data_dirs(cemu_dirs):         # Cha-Cha: US code, US saves
        base = data / "save"
        if base.is_dir():
            out += [(f"Cha-Cha ({data})", "US", d) for d in sorted(base.iterdir())
                    if d.is_dir() and (d / "quest1").exists()]
    return out


# ------------------------------------------------------------------ config

class Config:
    def __init__(self, path):
        self.path = Path(path)
        self.game_dirs = []
        self.region = None
        self.workspace = None
        self.cemu_dirs = []      # extra (portable) Cemu folders for save packs
        if self.path.exists():
            try:
                j = json.loads(self.path.read_text(encoding="utf8"))
            except (OSError, ValueError):
                j = {}
            self.game_dirs = [Path(p) for p in j.get("game_dirs", [])]
            self.region = j.get("region")
            self.workspace = j.get("workspace")
            self.cemu_dirs = [Path(p) for p in j.get("cemu_dirs", [])]

    def save(self):
        self.path.write_text(json.dumps({
            "game_dirs": [str(p) for p in self.game_dirs],
            "region": self.region,
            "workspace": self.workspace,
            "cemu_dirs": [str(p) for p in self.cemu_dirs],
        }, indent=2), encoding="utf8")


# ----------------------------------------------------------------- project

def _sha1(b):
    return hashlib.sha1(b).hexdigest()


class Project:
    def __init__(self, game_dirs, region, workspace, chacha_mods=()):
        if not game_dirs:
            raise ProjectError("no game folder configured")
        self.game_dirs = [Path(g) for g in game_dirs]
        self.region = region
        self.set_chacha_mods(chacha_mods)
        self.root = Path(workspace) / region
        self._arcs = {}          # pack -> mt_arc.Arc (pristine)

    # paths
    def game_arc(self, game_dir, pack):
        return (Path(game_dir) / "nativeCafe" / "arc" / "quest" / self.region
                / f"{pack}.arc")

    def pristine_path(self, pack):
        return self.root / "original" / f"{pack}.arc"

    def edits_dir(self, pack):
        return self.root / "edits" / pack

    def build_path(self, pack):
        return self.root / "build" / f"{pack}.arc"

    # pristine
    def ensure_pristine(self, pack):
        """Copy the game's untouched arc into the workspace (once). Prefers
        <pack>.arc.orig (left by an earlier install) over the live file.
        If the live arc was already modded, its changed quests are adopted
        as edits so nothing installed earlier is lost."""
        dst = self.pristine_path(pack)
        if dst.exists():
            return dst
        src = live = None
        for g in self.game_dirs:
            arc = self.game_arc(g, pack)
            orig = arc.with_suffix(".arc.orig")
            if orig.exists():
                src, live = orig, arc
                break
            if arc.exists() and src is None:
                src = arc
        if src is None:
            raise ProjectError(
                f"{pack}.arc not found under nativeCafe/arc/quest/{self.region} "
                f"in any game folder")
        mt_arc.read(src)          # validate before adopting it
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if live is not None and live.exists():
            self._adopt(pack, live)
        return dst

    def _adopt(self, pack, arc_path):
        try:
            modded = mt_arc.read(arc_path)
        except mt_arc.ArcError:
            return 0
        base = self.arc(pack)
        n = 0
        for e in modded.entries:
            i = base.find(e.path)
            if (e.type_hash == QUEST_TYPE and i is not None
                    and base.entries[i].data != e.data):
                self._edit_file(pack, e.leaf).parent.mkdir(parents=True,
                                                            exist_ok=True)
                self._edit_file(pack, e.leaf).write_bytes(e.data)
                n += 1
        return n

    def arc(self, pack):
        if pack not in self._arcs:
            self._arcs[pack] = mt_arc.read(self.ensure_pristine(pack))
        return self._arcs[pack]

    # quests
    def _edit_file(self, pack, leaf):
        return self.edits_dir(pack) / f"{leaf}.quest"

    def quest_entries(self, pack):
        """[(entry_leaf, entry_index)] for every quest record in the arc."""
        return sorted(((e.leaf, i) for i, e in enumerate(self.arc(pack).entries)
                       if e.type_hash == QUEST_TYPE))

    def pristine_data(self, pack, leaf):
        for e in self.arc(pack).entries:
            if e.leaf == leaf and e.type_hash == QUEST_TYPE:
                return e.data
        raise ProjectError(f"{leaf} not in {pack}")

    def load(self, pack, leaf):
        f = self._edit_file(pack, leaf)
        return f.read_bytes() if f.exists() else self.pristine_data(pack, leaf)

    def is_modified(self, pack, leaf):
        return self._edit_file(pack, leaf).exists()

    def modified(self, pack):
        d = self.edits_dir(pack)
        return sorted(f.stem for f in d.glob("*.quest")) if d.is_dir() else []

    def save(self, pack, leaf, data):
        Quest(data)               # must still parse
        f = self._edit_file(pack, leaf)
        if bytes(data) == self.pristine_data(pack, leaf):
            if f.exists():
                f.unlink()
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(bytes(data))

    def revert(self, pack, leaf):
        f = self._edit_file(pack, leaf)
        if f.exists():
            f.unlink()

    def find_leaf(self, pack, quest_no):
        leaf = f"q_{quest_no:05d}"
        if any(lf == leaf for lf, _ in self.quest_entries(pack)):
            return leaf
        return None

    # build / install
    def build(self, pack):
        base = self.arc(pack)
        out = mt_arc.Arc(base.version)
        for e in base.entries:
            f = self._edit_file(pack, e.leaf)
            data = (f.read_bytes() if e.type_hash == QUEST_TYPE and f.exists()
                    else e.data)
            out.entries.append(mt_arc.Entry(e.path, e.type_hash, e.flag, data))
        raw = mt_arc.build(out)
        check = mt_arc.parse(raw)     # re-read: every quest must parse
        for e in check.entries:
            if e.type_hash == QUEST_TYPE:
                Quest(e.data)
        p = self.build_path(pack)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        self._sig_path(pack).write_text(json.dumps(self.edits_signature(pack)))
        return p

    def _sig_path(self, pack):
        return self.build_path(pack).with_suffix(".edits.json")

    def edits_signature(self, pack):
        d = self.edits_dir(pack)
        if not d.is_dir():
            return {}
        return {f.stem: _sha1(f.read_bytes()) for f in sorted(d.glob("*.quest"))}

    def pack_status(self, pack):
        """'clean' (no edits, game has the original), 'installed' (game has
        exactly the current edits) or 'pending' (install needed)."""
        states = [s for _, s in self.install_state(pack)]
        edits = self.edits_signature(pack)
        if not edits:
            return "clean" if all(s == "original" for s in states) else "pending"
        try:
            built = json.loads(self._sig_path(pack).read_text())
        except (OSError, ValueError):
            built = None
        if built == edits and states and all(s == "this build" for s in states):
            return "installed"
        return "pending"

    def set_chacha_mods(self, chacha_mods):
        """The Cha-Cha data/mods/content folders to install into (Cha-Cha
        plays the US and the European game, not the Japanese one)."""
        self.chacha_mods = ([Path(m) for m in chacha_mods]
                            if self.region in ("us", "eu") else [])

    def chacha_targets(self, pack):
        """Where Cha-Cha reads this arc from in place of the game's (written
        on install, deleted on restore). Cha-Cha runs the US code for the US
        and the European game alike, so it always reads quest/us."""
        return [Path(m) / "nativeCafe" / "arc" / "quest" / "us" / f"{pack}.arc"
                for m in self.chacha_mods]

    def chacha_bytes(self, data):
        """An arc of this project as Cha-Cha reads it. The European arcs hold
        the same quests as the US ones under quest\\eu\\ entry names; Cha-Cha
        looks them up as quest\\us\\, so an EU build gets its names moved
        (same length, in the 80-byte entries after the 12-byte header)."""
        if self.region == "us":
            return data
        b = bytearray(data)
        old, new = b"quest\\eu\\", b"quest\\us\\"
        for i in range(int.from_bytes(b[6:8], "big")):
            o = 12 + i * 80
            if b[o:o + len(old)] == old:
                b[o:o + len(new)] = new
        return bytes(b)

    def install_targets(self, pack):
        return [self.game_arc(g, pack) for g in self.game_dirs
                if self.game_arc(g, pack).exists()] + self.chacha_targets(pack)

    def install(self, pack):
        p = self.build(pack)
        done = []
        chacha = set(self.chacha_targets(pack))
        for target in self.install_targets(pack):
            if target in chacha:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self.chacha_bytes(p.read_bytes()))
                done.append(target)
                continue
            backup = target.with_suffix(".arc.orig")
            if not backup.exists():
                shutil.copy2(target, backup)
            shutil.copy2(p, target)
            done.append(target)
        if len(done) == len(chacha):
            raise ProjectError(f"no {pack}.arc found in the game folders")
        return done

    def restore(self, pack):
        done = []
        chacha = set(self.chacha_targets(pack))
        for target in self.install_targets(pack):
            if target in chacha:
                if target.exists():
                    target.unlink()
                    done.append(target)
                continue
            backup = target.with_suffix(".arc.orig")
            if backup.exists():
                shutil.copy2(backup, target)
                done.append(target)
        return done

    def install_state(self, pack):
        """[(target, 'original' | 'this build' | 'modded')]"""
        pristine = _sha1(self.ensure_pristine(pack).read_bytes())
        raw = (self.build_path(pack).read_bytes()
               if self.build_path(pack).exists() else None)
        built = _sha1(raw) if raw is not None else None
        chacha = set(self.chacha_targets(pack))
        chacha_built = _sha1(self.chacha_bytes(raw)) if raw is not None else None
        out = []
        for t in self.install_targets(pack):
            if not t.exists():                  # a Cha-Cha target: nothing laid over the game
                out.append((t, "original"))
                continue
            h = _sha1(t.read_bytes())
            mine = chacha_built if t in chacha else built
            out.append((t, "original" if h == pristine else
                        "this build" if h == mine else "modded"))
        return out
