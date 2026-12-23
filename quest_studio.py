#!/usr/bin/env python3
"""MH3U Quest Studio — quest editor for Monster Hunter 3 Ultimate (Wii U).

* Base Game tab: the 412 village/port quests inside quest00/quest01.arc.
  Edits are kept in ./workspace and installed into your game folder
  (the original file is backed up as .arc.orig), and for Cha-Cha into its
  data/mods/content folder.
* DLC / Event tab: event quest packs (quest1..quest4 in the Cemu or
  Cha-Cha save folder) and loose .quest files. The game lists event quests
  from quest1 and quest3 only, read from slot 1 up to the pack's number of
  quests.

Run:  python quest_studio.py
"""
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from questlib import __version__                       # noqa: E402
from questlib import art                               # noqa: E402
from questlib import gamedata as GD                    # noqa: E402
from questlib import jp_events as JE                 # noqa: E402
from questlib import lang                             # noqa: E402
from questlib import project as P                      # noqa: E402
from questlib.dlc_pack import DlcPack, QuestFile, PackError  # noqa: E402
from questlib.lang import LANGUAGES, T                 # noqa: E402
from questlib.quest_format import (Quest, QuestFormatError,  # noqa: E402
                                   has_arena_block)
from questlib.theme import apply_dark_theme, TK_DARK, MUTED, OK_FG, ERR_FG, ACCENT  # noqa: E402
from questlib.widgets import QuestEditor               # noqa: E402

CONFIG = HERE / "studio_config.json"
DEFAULT_WORKSPACE = HERE / "workspace"
PACK_LABELS = {"quest00": "quest00 (412 quests)",
               "quest01": "quest01 (1 quest)"}


def quest_row_text(q):
    mons = ", ".join(f"{GD.mon_name(m['Type'])}" + (f" x{m['Num']}"
                                                   if m["Num"] > 1 else "")
                     for m in q.monsters if m["Type"])
    return mons or "—"


LIST_ICON_PX = 28


def quest_icon(q):
    """The first monster's icon for the quest list (a quest scroll when the
    quest has no monsters), or '' when the game's pictures aren't found."""
    em = next((m["Type"] for m in q.monsters if m["Type"] and m["Num"]), None)
    icon = (art.ART.monster_icon(em, LIST_ICON_PX) if em
            else art.ART.sheet_icon(art.SCROLL_CELL, LIST_ICON_PX))
    return icon or ""


def stars_text(n):
    return "★" * max(0, min(n, 10))


def donor_candidates(project, pack, em_id, quest_map):
    """Monster blocks from the base-game quests, best matches first."""
    if project is None:
        return []
    out = []
    for leaf, _ in project.quest_entries(pack):
        try:
            q = Quest(project.pristine_data(pack, leaf))
        except QuestFormatError:
            continue
        for slot, m in enumerate(q.monsters):
            if not m["Type"] or (em_id and m["Type"] != em_id):
                continue
            same_map = q.get("map") == quest_map
            label = (T("{0} {1:<22} #{2:05d} {3}★ {4:<18} rows {5}/{6}/{7}  "
                       "{8}",
                       '*' if same_map else ' ', GD.mon_name(m['Type']), q.get('quest_no'), q.get('star'), GD.map_name(q.get('map')), m['Nando_hp'], m['Nando_at'], m['Nando_etc'], GD.quest_name(q)))
            out.append((not same_map, q.get("star"), label, m))
    out.sort(key=lambda t: (t[0], t[1]))
    return [(label, m) for _, _, label, m in out]


def arena_quests(project):
    """The base game's Grudge Match / Challenge quests: [(Quest, bytes)]."""
    if project is None:
        return []
    out = []
    for leaf, _ in project.quest_entries("quest00"):
        data = project.pristine_data("quest00", leaf)
        try:
            q = Quest(data)
        except QuestFormatError:
            continue
        if GD.arena_kind(q.get("quest_no")) and q.arena_sets:
            out.append((q, data))
    return out


def arena_set_candidates(project):
    """Every gear set of the base game's arena quests, for 'Copy set'."""
    out = []
    for q, _ in arena_quests(project):
        for i, g in enumerate(q.arena_sets):
            if g["equip"][0][1]:
                out.append((T("#{0:05d} set {1}  {2:<44} {3}", q.get('quest_no'), i + 1, GD.arena_set_summary(g), GD.quest_name(q)), g))
    return out


# ================================================================== setup

class SetupDialog(tk.Toplevel):
    """Pick the game folder(s) Cemu loads and the quest region."""

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.title(T("Quest Studio — game folder"))
        self.configure(bg=TK_DARK["bg"])
        self.geometry("760x420")
        self.transient(parent)
        self.grab_set()
        self.cfg = cfg
        self.ok = False
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, wraplength=730, justify="left", text=(
            T("Choose the MH3U game folder that Cemu actually runs. For games "
            "installed into Cemu that is mlc01\\usr\\title\\00050000\\<id>"
            "\\content. If you also keep a loose copy of the game, add both: "
            "installs go to every folder listed here. Cha-Cha gets "
            "the quests in its data\\mods\\content folder as well (the "
            "Cha-Cha rows)."))).pack(anchor="w")
        self.lb = tk.Listbox(frm, height=6, **TK_DARK)
        self.lb.pack(fill="x", pady=8)
        for p in cfg.game_dirs:
            self.lb.insert("end", str(p))
        bf = ttk.Frame(frm)
        bf.pack(fill="x")
        ttk.Button(bf, text=T("Add folder…"), command=self._browse).pack(
            side="left")
        ttk.Button(bf, text=T("Remove"), command=self._remove).pack(
            side="left", padx=4)
        self.det = P.detect_game_dirs(cfg.cemu_dirs)
        if self.det:
            ttk.Button(bf, text=T("Add detected install"),
                       command=self._add_detected).pack(side="left", padx=4)
        ttk.Button(bf, text=T("Add Cha-Cha folder…"),
                   command=self._add_chacha).pack(side="left", padx=4)
        rf = ttk.Frame(frm)
        rf.pack(fill="x", pady=(12, 0))
        ttk.Label(rf, text=T("Quest region:")).pack(side="left")
        self.region = tk.StringVar(value=cfg.region or "")
        self.region_cb = ttk.Combobox(rf, textvariable=self.region, width=6,
                                      state="readonly")
        self.region_cb.pack(side="left", padx=6)
        self.region_cb.bind("<<ComboboxSelected>>", lambda e: self._refresh())
        ttk.Label(rf, foreground=MUTED, text=(
            T("us = North America, eu = Europe, jp = Japan (picked from the "
            "game's title id)."))).pack(side="left")
        self.info = ttk.Label(frm, foreground=MUTED, wraplength=730,
                              justify="left")
        self.info.pack(anchor="w", pady=8)
        self.chacha_info = ttk.Label(frm, foreground=MUTED, wraplength=730,
                                     justify="left")
        self.chacha_info.pack(anchor="w")
        ob = ttk.Frame(frm)
        ob.pack(fill="x", side="bottom")
        ttk.Button(ob, text=T("Cancel"), command=self.destroy).pack(side="right")
        ttk.Button(ob, text=T("OK"), command=self._ok).pack(side="right", padx=4)
        if not cfg.game_dirs and self.det:
            self._add_detected()
        self._refresh()

    CHACHA_ROW = "Cha-Cha: "      # list rows for Cha-Cha installs (not game folders)

    def _paths(self):
        return [Path(self.lb.get(i)) for i in range(self.lb.size())
                if not self.lb.get(i).startswith(self.CHACHA_ROW)]

    def _chacha_rows(self):
        """{row text: the folder in the config it came from, or None when it
        was found by itself (a running Cha-Cha, %APPDATA%\\Cha-Cha)}."""
        added, jp = {}, self.region.get() == "jp"
        for d in self.cfg.cemu_dirs:
            data = P.chacha_data_of_dir(d, jp)
            if data is not None:
                added.setdefault(str(data.resolve()).lower(), d)
        rows = {}
        for data in P.chacha_data_dirs(self.cfg.cemu_dirs, jp):
            src = added.get(str(data.resolve()).lower())
            rows[f"{self.CHACHA_ROW}{data / 'mods' / 'content'}"
                 + ("" if src else T("   (found by itself)"))] = src
        return rows

    def _add(self, path):
        c = P.content_dir(path)
        if c is None:
            messagebox.showerror(
                T("Not a game folder"), T("{0}\n\nhas no "
                                       "content\\nativeCafe\\arc\\quest folder. "
                                       "Pick the game's folder (the one with "
                                       "code, content and meta inside) or its "
                                       "content folder.",
                                       path),
                parent=self)
            return
        if str(c).lower() not in (str(p).lower() for p in self._paths()):
            self.lb.insert("end", str(c))
        self._refresh()

    def _browse(self):
        d = filedialog.askdirectory(parent=self, title=T("MH3U game folder"))
        if d:
            self._add(d)

    def _add_detected(self):
        for d in self.det:
            self._add(d)

    def _add_chacha(self):
        d = filedialog.askdirectory(parent=self, title=T("Cha-Cha folder (the "
                                    "one with Cha-Cha.exe or Cha-Cha-JP.exe "
                                    "in it)"))
        if not d:
            return
        jp = self.region.get() == "jp"
        if P.chacha_data_of_dir(d, jp) is None:
            other = P.chacha_data_of_dir(d, not jp) is not None
            messagebox.showerror(T("Not a Cha-Cha folder") if not other
                                 else T("The other Cha-Cha"), f"{d}\n\n" + (
                T("is the Cha-Cha for the {0}, not for the game picked here.", T('US and EU games') if jp else T('Japanese game')) if other else
                T("has no Cha-Cha data folder. Start that Cha-Cha once, then try "
                "again.")), parent=self)
            return
        if str(Path(d)).lower() not in (str(p).lower() for p in self.cfg.cemu_dirs):
            self.cfg.cemu_dirs.append(Path(d))
            self.cfg.save()
        self._refresh()

    def _remove(self):
        s = self.lb.curselection()
        if not s:
            return
        row = self.lb.get(s[0])
        if row.startswith(self.CHACHA_ROW):
            src = self._chacha_rows().get(row)
            if src is None:
                messagebox.showinfo(
                    T("Found by itself"), T("Quest Studio finds this Cha-Cha by "
                    "itself (it is running, or it keeps its data in "
                    "%APPDATA%\\Cha-Cha), so it can't be removed here."),
                    parent=self)
                return
            self.cfg.cemu_dirs = [d for d in self.cfg.cemu_dirs if d != src]
            self.cfg.save()
        else:
            self.lb.delete(s[0])
        self._refresh()

    def _refresh(self):
        paths = self._paths()
        regions = sorted({r for p in paths for r in P.regions_in(p)})
        self.region_cb.config(values=regions)
        if paths and self.region.get() not in regions:
            self.region.set(P.default_region(paths[0]) or "")
        lines = []
        for p in paths:
            tid = P.title_id_of(p)
            lines.append(T("{0}\n    title {1}, quest regions: {2}", p, tid or '?', ', '.join(P.regions_in(p)) or T('none')))
        self.info.config(text="\n".join(lines))
        for i in reversed(range(self.lb.size())):          # Cha-Cha rows: as found now
            if self.lb.get(i).startswith(self.CHACHA_ROW):
                self.lb.delete(i)
        rows = self._chacha_rows()
        for row in rows:
            self.lb.insert("end", row)
        if rows:
            text = ""
        else:
            text = (T("Cha-Cha: none found. Start Cha-Cha, or use Add Cha-Cha folder…, "
                    "to install your quests for it too."))
        self.chacha_info.config(text=text)

    def _ok(self):
        paths = self._paths()
        if not paths:
            messagebox.showerror(T("No folder"), T("Add the game folder first."),
                                 parent=self)
            return
        if not self.region.get():
            messagebox.showerror(T("No region"), T("Pick the quest region."),
                                 parent=self)
            return
        self.cfg.game_dirs = paths
        self.cfg.region = self.region.get()
        self.cfg.save()
        self.ok = True
        self.destroy()


# ============================================================== base tab

class BaseTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=6)
        self.app = app
        self.project = None
        self.pack_name = "quest00"
        self.leaf = None

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Label(bar, text=T("Search:")).pack(side="left")
        self.search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search, width=26).pack(side="left",
                                                                padx=4)
        self.search.trace_add("write", lambda *a: self.refresh_list())
        self.only_mod = tk.BooleanVar()
        ttk.Checkbutton(bar, text=T("Edited only"), variable=self.only_mod,
                        command=self.refresh_list).pack(side="left", padx=8)
        ttk.Button(bar, text=T("Restore original game files"),
                   command=self.restore).pack(side="right", padx=2)
        ttk.Button(bar, text=T("Install into game"),
                   command=self.install).pack(side="right", padx=2)
        self.state_lbl = ttk.Label(bar, text="", foreground=MUTED)
        self.state_lbl.pack(side="right", padx=10)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)
        lf = ttk.Frame(paned)
        # where the quest shows up in the game, and its rank
        self.group = tk.StringVar(value="All")
        self.rank = tk.StringVar(value="any")
        filt = ttk.Frame(lf)
        filt.pack(side="top", fill="x", pady=(0, 2))
        self.group_btns = {}
        for g in ("All", *GD.QUEST_GROUPS):
            b = ttk.Radiobutton(filt, text=T(g), value=g, variable=self.group,
                                style="Toolbutton", command=self.refresh_list)
            b.pack(side="left", padx=(0, 2))
            self.group_btns[g] = b
        ranks = ttk.Frame(lf)
        ranks.pack(side="top", fill="x", pady=(0, 6))
        ttk.Label(ranks, text=T("Rank:"), foreground=MUTED).pack(side="left",
                                                             padx=(2, 6))
        for v, t in (("any", T("Any")), ("0", T("Low")), ("1", T("High")), ("2", "G")):
            ttk.Radiobutton(ranks, text=t, value=v, variable=self.rank,
                            style="Toolbutton", command=self.refresh_list
                            ).pack(side="left", padx=(0, 2))
        self.sort_col, self.sort_rev = "no", False
        cols = ("no", "star", "map", "name", "mons")
        self.tree = ttk.Treeview(lf, columns=cols, show="tree headings",
                                 selectmode="browse", style="Quests.Treeview")
        self.tree.column("#0", width=44, stretch=False)    # monster icon
        self.col_titles = {"no": T("No."), "star": T("Stars"), "map": T("Map"),
                           "name": T("Name"), "mons": T("Monsters")}
        for c, w in (("no", 52), ("star", 70), ("map", 110), ("name", 210),
                     ("mons", 160)):
            self.tree.heading(c, text=self.col_titles[c],
                              command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width=w, stretch=(c in ("name", "mons")))
        vsb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("mod", foreground=ACCENT)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._selected())
        paned.add(lf, weight=2)

        self.editor = QuestEditor(
            paned, on_save=self._save, on_revert=self._revert,
            donors=lambda em, m: donor_candidates(self.project, "quest00",
                                                  em, m),
            revert_label=T("Revert to original"),
            arena_donors=lambda: arena_set_candidates(self.project))
        paned.add(self.editor, weight=3)

    # project
    def set_project(self, project):
        self.project = project
        self.leaf = None
        self.refresh_list()
        self.update_state()

    def _sort_by(self, col):
        """Click a column title to sort by it; click again to reverse."""
        if self.sort_col == col:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_col, self.sort_rev = col, False
        self.refresh_list(keep=(self.tree.selection() or [None])[0])

    def refresh_list(self, keep=None):
        self.tree.delete(*self.tree.get_children())
        for c, t in self.col_titles.items():
            arrow = (" ▼" if self.sort_rev else " ▲") if c == self.sort_col else ""
            self.tree.heading(c, text=t + arrow)
        if not self.project:
            return
        pat = self.search.get().strip().lower()
        group, rank = self.group.get(), self.rank.get()
        counts = dict.fromkeys(("All", *GD.QUEST_GROUPS), 0)
        rows = []
        for pack in self.project.packs:
            try:
                entries = self.project.quest_entries(pack)
            except (P.ProjectError, OSError) as e:
                self.app.status(str(e), error=True)
                continue
            mods = set(self.project.modified(pack))
            for leaf, _ in entries:
                if self.only_mod.get() and leaf not in mods:
                    continue
                try:
                    q = Quest(self.project.load(pack, leaf))
                except QuestFormatError:
                    continue
                name = GD.quest_name(q)
                mons = quest_row_text(q)
                if pat and not any(pat in s.lower() for s in
                                   (name, q.get_string("name"), mons,
                                    leaf)):
                    continue
                no = q.get("quest_no")
                g = GD.quest_group(no)
                if rank != "any" and GD.quest_rank(no) != int(rank):
                    continue
                counts["All"] += 1
                counts[g] = counts.get(g, 0) + 1
                if group != "All" and g != group:
                    continue
                vals = (leaf[2:] + (" *" if leaf in mods else ""),
                        stars_text(q.get("star")),
                        GD.map_name(q.get("map")), name, mons)
                key = {"no": no, "star": q.get("star"), "map": vals[2],
                       "name": name.lower(), "mons": mons.lower()}
                rows.append((key[self.sort_col], no, f"{pack}/{leaf}",
                             ("mod",) if leaf in mods else (), q, vals))
        rows.sort(key=lambda r: (r[0], r[1]), reverse=self.sort_rev)
        for _, _, iid, tags, q, vals in rows:
            self.tree.insert("", "end", iid=iid, tags=tags,
                             image=quest_icon(q), values=vals)
        for g, b in self.group_btns.items():
            b.config(text=f"{T(g)}  {counts.get(g, 0)}")
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)
            self.tree.see(keep)

    def refresh_chacha(self):
        """Cha-Cha installs found now (one started after Quest Studio counts)."""
        if self.project:
            self.project.set_chacha_mods(P.chacha_mods_dirs(
                self.app.cfg.cemu_dirs, self.project.region))

    def update_state(self):
        if not self.project:
            self.state_lbl.config(text="")
            return
        self.refresh_chacha()
        n = sum(len(self.project.modified(p)) for p in self.project.packs)
        try:
            states = {self.project.pack_status(p)
                      for p in self.project.packs}
        except (P.ProjectError, OSError):
            states = {"pending"}
        if states == {"clean"}:
            txt, col = T("No edits"), MUTED
        elif "pending" not in states:
            txt, col = T("{0} edited quest(s) — installed", n), OK_FG
        else:
            txt, col = (T("{0} edited quest(s) — not installed yet", n) if n else
                        T("Game files differ from the original — click "
                        "Install to restore"), ERR_FG)
        self.state_lbl.config(text=txt, foreground=col)

    # editor
    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        pack, leaf = sel[0].split("/")
        if (pack, leaf) == (self.pack_name, self.leaf):
            return
        if not self.app.confirm_discard(self.editor):
            prev = f"{self.pack_name}/{self.leaf}"
            if self.tree.exists(prev):
                self.tree.selection_set(prev)
            return
        self.pack_name, self.leaf = pack, leaf
        data = self.project.load(pack, leaf)
        q = Quest(data)
        mod = self.project.is_modified(pack, leaf)
        self.editor.load(
            data, f"#{q.get('quest_no'):05d}  {GD.quest_name(q)}",
            T("{0}.arc · {1} · {2}", pack, leaf, GD.map_name(q.get('map')))
            + (T("  ·  edited") if mod else T("  ·  original")))

    def _save(self, data):
        try:
            self.project.save(self.pack_name, self.leaf, data)
        except (QuestFormatError, OSError) as e:
            messagebox.showerror(T("Save failed"), str(e))
            return False
        self.refresh_list(keep=f"{self.pack_name}/{self.leaf}")
        self.update_state()
        self.app.status(T("Saved {0} to the workspace. Click 'Install into "
                          "game' to use it.",
                          self.leaf))
        return True

    def _revert(self):
        if not self.leaf:
            return
        if not messagebox.askyesno(
                T("Revert"), T("Throw away all edits to {0} and go back to the "
                            "game's original?",
                            self.leaf)):
            return
        self.project.revert(self.pack_name, self.leaf)
        data = self.project.load(self.pack_name, self.leaf)
        q = Quest(data)
        self.editor.load(data, f"#{q.get('quest_no'):05d}  "
                               f"{GD.quest_name(q)}",
                         T("{0}.arc · {1}  ·  original", self.pack_name, self.leaf))
        self.refresh_list(keep=f"{self.pack_name}/{self.leaf}")
        self.update_state()
        self.app.status(T("{0} reverted (install again to apply)", self.leaf))

    # install
    def install(self):
        if not self.project:
            return
        if self.editor.dirty() and messagebox.askyesno(
                T("Unsaved changes"), T("Save the current quest first?")):
            self.editor.save()
        self.refresh_chacha()
        targets = []
        for p in self.project.packs:
            targets += [str(t) for t in self.project.install_targets(p)]
        if not messagebox.askyesno(
                T("Install into game"),
                T("Write the edited quest files into:\n\n") + "\n".join(targets)
                + T("\n\nThe originals are kept as .arc.orig the first time. "
                  "Close the game first, or restart it afterwards.")):
            return
        done = []
        try:
            for p in self.project.packs:
                if self.project.modified(p):
                    done += self.project.install(p)
                else:
                    done += self.project.restore(p)   # no edits: original
        except (P.ProjectError, OSError) as e:
            messagebox.showerror(T("Install failed"), str(e))
            return
        self.update_state()
        self.app.status(T("Installed into {0} file(s). Restart MH3U.", len(done)))
        messagebox.showinfo(T("Installed"), T("Done. Start (or restart) MH3U to "
                                         "see your quests."))

    def restore(self):
        if not self.project:
            return
        if not messagebox.askyesno(
                T("Restore original game files"),
                T("Put the game's original quest files back? Your edits stay "
                "in the workspace and can be installed again later.")):
            return
        self.refresh_chacha()
        done = []
        for p in self.project.packs:
            done += self.project.restore(p)
        self.update_state()
        self.app.status(T("Restored {0} original file(s).", len(done)))


# =============================================================== dlc tab

class NewQuestDialog(tk.Toplevel):
    """Pick the event quest to copy, the new quest number and a name.
    result = (template bytes, quest_no, name) or None. jp = for the Japanese
    game: numbers from jp_events.BLOCKS, default_no and slot unused."""

    def __init__(self, parent, templates, default_no, used, slot,
                 pack_name="", jp=False):
        super().__init__(parent)
        self.title(T("New event quest"))
        self.configure(bg=TK_DARK["bg"])
        self.geometry("720x480")
        self.transient(parent)
        self.grab_set()
        self.result = None
        self.templates, self.used = templates, used
        self.pack_name, self.jp = pack_name, jp
        self.event_no = default_no
        self.arena_no = next((n for n in GD.CHALLENGE_LISTED
                              if n not in used), None)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, wraplength=690, justify="left", foreground=MUTED, text=(
            T("The new quest starts as a copy of the event quest you pick, which "
            "can be one of the game's own. Its number sets the rank the game "
            "lists it under. Edit it afterwards like any other quest.")
            if jp else
            T("The new quest goes into empty slot {0}. It starts as a copy "
              "of the quest you pick (event quests carry data that most "
              "base-game quests don't, so the template has to be an event "
              "quest or one of the base game's arena quests). Copy a Grudge "
              "Match or Challenge quest to make an arena quest with gear "
              "sets (Arena tab): it must go in the {1} pack with a number "
              "from 61000–61009, the only Challenge Quests the game lists. "
              "Edit it afterwards like any other quest.",
              slot + 1, GD.CHALLENGE_PACK))).pack(
            anchor="w")
        self.lb = tk.Listbox(frm, **TK_DARK)
        self.lb.pack(fill="both", expand=True, pady=8)
        for label, _ in templates:
            self.lb.insert("end", label)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._picked())
        g = ttk.Frame(frm)
        g.pack(fill="x")
        ttk.Label(g, text=T("Quest number")).grid(row=0, column=0, sticky="w")
        self.no = tk.StringVar(value=str(default_no))
        ttk.Entry(g, textvariable=self.no, width=8).grid(row=0, column=1,
                                                        sticky="w", padx=6)
        ttk.Label(g, foreground=MUTED, text=", ".join(
            f"{a}–{b} {r}" for a, b, r in JE.BLOCKS) if jp else
                  T("unique; event quests use "
                  "20100–20399, Challenge Quests 61000–61009")).grid(
            row=0, column=2, sticky="w")
        ttk.Label(g, text=T("Name")).grid(row=1, column=0, sticky="w", pady=4)
        self.name = tk.StringVar()
        ttk.Entry(g, textvariable=self.name, width=50).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=6)
        bf = ttk.Frame(frm)
        bf.pack(fill="x", pady=(8, 0))
        ttk.Button(bf, text=T("Cancel"), command=self.destroy).pack(side="right")
        ttk.Button(bf, text=T("Create"), command=self._ok).pack(side="right",
                                                             padx=4)
        if templates:
            self.lb.selection_set(0)
            self._picked()

    def _picked(self):
        s = self.lb.curselection()
        if s:
            q = Quest(self.templates[s[0]][1])
            self.name.set(T("[NEW] {0}", q.get_string('name')))
            if self.jp:
                block = JE.BLOCKS[GD.quest_rank(q.get("quest_no")) or 0]
                self.no.set(str(JE.free_number(self.used, block) or ""))
            elif not GD.arena_kind(q.get("quest_no")):
                self.no.set(str(self.event_no))
            else:
                self.no.set(str(self.arena_no) if self.arena_no else "")

    def _ok(self):
        s = self.lb.curselection()
        if not s:
            messagebox.showerror(T("Pick one"), T("Pick a quest to copy."),
                                 parent=self)
            return
        try:
            no = int(self.no.get())
        except ValueError:
            no = -1
        if not 1 <= no <= 65535:
            messagebox.showerror(T("Quest number"), T("Quest number must be "
                                 "1–65535."), parent=self)
            return
        if no in self.used:
            messagebox.showerror(T("Quest number"), T("#{0} is already used in these packs or "
                                                   "the base game.",
                                                   no), parent=self)
            return
        if self.jp:
            if JE.rank_block(no) is None:
                messagebox.showerror(
                    T("Quest number"), T("Use a number in ") + ", ".join(
                        f"{a}–{b} ({r})" for a, b, r in JE.BLOCKS) + ".",
                    parent=self)
                return
            self.result = (self.templates[s[0]][1], no, self.name.get().strip())
            self.destroy()
            return
        tq = Quest(self.templates[s[0]][1])
        warn = None
        arena = GD.arena_kind(tq.get("quest_no"))
        if arena and no not in GD.CHALLENGE_LISTED:
            warn = (T("The game lists only Challenge Quests 61000–61009, so "
                      "#{0} won't show up at the Arena Clerk.",
                      no)
                    + ("" if self.arena_no else T(" All ten numbers are already "
                       "used in these packs: edit or delete one of those "
                       "Challenge quests instead.")))
        elif GD.pack_problem(no, self.pack_name):
            why = GD.pack_problem(no, self.pack_name)[0]
            warn = f"{why[0].upper()}{why[1:]}."
        elif tq.em_set_count and not has_arena_block(no):
            warn = (T("The game reads this quest's placed small monsters "
                      "only for numbers 20100–20399 and 60000–69999; #{0} "
                      "will skip them.",
                      no))
        if warn and not messagebox.askyesno(T("Quest number"), warn +
                                            T("\n\nUse it anyway?"),
                                            icon="warning", parent=self):
            return
        self.result = (self.templates[s[0]][1], no, self.name.get().strip())
        self.destroy()



class DlcTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=6)
        self.app = app
        self.pack = None
        self.slot = None

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text=T("Open pack…"), command=self.open_pack).pack(
            side="left", padx=2)
        ttk.Button(bar, text=T("Open .quest file…"),
                   command=self.open_single).pack(side="left", padx=2)
        self.quick = ttk.Menubutton(bar, text=T("Save packs"))
        self.quick.pack(side="left", padx=8)
        self.quick_menu = tk.Menu(self.quick, tearoff=False,
                                  bg=TK_DARK["bg"], fg=TK_DARK["fg"],
                                  postcommand=self._fill_quick)
        self.quick["menu"] = self.quick_menu
        ttk.Button(bar, text=T("Restore pack backup"),
                   command=self.restore_backup).pack(side="right", padx=2)
        ttk.Button(bar, text=T("Export quest…"),
                   command=self.export_quest).pack(side="right", padx=2)
        self.move_btn = ttk.Menubutton(bar, text=T("Move to"))
        self.move_btn.pack(side="right", padx=2)
        self.move_menu = tk.Menu(self.move_btn, tearoff=False,
                                 bg=TK_DARK["bg"], fg=TK_DARK["fg"],
                                 postcommand=self._fill_move)
        self.move_btn["menu"] = self.move_menu
        ttk.Button(bar, text=T("Delete quest"),
                   command=self.delete_quest).pack(side="right", padx=2)
        ttk.Button(bar, text=T("New quest…"),
                   command=self.new_quest).pack(side="right", padx=2)
        self.file_lbl = ttk.Label(bar, text=T("No pack open"), foreground=MUTED)
        self.file_lbl.pack(side="left", padx=12)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)
        lf = ttk.Frame(paned)
        note = ttk.Label(lf, foreground=MUTED, justify="left", wraplength=380,
                         text=T("Event quest packs live in the save folder (Cemu's or "
                              "Cha-Cha's) as "
                              "quest1..quest4. The game's Event Quests list "
                              "reads quest1, quest2 and quest3 when the game "
                              "starts, and quest4 holds the Arena's Challenge "
                              "Quests. The game reads as "
                              "many slots from the top as a pack has quests, "
                              "so keep them together from slot 1 (Delete "
                              "quest moves the later ones up). Saving writes "
                              "the pack straight away (a .BACKUP copy is made "
                              "the first time). Close the game before saving. "
                              "The Japanese game doesn't read these packs: its "
                              "own event quests are on the Base Game tab, and new "
                              "ones of yours are at the end of the Save packs "
                              "menu."))
        note.pack(side="bottom", fill="x", pady=4)
        note.bind("<Configure>", lambda e: note.config(
            wraplength=max(200, e.width - 6)))
        cols = ("slot", "no", "name", "mons")
        self.tree = ttk.Treeview(lf, columns=cols, show="tree headings",
                                 selectmode="browse", style="Quests.Treeview")
        self.tree.column("#0", width=44, stretch=False)    # monster icon
        for c, w, t in (("slot", 56, T("Slot")), ("no", 55, T("No.")),
                        ("name", 200, T("Name")), ("mons", 170, T("Monsters"))):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, stretch=(c in ("name", "mons")))
        vsb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._selected())
        self.tree.tag_configure("unseen", foreground=ERR_FG)
        self.unseen = {}            # slot -> why the game won't list it
        self.gap_slots = set()      # filled slots the game doesn't reach
        self.export_dir = None      # last folder a quest was exported to
        paned.add(lf, weight=2)
        self.editor = QuestEditor(
            paned, on_save=self._save, on_revert=self._revert,
            donors=lambda em, m: donor_candidates(self.app.project, "quest00",
                                                  em, m),
            revert_label=T("Undo unsaved changes"),
            arena_donors=lambda: arena_set_candidates(self.app.project))
        paned.add(self.editor, weight=3)

    def _save_dirs(self):
        cfg = self.app.cfg
        return P.cemu_save_dirs(cfg.cemu_dirs, cfg.game_dirs)

    def _fill_quick(self):
        """Rebuilt each time the menu opens, so a Cemu (or Cha-Cha) started after Quest
        Studio (e.g. a portable copy) shows up too."""
        m = self.quick_menu
        m.delete(0, "end")
        found = self._save_dirs()
        last = None
        for label, region, d in found:
            if label != last:
                if last is not None:
                    m.add_separator()
                m.add_command(label=label, state="disabled")
                last = label
            for n in GD.SAVE_PACKS:
                if (d / n).exists():
                    m.add_command(
                        label=T("    {0} save {1}  ›  {2}   ", region, d.name, n)
                              + (T("(the Japanese game doesn't read it)")
                                 if region == "JP" else
                                 f"({GD.PACK_ROLES[n]})"),
                        command=lambda p=d / n: self._open(DlcPack, p))
        if self.app.project and self.app.project.region == "jp":
            if found:
                m.add_separator()
            m.add_command(label=T("Event quests of my own for the Japanese game"),
                          state="disabled")
            own = P.jp_event_dirs(self.app.cfg.cemu_dirs)
            for label, d in own:
                m.add_command(label=T("    {0}   (my event quests)", label),
                              command=lambda d=d: self._open(JE.EventFolder, d))
            if not own:
                m.add_command(label=T("    (needs Cha-Cha for the Japanese game, or a "
                              "Cemu with MH3U Revival's Event Quest Fix pack)"),
                              state="disabled")
        else:
            if not found:
                m.add_command(label=T("(no Cemu or Cha-Cha save folder found)"),
                              state="disabled")
            if any("jp" in P.regions_in(g) for g in self.app.cfg.game_dirs) \
                    or P.jp_event_dirs(self.app.cfg.cemu_dirs):
                m.add_separator()
                m.add_command(label=T("Event quests for the Japanese game: pick the "
                              "quest region jp first (Game folder…)"),
                              state="disabled")
        m.add_separator()
        m.add_command(label=T("Add a Cemu or Cha-Cha folder…"), command=self._add_cemu)

    def _add_cemu(self):
        d = filedialog.askdirectory(title=T("Cemu or Cha-Cha folder (the one "
                                          "with Cemu.exe or Cha-Cha.exe in it)"))
        if not d:
            return
        if P.mlc_of_cemu_dir(d) is None and P.chacha_data_of_dir(d) is None:
            messagebox.showerror(T("Not a Cemu or Cha-Cha folder"), T("{0}\n\nhas no mlc01 folder (looked in "
                                                                   "mlc01 and portable\\mlc01) and no "
                                                                   "Cha-Cha data folder. Start that Cemu or "
                                                                   "Cha-Cha once, then try again.",
                                                                   d))
            return
        cfg = self.app.cfg
        if str(Path(d)).lower() not in (str(p).lower() for p in cfg.cemu_dirs):
            cfg.cemu_dirs.append(Path(d))
            cfg.save()
        self.app.status(T("Added {0}; its save packs are now in the 'Save "
                          "packs' menu.",
                          d))

    def open_pack(self):
        dirs = self._save_dirs()
        path = filedialog.askopenfilename(
            title=T("Open quest pack (quest1..quest4)"),
            initialdir=str(dirs[0][2]) if dirs else None)
        if path:
            self._open(DlcPack, path)

    def open_single(self):
        path = filedialog.askopenfilename(
            title=T("Open .quest file"),
            filetypes=[(T("Quest files"), "*.quest"), (T("All files"), "*.*")])
        if path:
            self._open(QuestFile, path)

    def _open(self, cls, path, check=True):
        """Open a pack or .quest file. `check` offers to close gaps and says
        which quests won't show (off when reopening after our own change)."""
        if not self.app.confirm_discard(self.editor):
            return
        try:
            pack = cls(path)
            quests = pack.quests()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror(T("Can't open"), f"{path}\n\n{e}")
            return
        note = None
        if isinstance(pack, JE.EventFolder) and pack.missing():
            note = (T("Put {0} of your event quests back into the game's "
                      "folder (MH3U Revival's launcher up to v1.0.2 removes "
                      "them)",
                      len(pack.missing())))
            try:
                pack.save()
            except OSError as e:
                messagebox.showerror(T("Save failed"), str(e))
                note = None
        offered_fix = False          # True when the player kept a copy unfixed
        if check and isinstance(pack, DlcPack) and pack.copied_from():
            offered_fix = not self._offer_fix_copy(pack, quests)
        if check and isinstance(pack, DlcPack) and self._offer_close_gaps(
                pack, quests):
            quests = pack.quests()
        self.pack = pack
        self.slot = None
        self.editor.clear()
        self.file_lbl.config(text=str(path), foreground=TK_DARK["fg"])
        self.tree.delete(*self.tree.get_children())
        for i, q in quests:
            self.tree.insert("", "end", iid=str(i), image=quest_icon(q), values=(
                i + 1, q.get("quest_no"), GD.quest_name(q),
                quest_row_text(q)))
        self._mark_unseen(quests)
        n = len(self.unseen)
        self.app.status(T("Opened {0}: {1} quest(s)", Path(path).name, len(quests))
                        + (T("; {0} won't show up in the game (shown in red)", n)
                           if n else ""), error=bool(n))
        if isinstance(pack, JE.EventFolder):
            self.app.status(note or T("Your event quests for the Japanese "
                                      "game: {0}. New quest… adds one.",
                                      len(quests)))
        elif not quests:
            if not offered_fix:
                messagebox.showinfo(T("Empty"), T("This pack has no quests in it."))
        elif check and not offered_fix:
            self._explain_unseen(quests)

    def _offer_fix_copy(self, pack, quests):
        """The pack is a renamed copy of another (its header still names that
        file), so the game skips it. Offer to give it its own name hash."""
        name, src = pack.path.name, pack.copied_from()
        mine = {q.get("quest_no") for _, q in quests}
        dupes = {}
        for n in GD.EVENT_PACKS:
            p = pack.path.with_name(n)
            if p == pack.path or not p.exists():
                continue
            try:
                other = DlcPack(p)
                if other.copied_from():
                    continue
                same = sorted(mine & {q.get("quest_no") for _, q in
                                      other.quests()})
            except (PackError, QuestFormatError, OSError):
                continue
            if same:
                dupes[n] = same
        text = (GD.copy_problem(name, src)
                + (T(": none of its {0} quest(s) show up.", len(quests))
                   if quests else ".")
                + T("\n\nFix the header so the game reads {0}?", name))
        if dupes:
            text += (T("\n\nCareful: ") + "; ".join(
                T("{0} of its quest numbers are also in {1}", len(v), n)
                for n, v in dupes.items())
                + T(". The game may list those twice. To keep only one "
                  "copy, answer No and delete or move quests first, or fix "
                  "it and then delete the duplicates here."))
        if not messagebox.askyesno(T("Pack is a renamed copy"), text,
                                   icon="warning"):
            return False
        pack.fix_name_hash()
        try:
            pack.save()
        except OSError as e:
            messagebox.showerror(T("Save failed"), str(e))
            pack.data = bytearray(pack.path.read_bytes())
            return False
        self.app.status(T("Fixed the header of {0}; the game reads it now "
                          "(restart the game to see it)",
                          name))
        return True

    def _gap_text(self, no):
        return (T("#{0} sits after an empty slot, and the game stops "
                  "reading {1} before it gets there, so it won't show up; "
                  "reopen the pack to close the gap",
                  no, self.pack.path.name))

    def _gaps_matter(self, pack):
        """The Challenge list (quest4) wasn't tested with gaps, and the game
        skips a renamed copy whole."""
        return (pack.path.name.lower() != GD.CHALLENGE_PACK
                and not pack.copied_from())

    def _offer_close_gaps(self, pack, quests):
        """Ask to move the quests up when the game won't reach some of them.
        True when the pack was closed up and saved."""
        cut = pack.unread_slots() if self._gaps_matter(pack) else []
        if not cut:
            return False
        by_slot = dict(quests)
        lines = "\n".join(T("   slot {0}:  #{1}  {2}", i + 1, by_slot[i].get('quest_no'), GD.quest_name(by_slot[i])) for i in cut)
        if not messagebox.askyesno(
                T("Gap in the pack"),
                T("{0} has an empty slot before some of its quests. The "
                  "game reads only as many slots from the top as the pack "
                  "has quests, so it won't list:\n\n{1}\n\nMove the quests up "
                  "to close the gap? Each quest stays exactly as it is; "
                  "only the slots change.",
                  pack.path.name, lines), icon="warning"):
            return False
        moved = pack.close_gaps()
        try:
            pack.save()
        except OSError as e:
            messagebox.showerror(T("Save failed"), str(e))
            pack.data = bytearray(pack.path.read_bytes())
            return False
        self.app.status(T("Moved {0} quest(s) up in {1}", len(moved), pack.path.name))
        return True

    def _mark_unseen(self, quests):
        """Work out which quests the game won't list and colour their rows."""
        self.unseen, self.gap_slots = {}, set()
        if isinstance(self.pack, DlcPack):
            name = self.pack.path.name
            src = self.pack.copied_from()
            for i, q in quests:
                why = ([GD.copy_problem(name, src)] if src else
                       GD.pack_problem(q.get("quest_no"), name))
                if why:
                    self.unseen[i] = why[0]
            if self._gaps_matter(self.pack):
                by_slot = dict(quests)
                for i in self.pack.unread_slots():
                    if i not in self.unseen:
                        self.gap_slots.add(i)
                        self.unseen[i] = self._gap_text(
                            by_slot[i].get("quest_no"))
        for iid in self.tree.get_children():
            self.tree.item(iid, tags=("unseen",) if int(iid) in self.unseen
                           else ())

    def _explain_unseen(self, quests):
        """After opening: say which quests won't show (gaps were already
        offered, so only the pack problems)."""
        rows = [(i, q) for i, q in quests
                if i in self.unseen and i not in self.gap_slots]
        if not rows:
            return
        name = self.pack.path.name
        text = T("These quests in {0} won't show up in the game:\n\n", name) \
               + "\n".join(T("• slot {0}: {1}", i + 1, self.unseen[i])
                           for i, _ in rows[:10]) \
               + ("\n• …" if len(rows) > 10 else "")
        messagebox.showinfo(
            T("Quests the game won't list"), text + T("\n\nSelect one and pick "
            "a pack under Move to: quest1, quest2 or quest3 for event "
            "quests, quest4 for Challenge Quests 61000–61009."))

    def _selected(self):
        sel = self.tree.selection()
        if not sel or not self.pack:
            return
        i = int(sel[0])
        if i == self.slot:
            return
        if not self.app.confirm_discard(self.editor):
            if self.slot is not None and self.tree.exists(str(self.slot)):
                self.tree.selection_set(str(self.slot))
            return
        self.slot = i
        self._load_slot()

    def _load_slot(self):
        data = self.pack.record(self.slot)
        q = Quest(data)
        self.editor.load(
            data, f"#{q.get('quest_no'):05d}  {GD.quest_name(q)}",
            T("{0} · slot {1} · {2} · {3}", self.pack.path.name, self.slot + 1, self.pack.file_name(self.slot), GD.map_name(q.get('map')))
            + (T(" · won't show up in the game") if self.slot in self.unseen
               else ""),
            pack=self.pack.path.name,
            slot_problems=[self.unseen[self.slot]]
            if self.slot in self.gap_slots or (
                isinstance(self.pack, DlcPack) and self.pack.copied_from())
            else ())

    def _save(self, data):
        try:
            self.pack.set_record(self.slot, data)
            dst = self.pack.save()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror(T("Save failed"), str(e))
            return False
        q = Quest(data)
        self.tree.item(str(self.slot), values=(
            self.slot + 1, q.get("quest_no"), GD.quest_name(q),
            quest_row_text(q)))
        self._mark_unseen(self.pack.quests())      # the number may have changed
        if isinstance(self.pack, JE.EventFolder):
            self.app.status(T("Saved #{0} into {1}. Restart the game to see "
                              "it.",
                              q.get('quest_no'), dst))
        else:
            self.app.status(T("Saved {0} (backup: {1}.BACKUP)", dst, dst.name))
        return True

    def _revert(self):
        if self.pack is not None and self.slot is not None:
            self._load_slot()

    def _sibling_packs(self):
        """The open pack plus quest1..quest4 next to it: [(name, DlcPack)]."""
        out = [(self.pack.path.name, self.pack)]
        for n in GD.SAVE_PACKS:
            p = self.pack.path.with_name(n)
            if p != self.pack.path and p.exists():
                try:
                    out.append((n, DlcPack(p)))
                except (PackError, OSError):
                    pass
        return out

    def _new_jp_quest(self):
        """New quest… for the Japanese game: templates are its own event quests
        and the player's."""
        if not self.app.confirm_discard(self.editor):
            return
        pr = self.app.project
        used, templates = set(self.pack.others()), []
        for i, q in self.pack.quests():
            used.add(q.get("quest_no"))
            templates.append((T("#{0:05d}  {1}  (my quest, {2})", q.get('quest_no'), GD.quest_name(q), GD.map_name(q.get('map'))),
                              self.pack.record(i)))
        for leaf, _ in (pr.quest_entries("quest00")
                        if pr and pr.region == "jp" else ()):
            data = pr.pristine_data("quest00", leaf)
            q = Quest(data)
            used.add(q.get("quest_no"))
            if GD.quest_group(q.get("quest_no")) == "Event":
                templates.append((f"#{q.get('quest_no'):05d}  "
                                  f"{GD.quest_name(q)}  ("
                                  f"{GD.map_name(q.get('map'))})", data))
        if not templates:
            messagebox.showinfo(T("New quest"), T("A new event quest starts as a copy "
                                "of one of the Japanese game's. Pick that game "
                                "under Game folder… first."))
            return
        dlg = NewQuestDialog(self, templates, 0, used, 0, jp=True)
        self.wait_window(dlg)
        if not dlg.result:
            return
        data, quest_no, title = dlg.result
        try:
            q = Quest(data)
            if title:
                q.set_string("name", title)
            self.pack.create_quest(q.to_bytes(), quest_no)
            self.pack.save()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror(T("Create failed"), str(e))
            return
        self._open(JE.EventFolder, self.pack.path, check=False)
        iid = next((str(i) for i, q in self.pack.quests()
                    if q.get("quest_no") == quest_no), None)
        if iid:
            self.tree.selection_set(iid)
            self.tree.see(iid)
        self.app.status(T("Created #{0}. Edit it, then Save quest. The game "
                          "lists it the next time it starts.",
                          quest_no))

    def new_quest(self):
        if isinstance(self.pack, JE.EventFolder):
            self._new_jp_quest()
            return
        if not isinstance(self.pack, DlcPack):
            messagebox.showinfo(T("New quest"), T("Open a quest pack (quest1, "
                                             "quest2 or quest3) first."))
            return
        src = self.pack.copied_from()
        if src:
            name = self.pack.path.name
            messagebox.showinfo(T("New quest"), T("{0}. A quest made there won't show up. "
                                               "Open {1} again and let Quest Studio fix "
                                               "its header, or use another pack.",
                                               GD.copy_problem(name, src), name))
            return
        empty = self.pack.empty_slots()
        if not empty:
            messagebox.showinfo(T("Pack full"), T("{0} has no empty slot. Delete a quest "
                                               "first, or use another event pack: the "
                                               "game lists quest1, quest2 and quest3.",
                                               self.pack.path.name))
            return
        if not self.app.confirm_discard(self.editor):
            return
        templates, used = [], set()
        for name, p in self._sibling_packs():
            for i, q in p.quests():
                used.add(q.get("quest_no"))
                templates.append((T("#{0:05d}  {1}  ({2} slot {3}, {4})", q.get('quest_no'), GD.quest_name(q), name, i + 1, GD.map_name(q.get('map'))),
                                  p.record(i)))
        # the base game's own arena quests are templates only: their numbers
        # stay free, since the Challenge list shows only what quest4 holds
        for q, data in arena_quests(self.app.project):
            if q.japanese:          # the packs are the US/EU games'
                continue
            templates.append((T("#{0:05d}  {1}  (base game arena quest, {2})", q.get('quest_no'), GD.quest_name(q), GD.map_name(q.get('map'))), data))
        if not templates:
            messagebox.showinfo(T("New quest"), T("A new event quest starts as a "
                                "copy of an existing one, and there are none "
                                "in this save folder."))
            return
        events = [n for n in used if 20000 <= n < 30000]
        dlg = NewQuestDialog(self, templates, (max(events) + 1) if events
                             else 20325, used, empty[0], self.pack.path.name)
        self.wait_window(dlg)
        if not dlg.result:
            return
        data, quest_no, title = dlg.result
        slot = empty[0]
        try:
            q = Quest(data)
            if title:
                q.set_string("name", title)
            self.pack.create_quest(slot, q.to_bytes(), quest_no)
            self.pack.save()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror(T("Create failed"), str(e))
            return
        self._open(DlcPack, self.pack.path, check=False)
        self.tree.selection_set(str(slot))
        self.tree.see(str(slot))
        self.app.status(T("Created #{0} in slot {1} of {2}. Edit it, then "
                          "Save quest.",
                          quest_no, slot + 1, self.pack.path.name))

    def _delete_jp_quest(self):
        q = Quest(self.pack.record(self.slot))
        no = q.get("quest_no")
        if not messagebox.askyesno(
                T("Delete quest"), T("Remove #{0} {1!r}?\n\nIt is kept as "
                                  "q_{2:05d}.quest.BACKUP in\n{3}",
                                  no, GD.quest_name(q), no, self.pack.path),
                icon="warning"):
            return
        self.pack.delete_quest(self.slot)
        try:
            self.pack.save()
        except OSError as e:
            messagebox.showerror(T("Save failed"), str(e))
            return
        self.editor.clear()
        self._open(JE.EventFolder, self.pack.path, check=False)
        self.app.status(T("Deleted #{0}", no))

    def delete_quest(self):
        if isinstance(self.pack, JE.EventFolder) and self.slot is not None:
            self._delete_jp_quest()
            return
        if not isinstance(self.pack, DlcPack) or self.slot is None:
            return
        q = Quest(self.pack.record(self.slot))
        if not messagebox.askyesno(
                T("Delete quest"), T("Remove #{0} {1!r} from slot {2}?\n\nThe "
                                  "quests after it move up a slot, so the "
                                  "game keeps reading them. The pack's "
                                  ".BACKUP (made on the first save) keeps "
                                  "the old version.",
                                  q.get('quest_no'), GD.quest_name(q), self.slot + 1), icon="warning"):
            return
        self.pack.clear_slot(self.slot)
        moved = self.pack.close_gaps()
        try:
            self.pack.save()
        except OSError as e:
            messagebox.showerror(T("Save failed"), str(e))
            return
        self.editor.clear()       # nothing loaded any more: no discard prompt
        self._open(DlcPack, self.pack.path, check=False)
        self.app.status(T("Quest deleted") + (T("; {0} quest(s) after it moved up a slot", len(moved)) if moved else ""))

    def _fill_move(self):
        """The other quest packs next to the open one, for Move to."""
        m = self.move_menu
        m.delete(0, "end")
        if not isinstance(self.pack, DlcPack) or self.slot is None:
            m.add_command(label=T("(select a quest in a quest pack first)"),
                          state="disabled")
            return
        here = self.pack.path.name.lower()
        for n in GD.SAVE_PACKS:
            p = self.pack.path.with_name(n)
            if n != here and p.exists():
                m.add_command(label=f"{n}   ({GD.PACK_ROLES[n]})",
                              command=lambda p=p: self.move_quest(p))
        if m.index("end") is None:
            m.add_command(label=T("(no other quest pack next to this one)"),
                          state="disabled")

    def move_quest(self, target):
        """Move the selected quest, unchanged, to the first free slot of
        another pack, and close the gap it leaves."""
        if not isinstance(self.pack, DlcPack) or self.slot is None:
            return
        if not self.app.confirm_discard(self.editor):
            return
        try:
            dst = DlcPack(target)
            dst_quests = dst.quests()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror(T("Can't open"), f"{target}\n\n{e}")
            return
        q = Quest(self.pack.record(self.slot))
        no = q.get("quest_no")
        if any(x.get("quest_no") == no for _, x in dst_quests):
            messagebox.showerror(T("Move to"), T("{0} already has a quest #{1}. Delete or "
                                              "renumber one of them first.",
                                              dst.path.name, no))
            return
        if not dst.empty_slots():
            messagebox.showerror(T("Pack full"), T("{0} has no empty slot (a pack holds 20 "
                                                "quests).",
                                                dst.path.name))
            return
        src = dst.copied_from()
        if src and not messagebox.askyesno(
                T("Move to"), T("{0}. #{1} won't show up there. Open {2} to "
                             "fix its header.\n\nMove it anyway?",
                             GD.copy_problem(dst.path.name, src), no, dst.path.name), icon="warning"):
            return
        for n in GD.EVENT_PACKS:            # the same number in another one
            p = self.pack.path.with_name(n)
            if n == dst.path.name.lower() or p == self.pack.path \
                    or not p.exists():
                continue
            try:
                other = DlcPack(p)
                if other.copied_from():     # the game skips it anyway
                    continue
                twin = next((i for i, x in other.quests()
                             if x.get("quest_no") == no), None)
            except (PackError, QuestFormatError, OSError):
                continue
            if twin is None:
                continue
            same = other.record(twin) == self.pack.record(self.slot)
            if not messagebox.askyesno(
                    T("Move to"), T("{0} already has #{1}", n, no)
                    + (T(", exactly this quest, so this copy can simply be "
                       "deleted.") if same else
                       T(", a different quest with the same number. Give one "
                       "of them another number first (Settings tab, "
                       "Advanced)."))
                    + T("\n\nMove it anyway?"), icon="warning"):
                return
        why = GD.pack_problem(no, dst.path.name)
        if why and not messagebox.askyesno(
                T("Move to"), T("{0}{1}.\n\nMove it anyway?", why[0][0].upper(), why[0][1:]), icon="warning"):
            return
        try:
            dst.close_gaps()
            slot = dst.put_slot(self.pack.slot_bytes(self.slot))
            dst.save()
        except (PackError, OSError) as e:
            messagebox.showerror(T("Move failed"), str(e))
            return
        self.pack.clear_slot(self.slot)
        self.pack.close_gaps()
        try:
            self.pack.save()
        except OSError as e:
            messagebox.showerror(T("Save failed"), T("#{0} is now in {1}, but {2} couldn't be "
                                                  "saved, so it's in both:\n\n{3}",
                                                  no, dst.path.name, self.pack.path.name, e))
        self.editor.clear()
        self._open(DlcPack, self.pack.path, check=False)
        self.app.status(T("Moved #{0} to {1}, slot {2}. The game picks it "
                          "up the next time it starts.",
                          no, dst.path.name, slot + 1))

    def _default_export_dir(self):
        if self.export_dir and self.export_dir.is_dir():
            return self.export_dir
        desk = Path.home() / "Desktop"
        return desk if desk.is_dir() else Path.home()

    def export_quest(self):
        """Save the selected quest as a loose q_NNNNN.quest file (the bare
        record), the file event quest makers send in."""
        if self.pack is None or self.slot is None:
            messagebox.showinfo(T("Export quest"), T("Select a quest first."))
            return
        if not self.app.confirm_discard(self.editor):
            return
        q = Quest(self.pack.record(self.slot))
        no = q.get("quest_no")
        if GD.community_block(no) is None:
            blocks = ", ".join(f"{lo}–{hi} {rank}"
                               for lo, hi, rank in GD.COMMUNITY_BLOCKS)
            messagebox.showwarning(
                T("Export quest"), T("#{0} isn't in the number blocks for "
                                  "community event quests: {1}. The number "
                                  "sets the rank the game lists it under. "
                                  "You can still export it, and whoever "
                                  "publishes it can give it a free number "
                                  "in the right block.",
                                  no, blocks))
        path = filedialog.asksaveasfilename(
            title=T("Export quest"), initialdir=str(self._default_export_dir()),
            initialfile=f"q_{no:05d}.quest", defaultextension=".quest",
            filetypes=[(T("Quest files"), "*.quest"), (T("All files"), "*.*")])
        if not path:
            return
        rec = self.pack.export_record(self.slot)
        try:
            Path(path).write_bytes(rec)
        except OSError as e:
            messagebox.showerror(T("Export failed"), str(e))
            return
        self.export_dir = Path(path).parent
        self.app.status(T("Exported #{0} to {1} ({2} bytes)", no, path, len(rec)))

    def restore_backup(self):
        if not self.pack:
            return
        if isinstance(self.pack, JE.EventFolder):
            messagebox.showinfo(T("Restore backup"), T("Deleted quests are kept as .BACKUP "
                                                    "files in\n{0}\n\nRemove that ending from "
                                                    "the file name to get one back.",
                                                    self.pack.path))
            return
        bak = self.pack.path.with_name(self.pack.path.name + ".BACKUP")
        if not bak.exists():
            messagebox.showinfo(T("No backup"), T("No {0} yet (one is made the first time "
                                               "you save).",
                                               bak.name))
            return
        if messagebox.askyesno(T("Restore backup"), T("Replace {0}\nwith {1}?", self.pack.path, bak.name)):
            self.pack.path.write_bytes(bak.read_bytes())
            self._open(type(self.pack), self.pack.path)


# ==================================================================== app

class App:
    def __init__(self, root):
        self.root = root
        root.title(f"MH3U Quest Studio {__version__}")
        # roomy on big screens (the Monsters tab shows the map beside the
        # cards), never bigger than the screen
        root.geometry(f"{min(1560, root.winfo_screenwidth() - 80)}x"
                      f"{min(940, root.winfo_screenheight() - 100)}")
        root.minsize(1000, 600)    # narrower clips the editor tabs
        apply_dark_theme(root)
        self.cfg = P.Config(CONFIG)
        self.project = None

        top = ttk.Frame(root, padding=(8, 6))
        top.pack(fill="x")
        self.game_lbl = ttk.Label(top, text="", foreground=MUTED)
        self.game_lbl.pack(side="left")
        ttk.Button(top, text=T("Game folder…"), command=self.setup).pack(
            side="right")
        names = dict(LANGUAGES)
        self.lang_var = tk.StringVar(value=names[lang.CODE])
        cb = ttk.Combobox(top, textvariable=self.lang_var, width=9,
                          values=list(names.values()), state="readonly")
        cb.pack(side="right", padx=(4, 12))
        cb.bind("<<ComboboxSelected>>", lambda e: self._pick_language())
        ttk.Label(top, text=T("Language:")).pack(side="right")
        if lang.CODE != "en":
            ttk.Label(top, foreground=MUTED, text=T("Translations other than "
                      "English may be inaccurate.")).pack(side="right", padx=12)

        nb = ttk.Notebook(root)
        self.base = BaseTab(nb, self)
        self.dlc = DlcTab(nb, self)
        nb.add(self.base, text=T("  Base Game Quests  "))
        nb.add(self.dlc, text=T("  DLC / Event Quests  "))

        self.status_var = tk.StringVar(value=T("Ready"))
        self.status_lbl = ttk.Label(root, textvariable=self.status_var,
                                    anchor="w", padding=(8, 3))
        # the bottom line first: in a small window the tabs shrink, not it
        self.status_lbl.pack(fill="x", side="bottom")
        nb.pack(fill="both", expand=True, padx=6)

        root.bind_all("<Control-s>", lambda e: self._ctrl_s(nb))
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(50, self.start)

    def _pick_language(self):
        """The texts are built when the program starts, so it starts again."""
        code = {n: c for c, n in LANGUAGES}[self.lang_var.get()]
        if code == lang.CODE:
            return
        for ed in (self.base.editor, self.dlc.editor):
            if not self.confirm_discard(ed):
                self.lang_var.set(dict(LANGUAGES)[lang.CODE])
                return
        self.cfg.language = code
        self.cfg.save()
        self._restart()

    def _restart(self):
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())],
                         cwd=str(Path(__file__).resolve().parent))
        self.root.destroy()

    def _ctrl_s(self, nb):
        tab = nb.nametowidget(nb.select())
        tab.editor.save()

    def status(self, msg, error=False):
        self.status_var.set(msg)
        self.status_lbl.config(foreground=ERR_FG if error else TK_DARK["fg"])

    def confirm_discard(self, editor):
        if not editor.dirty():
            return True
        ans = messagebox.askyesnocancel(
            T("Unsaved changes"), T("Save changes to the current quest first?"))
        if ans is None:
            return False
        if ans:
            editor.save()
            return not editor.dirty()
        return True

    def start(self):
        if not self.cfg.game_dirs or not all(
                P.content_dir(p) for p in self.cfg.game_dirs):
            self.setup(first=True)
        else:
            self.open_project()

    def setup(self, first=False):
        dlg = SetupDialog(self.root, self.cfg)
        self.root.wait_window(dlg)
        if dlg.ok:
            self.open_project()
        elif first and not self.project:
            self.status(T("No game folder set — the DLC tab still works. "
                        "Click 'Game folder…' to edit base-game quests."),
                        error=True)

    def _fix_region(self):
        """Up to 1.4 a Japanese game was opened as US or EU, whose quest files
        it carries but never reads. Such a setting moves to jp."""
        regions = {r for g in self.cfg.game_dirs for r in P.regions_in(g)}
        if regions != {"jp"} or self.cfg.region == "jp":
            return
        old, self.cfg.region = self.cfg.region, "jp"
        self.cfg.save()
        if old:
            messagebox.showinfo(
                T("Japanese game"), T("This is the Japanese game. Quest Studio "
                                   "used to edit its {0} quest files, which "
                                   "that game never reads, so those edits "
                                   "never showed up. It now opens the "
                                   "quests the game really uses. The old "
                                   "edits are still in the workspace "
                                   "folder, under {1}.",
                                   old.upper(), old))

    def open_project(self):
        self._fix_region()
        GD.use_region(self.cfg.region)
        GD.use_english([])
        ws = Path(self.cfg.workspace) if self.cfg.workspace else DEFAULT_WORKSPACE
        try:
            self.project = P.Project(self.cfg.game_dirs, self.cfg.region, ws,
                                     P.chacha_mods_dirs(self.cfg.cemu_dirs,
                                                        self.cfg.region))
            for p in self.project.packs:
                self.project.ensure_pristine(p)
            GD.use_english(self.project.english_texts())
        except (P.ProjectError, OSError, ValueError) as e:
            self.project = None
            messagebox.showerror(T("Game folder problem"), str(e))
            self.status(str(e), error=True)
            return
        # monster icons and maps come from these game files (decoded once,
        # cached in the workspace)
        art.setup([P.content_dir(p) for p in self.cfg.game_dirs], ws / "art",
                  GD.DATA / "art_layout.json")
        shown = next((g for g in self.cfg.game_dirs       # one this region is in
                      if self.cfg.region in P.regions_in(g)),
                     self.cfg.game_dirs[0])
        self.game_lbl.config(text=T("Game: {0}", shown)
                                  + (f" (+{len(self.cfg.game_dirs) - 1})"
                                     if len(self.cfg.game_dirs) > 1 else "")
                                  + T("   ·   region {0}", self.cfg.region))
        self.base.set_project(self.project)
        adopted = sum(len(self.project.modified(p))
                      for p in self.project.packs)
        self.status(T("Loaded base-game quests ({0})", self.cfg.region)
                    + (T("; {0} edited quest(s) in the workspace", adopted)
                       if adopted else ""))

    def quit(self):
        for ed in (self.base.editor, self.dlc.editor):
            if not self.confirm_discard(ed):
                return
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
