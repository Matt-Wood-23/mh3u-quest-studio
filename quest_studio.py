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
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from questlib import __version__                       # noqa: E402
from questlib import art                               # noqa: E402
from questlib import gamedata as GD                    # noqa: E402
from questlib import project as P                      # noqa: E402
from questlib.dlc_pack import DlcPack, QuestFile, PackError  # noqa: E402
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
            label = (f"{'*' if same_map else ' '} {GD.mon_name(m['Type']):<22} "
                     f"#{q.get('quest_no'):05d} {q.get('star')}★ "
                     f"{GD.map_name(q.get('map')):<18} rows "
                     f"{m['Nando_hp']}/{m['Nando_at']}/{m['Nando_etc']}  "
                     f"{q.get_string('name')}")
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
                out.append((f"#{q.get('quest_no'):05d} set {i + 1}  "
                            f"{GD.arena_set_summary(g):<44} "
                            f"{q.get_string('name')}", g))
    return out


# ================================================================== setup

class SetupDialog(tk.Toplevel):
    """Pick the game folder(s) Cemu loads and the quest region."""

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.title("Quest Studio — game folder")
        self.configure(bg=TK_DARK["bg"])
        self.geometry("760x420")
        self.transient(parent)
        self.grab_set()
        self.cfg = cfg
        self.ok = False
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, wraplength=730, justify="left", text=(
            "Choose the MH3U game folder that Cemu actually runs. For games "
            "installed into Cemu that is mlc01\\usr\\title\\00050000\\<id>"
            "\\content. If you also keep a loose copy of the game, add both: "
            "installs go to every folder listed here. Cha-Cha (US or EU game) gets "
            "the quests in its data\\mods\\content folder as well (the "
            "Cha-Cha rows).")).pack(anchor="w")
        self.lb = tk.Listbox(frm, height=6, **TK_DARK)
        self.lb.pack(fill="x", pady=8)
        for p in cfg.game_dirs:
            self.lb.insert("end", str(p))
        bf = ttk.Frame(frm)
        bf.pack(fill="x")
        ttk.Button(bf, text="Add folder…", command=self._browse).pack(
            side="left")
        ttk.Button(bf, text="Remove", command=self._remove).pack(
            side="left", padx=4)
        self.det = P.detect_game_dirs(cfg.cemu_dirs)
        if self.det:
            ttk.Button(bf, text="Add detected install",
                       command=self._add_detected).pack(side="left", padx=4)
        ttk.Button(bf, text="Add Cha-Cha folder…",
                   command=self._add_chacha).pack(side="left", padx=4)
        rf = ttk.Frame(frm)
        rf.pack(fill="x", pady=(12, 0))
        ttk.Label(rf, text="Quest region:").pack(side="left")
        self.region = tk.StringVar(value=cfg.region or "")
        self.region_cb = ttk.Combobox(rf, textvariable=self.region, width=6,
                                      state="readonly")
        self.region_cb.pack(side="left", padx=6)
        ttk.Label(rf, foreground=MUTED, text=(
            "us = North America, eu = Europe (picked from the game's title "
            "id).")).pack(side="left")
        self.info = ttk.Label(frm, foreground=MUTED, wraplength=730,
                              justify="left")
        self.info.pack(anchor="w", pady=8)
        self.chacha_info = ttk.Label(frm, foreground=MUTED, wraplength=730,
                                     justify="left")
        self.chacha_info.pack(anchor="w")
        ob = ttk.Frame(frm)
        ob.pack(fill="x", side="bottom")
        ttk.Button(ob, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(ob, text="OK", command=self._ok).pack(side="right", padx=4)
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
        added = {}
        for d in self.cfg.cemu_dirs:
            data = P.chacha_data_of_dir(d)
            if data is not None:
                added.setdefault(str(data.resolve()).lower(), d)
        rows = {}
        for data in P.chacha_data_dirs(self.cfg.cemu_dirs):
            src = added.get(str(data.resolve()).lower())
            rows[f"{self.CHACHA_ROW}{data / 'mods' / 'content'}"
                 + ("" if src else "   (found by itself)")] = src
        return rows

    def _add(self, path):
        c = P.content_dir(path)
        if c is None:
            messagebox.showerror(
                "Not a game folder", f"{path}\n\nhas no content\\nativeCafe"
                "\\arc\\quest folder. Pick the game's folder (the one with "
                "code, content and meta inside) or its content folder.",
                parent=self)
            return
        if str(c).lower() not in (str(p).lower() for p in self._paths()):
            self.lb.insert("end", str(c))
        self._refresh()

    def _browse(self):
        d = filedialog.askdirectory(parent=self, title="MH3U game folder")
        if d:
            self._add(d)

    def _add_detected(self):
        for d in self.det:
            self._add(d)

    def _add_chacha(self):
        d = filedialog.askdirectory(parent=self, title="Cha-Cha folder (the "
                                    "one with Cha-Cha.exe in it)")
        if not d:
            return
        if P.chacha_data_of_dir(d) is None:
            messagebox.showerror("Not a Cha-Cha folder", f"{d}\n\nhas no Cha-Cha "
                                 "data folder. Start that Cha-Cha once, then try "
                                 "again.", parent=self)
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
                    "Found by itself", "Quest Studio finds this Cha-Cha by "
                    "itself (it is running, or it keeps its data in "
                    "%APPDATA%\\Cha-Cha), so it can't be removed here.",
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
            lines.append(f"{p}\n    title {tid or '?'}, quest regions: "
                         f"{', '.join(P.regions_in(p)) or 'none'}")
        self.info.config(text="\n".join(lines))
        for i in reversed(range(self.lb.size())):          # Cha-Cha rows: as found now
            if self.lb.get(i).startswith(self.CHACHA_ROW):
                self.lb.delete(i)
        rows = self._chacha_rows()
        for row in rows:
            self.lb.insert("end", row)
        if rows and self.region.get() not in ("us", "eu"):
            text = "Cha-Cha plays the US and EU games only: it gets no quests for this region."
        elif rows:
            text = ""
        else:
            text = ("Cha-Cha: none found. Start Cha-Cha, or use Add Cha-Cha folder…, "
                    "to install your quests for it too.")
        self.chacha_info.config(text=text)

    def _ok(self):
        paths = self._paths()
        if not paths:
            messagebox.showerror("No folder", "Add the game folder first.",
                                 parent=self)
            return
        if not self.region.get():
            messagebox.showerror("No region", "Pick the quest region.",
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
        ttk.Label(bar, text="Search:").pack(side="left")
        self.search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search, width=26).pack(side="left",
                                                                padx=4)
        self.search.trace_add("write", lambda *a: self.refresh_list())
        self.only_mod = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Edited only", variable=self.only_mod,
                        command=self.refresh_list).pack(side="left", padx=8)
        ttk.Button(bar, text="Restore original game files",
                   command=self.restore).pack(side="right", padx=2)
        ttk.Button(bar, text="Install into game",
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
            b = ttk.Radiobutton(filt, text=g, value=g, variable=self.group,
                                style="Toolbutton", command=self.refresh_list)
            b.pack(side="left", padx=(0, 2))
            self.group_btns[g] = b
        ranks = ttk.Frame(lf)
        ranks.pack(side="top", fill="x", pady=(0, 6))
        ttk.Label(ranks, text="Rank:", foreground=MUTED).pack(side="left",
                                                             padx=(2, 6))
        for v, t in (("any", "Any"), ("0", "Low"), ("1", "High"), ("2", "G")):
            ttk.Radiobutton(ranks, text=t, value=v, variable=self.rank,
                            style="Toolbutton", command=self.refresh_list
                            ).pack(side="left", padx=(0, 2))
        self.sort_col, self.sort_rev = "no", False
        cols = ("no", "star", "map", "name", "mons")
        self.tree = ttk.Treeview(lf, columns=cols, show="tree headings",
                                 selectmode="browse", style="Quests.Treeview")
        self.tree.column("#0", width=44, stretch=False)    # monster icon
        self.col_titles = {"no": "No.", "star": "Stars", "map": "Map",
                           "name": "Name", "mons": "Monsters"}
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
            revert_label="Revert to original",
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
        for pack in P.PACKS:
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
                name = q.get_string("name")
                mons = quest_row_text(q)
                if pat and not any(pat in s.lower() for s in
                                   (name, mons, leaf)):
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
            b.config(text=f"{g}  {counts.get(g, 0)}")
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)
            self.tree.see(keep)

    def refresh_chacha(self):
        """Cha-Cha installs found now (one started after Quest Studio counts)."""
        if self.project:
            self.project.set_chacha_mods(P.chacha_mods_dirs(self.app.cfg.cemu_dirs))

    def update_state(self):
        if not self.project:
            self.state_lbl.config(text="")
            return
        self.refresh_chacha()
        n = sum(len(self.project.modified(p)) for p in P.PACKS)
        try:
            states = {self.project.pack_status(p) for p in P.PACKS}
        except (P.ProjectError, OSError):
            states = {"pending"}
        if states == {"clean"}:
            txt, col = "No edits", MUTED
        elif "pending" not in states:
            txt, col = f"{n} edited quest(s) — installed", OK_FG
        else:
            txt, col = (f"{n} edited quest(s) — not installed yet" if n else
                        "Game files differ from the original — click "
                        "Install to restore", ERR_FG)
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
            data, f"#{q.get('quest_no'):05d}  {q.get_string('name')}",
            f"{pack}.arc · {leaf} · {GD.map_name(q.get('map'))}"
            + ("  ·  edited" if mod else "  ·  original"))

    def _save(self, data):
        try:
            self.project.save(self.pack_name, self.leaf, data)
        except (QuestFormatError, OSError) as e:
            messagebox.showerror("Save failed", str(e))
            return False
        self.refresh_list(keep=f"{self.pack_name}/{self.leaf}")
        self.update_state()
        self.app.status(f"Saved {self.leaf} to the workspace. Click "
                        f"'Install into game' to use it.")
        return True

    def _revert(self):
        if not self.leaf:
            return
        if not messagebox.askyesno(
                "Revert", f"Throw away all edits to {self.leaf} and go back "
                f"to the game's original?"):
            return
        self.project.revert(self.pack_name, self.leaf)
        data = self.project.load(self.pack_name, self.leaf)
        q = Quest(data)
        self.editor.load(data, f"#{q.get('quest_no'):05d}  "
                               f"{q.get_string('name')}",
                         f"{self.pack_name}.arc · {self.leaf}  ·  original")
        self.refresh_list(keep=f"{self.pack_name}/{self.leaf}")
        self.update_state()
        self.app.status(f"{self.leaf} reverted (install again to apply)")

    # install
    def install(self):
        if not self.project:
            return
        if self.editor.dirty() and messagebox.askyesno(
                "Unsaved changes", "Save the current quest first?"):
            self.editor.save()
        self.refresh_chacha()
        targets = []
        for p in P.PACKS:
            targets += [str(t) for t in self.project.install_targets(p)]
        if not messagebox.askyesno(
                "Install into game",
                "Write the edited quest files into:\n\n" + "\n".join(targets)
                + "\n\nThe originals are kept as .arc.orig the first time. "
                  "Close the game first, or restart it afterwards."):
            return
        done = []
        try:
            for p in P.PACKS:
                if self.project.modified(p):
                    done += self.project.install(p)
                else:
                    done += self.project.restore(p)   # no edits: original
        except (P.ProjectError, OSError) as e:
            messagebox.showerror("Install failed", str(e))
            return
        self.update_state()
        self.app.status(f"Installed into {len(done)} file(s). Restart MH3U.")
        messagebox.showinfo("Installed", "Done. Start (or restart) MH3U to "
                                         "see your quests.")

    def restore(self):
        if not self.project:
            return
        if not messagebox.askyesno(
                "Restore original game files",
                "Put the game's original quest files back? Your edits stay "
                "in the workspace and can be installed again later."):
            return
        self.refresh_chacha()
        done = []
        for p in P.PACKS:
            done += self.project.restore(p)
        self.update_state()
        self.app.status(f"Restored {len(done)} original file(s).")


# =============================================================== dlc tab

class NewQuestDialog(tk.Toplevel):
    """Pick the event quest to copy, the new quest number and a name.
    result = (template bytes, quest_no, name) or None."""

    def __init__(self, parent, templates, default_no, used, slot,
                 pack_name=""):
        super().__init__(parent)
        self.title("New event quest")
        self.configure(bg=TK_DARK["bg"])
        self.geometry("720x480")
        self.transient(parent)
        self.grab_set()
        self.result = None
        self.templates, self.used = templates, used
        self.pack_name = pack_name
        self.event_no = default_no
        self.arena_no = next((n for n in GD.CHALLENGE_LISTED
                              if n not in used), None)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, wraplength=690, justify="left", foreground=MUTED, text=(
            f"The new quest goes into empty slot {slot + 1}. It starts as a "
            f"copy of the quest you pick (event quests carry data that most "
            f"base-game quests don't, so the template has to be an event "
            f"quest or one of the base game's arena quests). Copy a Grudge "
            f"Match or Challenge quest to make an arena quest with gear sets "
            f"(Arena tab): it must go in the {GD.CHALLENGE_PACK} pack with a "
            f"number from 61000–61009, the only Challenge Quests the game "
            f"lists. Edit it afterwards like any other quest.")).pack(
            anchor="w")
        self.lb = tk.Listbox(frm, **TK_DARK)
        self.lb.pack(fill="both", expand=True, pady=8)
        for label, _ in templates:
            self.lb.insert("end", label)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._picked())
        g = ttk.Frame(frm)
        g.pack(fill="x")
        ttk.Label(g, text="Quest number").grid(row=0, column=0, sticky="w")
        self.no = tk.StringVar(value=str(default_no))
        ttk.Entry(g, textvariable=self.no, width=8).grid(row=0, column=1,
                                                        sticky="w", padx=6)
        ttk.Label(g, foreground=MUTED, text="unique; event quests use "
                  "20100–20399, Challenge Quests 61000–61009").grid(
            row=0, column=2, sticky="w")
        ttk.Label(g, text="Name").grid(row=1, column=0, sticky="w", pady=4)
        self.name = tk.StringVar()
        ttk.Entry(g, textvariable=self.name, width=50).grid(
            row=1, column=1, columnspan=2, sticky="w", padx=6)
        bf = ttk.Frame(frm)
        bf.pack(fill="x", pady=(8, 0))
        ttk.Button(bf, text="Cancel", command=self.destroy).pack(side="right")
        ttk.Button(bf, text="Create", command=self._ok).pack(side="right",
                                                             padx=4)
        if templates:
            self.lb.selection_set(0)
            self._picked()

    def _picked(self):
        s = self.lb.curselection()
        if s:
            q = Quest(self.templates[s[0]][1])
            self.name.set(f"[NEW] {q.get_string('name')}")
            if not GD.arena_kind(q.get("quest_no")):
                self.no.set(str(self.event_no))
            else:
                self.no.set(str(self.arena_no) if self.arena_no else "")

    def _ok(self):
        s = self.lb.curselection()
        if not s:
            messagebox.showerror("Pick one", "Pick a quest to copy.",
                                 parent=self)
            return
        try:
            no = int(self.no.get())
        except ValueError:
            no = -1
        if not 1 <= no <= 65535:
            messagebox.showerror("Quest number", "Quest number must be "
                                 "1–65535.", parent=self)
            return
        if no in self.used:
            messagebox.showerror("Quest number", f"#{no} is already used in "
                                 "these packs or the base game.", parent=self)
            return
        tq = Quest(self.templates[s[0]][1])
        warn = None
        arena = GD.arena_kind(tq.get("quest_no"))
        if arena and no not in GD.CHALLENGE_LISTED:
            warn = (f"The game lists only Challenge Quests 61000–61009, so "
                    f"#{no} won't show up at the Arena Clerk."
                    + ("" if self.arena_no else " All ten numbers are already "
                       "used in these packs: edit or delete one of those "
                       "Challenge quests instead."))
        elif GD.pack_problem(no, self.pack_name):
            why = GD.pack_problem(no, self.pack_name)[0]
            warn = f"{why[0].upper()}{why[1:]}."
        elif tq.em_set_count and not has_arena_block(no):
            warn = (f"The game reads this quest's placed small monsters only "
                    f"for numbers 20100–20399 and 60000–69999; #{no} will "
                    f"skip them.")
        if warn and not messagebox.askyesno("Quest number", warn +
                                            "\n\nUse it anyway?",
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
        ttk.Button(bar, text="Open pack…", command=self.open_pack).pack(
            side="left", padx=2)
        ttk.Button(bar, text="Open .quest file…",
                   command=self.open_single).pack(side="left", padx=2)
        self.quick = ttk.Menubutton(bar, text="Save packs")
        self.quick.pack(side="left", padx=8)
        self.quick_menu = tk.Menu(self.quick, tearoff=False,
                                  bg=TK_DARK["bg"], fg=TK_DARK["fg"],
                                  postcommand=self._fill_quick)
        self.quick["menu"] = self.quick_menu
        ttk.Button(bar, text="Restore pack backup",
                   command=self.restore_backup).pack(side="right", padx=2)
        ttk.Button(bar, text="Export quest…",
                   command=self.export_quest).pack(side="right", padx=2)
        self.move_btn = ttk.Menubutton(bar, text="Move to")
        self.move_btn.pack(side="right", padx=2)
        self.move_menu = tk.Menu(self.move_btn, tearoff=False,
                                 bg=TK_DARK["bg"], fg=TK_DARK["fg"],
                                 postcommand=self._fill_move)
        self.move_btn["menu"] = self.move_menu
        ttk.Button(bar, text="Delete quest",
                   command=self.delete_quest).pack(side="right", padx=2)
        ttk.Button(bar, text="New quest…",
                   command=self.new_quest).pack(side="right", padx=2)
        self.file_lbl = ttk.Label(bar, text="No pack open", foreground=MUTED)
        self.file_lbl.pack(side="left", padx=12)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)
        lf = ttk.Frame(paned)
        note = ttk.Label(lf, foreground=MUTED, justify="left", wraplength=380,
                         text="Event quest packs live in the save folder (Cemu's or "
                              "Cha-Cha's) as "
                              "quest1..quest4. The game's Event Quests list "
                              "reads quest1, quest2 and quest3 when the game "
                              "starts, and quest4 holds the Arena's Challenge "
                              "Quests. The game reads as "
                              "many slots from the top as a pack has quests, "
                              "so keep them together from slot 1 (Delete "
                              "quest moves the later ones up). Saving writes "
                              "the pack straight away (a .BACKUP copy is made "
                              "the first time). Close the game before saving.")
        note.pack(side="bottom", fill="x", pady=4)
        note.bind("<Configure>", lambda e: note.config(
            wraplength=max(200, e.width - 6)))
        cols = ("slot", "no", "name", "mons")
        self.tree = ttk.Treeview(lf, columns=cols, show="tree headings",
                                 selectmode="browse", style="Quests.Treeview")
        self.tree.column("#0", width=44, stretch=False)    # monster icon
        for c, w, t in (("slot", 40, "Slot"), ("no", 55, "No."),
                        ("name", 200, "Name"), ("mons", 170, "Monsters")):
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
            revert_label="Undo unsaved changes",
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
                        label=f"    {region} save {d.name}  ›  {n}   "
                              f"({GD.PACK_ROLES[n]})",
                        command=lambda p=d / n: self._open(DlcPack, p))
        if not found:
            m.add_command(label="(no Cemu or Cha-Cha save folder found)",
                          state="disabled")
        m.add_separator()
        m.add_command(label="Add a Cemu or Cha-Cha folder…", command=self._add_cemu)

    def _add_cemu(self):
        d = filedialog.askdirectory(title="Cemu or Cha-Cha folder (the one "
                                          "with Cemu.exe or Cha-Cha.exe in it)")
        if not d:
            return
        if P.mlc_of_cemu_dir(d) is None and P.chacha_data_of_dir(d) is None:
            messagebox.showerror("Not a Cemu or Cha-Cha folder", f"{d}\n\nhas no "
                                 "mlc01 folder (looked in mlc01 and portable\\mlc01)"
                                 " and no Cha-Cha data folder. Start that Cemu or "
                                 "Cha-Cha once, then try again.")
            return
        cfg = self.app.cfg
        if str(Path(d)).lower() not in (str(p).lower() for p in cfg.cemu_dirs):
            cfg.cemu_dirs.append(Path(d))
            cfg.save()
        self.app.status(f"Added {d}; its save packs are now in the "
                        f"'Save packs' menu.")

    def open_pack(self):
        dirs = self._save_dirs()
        path = filedialog.askopenfilename(
            title="Open quest pack (quest1..quest4)",
            initialdir=str(dirs[0][2]) if dirs else None)
        if path:
            self._open(DlcPack, path)

    def open_single(self):
        path = filedialog.askopenfilename(
            title="Open .quest file",
            filetypes=[("Quest files", "*.quest"), ("All files", "*.*")])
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
            messagebox.showerror("Can't open", f"{path}\n\n{e}")
            return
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
                i + 1, q.get("quest_no"), q.get_string("name"),
                quest_row_text(q)))
        self._mark_unseen(quests)
        n = len(self.unseen)
        self.app.status(f"Opened {Path(path).name}: {len(quests)} quest(s)"
                        + (f"; {n} won't show up in the game (shown in red)"
                           if n else ""), error=bool(n))
        if not quests:
            if not offered_fix:
                messagebox.showinfo("Empty", "This pack has no quests in it.")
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
                + (f": none of its {len(quests)} quest(s) show up."
                   if quests else ".")
                + f"\n\nFix the header so the game reads {name}?")
        if dupes:
            text += ("\n\nCareful: " + "; ".join(
                f"{len(v)} of its quest numbers are also in {n}"
                for n, v in dupes.items())
                + ". The game may list those twice. To keep only one "
                  "copy, answer No and delete or move quests first, or fix "
                  "it and then delete the duplicates here.")
        if not messagebox.askyesno("Pack is a renamed copy", text,
                                   icon="warning"):
            return False
        pack.fix_name_hash()
        try:
            pack.save()
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            pack.data = bytearray(pack.path.read_bytes())
            return False
        self.app.status(f"Fixed the header of {name}; the game reads it now "
                        f"(restart the game to see it)")
        return True

    def _gap_text(self, no):
        return (f"#{no} sits after an empty slot, and the game stops reading "
                f"{self.pack.path.name} before it gets there, so it won't "
                f"show up; reopen the pack to close the gap")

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
        lines = "\n".join(f"   slot {i + 1}:  #{by_slot[i].get('quest_no')}  "
                          f"{by_slot[i].get_string('name')}" for i in cut)
        if not messagebox.askyesno(
                "Gap in the pack",
                f"{pack.path.name} has an empty slot before some of its "
                f"quests. The game reads only as many slots from the top as "
                f"the pack has quests, so it won't list:\n\n{lines}\n\n"
                f"Move the quests up to close the gap? Each quest stays "
                f"exactly as it is; only the slots change.", icon="warning"):
            return False
        moved = pack.close_gaps()
        try:
            pack.save()
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            pack.data = bytearray(pack.path.read_bytes())
            return False
        self.app.status(f"Moved {len(moved)} quest(s) up in "
                        f"{pack.path.name}")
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
        text = f"These quests in {name} won't show up in the game:\n\n" \
               + "\n".join(f"• slot {i + 1}: {self.unseen[i]}"
                           for i, _ in rows[:10]) \
               + ("\n• …" if len(rows) > 10 else "")
        messagebox.showinfo(
            "Quests the game won't list", text + "\n\nSelect one and pick "
            "a pack under Move to: quest1, quest2 or quest3 for event "
            "quests, quest4 for Challenge Quests 61000–61009.")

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
            data, f"#{q.get('quest_no'):05d}  {q.get_string('name')}",
            f"{self.pack.path.name} · slot {self.slot + 1} · "
            f"{self.pack.file_name(self.slot)} · {GD.map_name(q.get('map'))}"
            + (" · won't show up in the game" if self.slot in self.unseen
               else ""),
            pack=self.pack.path.name,
            slot_problems=[self.unseen[self.slot]]
            if self.slot in self.gap_slots or self.pack.copied_from() else ())

    def _save(self, data):
        try:
            self.pack.set_record(self.slot, data)
            dst = self.pack.save()
        except (PackError, QuestFormatError, OSError) as e:
            messagebox.showerror("Save failed", str(e))
            return False
        q = Quest(data)
        self.tree.item(str(self.slot), values=(
            self.slot + 1, q.get("quest_no"), q.get_string("name"),
            quest_row_text(q)))
        self._mark_unseen(self.pack.quests())      # the number may have changed
        self.app.status(f"Saved {dst} (backup: {dst.name}.BACKUP)")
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

    def new_quest(self):
        if not isinstance(self.pack, DlcPack):
            messagebox.showinfo("New quest", "Open a quest pack (quest1, "
                                             "quest2 or quest3) first.")
            return
        src = self.pack.copied_from()
        if src:
            name = self.pack.path.name
            messagebox.showinfo("New quest", f"{GD.copy_problem(name, src)}. "
                                "A quest made there won't show up. Open "
                                f"{name} again and let Quest Studio fix its "
                                "header, or use another pack.")
            return
        empty = self.pack.empty_slots()
        if not empty:
            messagebox.showinfo("Pack full", f"{self.pack.path.name} has no "
                                "empty slot. Delete a quest first, or use "
                                "another event pack: the game lists quest1, "
                                "quest2 and quest3.")
            return
        if not self.app.confirm_discard(self.editor):
            return
        templates, used = [], set()
        for name, p in self._sibling_packs():
            for i, q in p.quests():
                used.add(q.get("quest_no"))
                templates.append((f"#{q.get('quest_no'):05d}  "
                                  f"{q.get_string('name')}  ({name} slot "
                                  f"{i + 1}, {GD.map_name(q.get('map'))})",
                                  p.record(i)))
        # the base game's own arena quests are templates only: their numbers
        # stay free, since the Challenge list shows only what quest4 holds
        for q, data in arena_quests(self.app.project):
            templates.append((f"#{q.get('quest_no'):05d}  "
                              f"{q.get_string('name')}  (base game arena "
                              f"quest, {GD.map_name(q.get('map'))})", data))
        if not templates:
            messagebox.showinfo("New quest", "A new event quest starts as a "
                                "copy of an existing one, and there are none "
                                "in this save folder.")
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
            messagebox.showerror("Create failed", str(e))
            return
        self._open(DlcPack, self.pack.path, check=False)
        self.tree.selection_set(str(slot))
        self.tree.see(str(slot))
        self.app.status(f"Created #{quest_no} in slot {slot + 1} of "
                        f"{self.pack.path.name}. Edit it, then Save quest.")

    def delete_quest(self):
        if not isinstance(self.pack, DlcPack) or self.slot is None:
            return
        q = Quest(self.pack.record(self.slot))
        if not messagebox.askyesno(
                "Delete quest", f"Remove #{q.get('quest_no')} "
                f"{q.get_string('name')!r} from slot {self.slot + 1}?\n\n"
                f"The quests after it move up a slot, so the game keeps "
                f"reading them. The pack's .BACKUP (made on the first save) "
                f"keeps the old version.", icon="warning"):
            return
        self.pack.clear_slot(self.slot)
        moved = self.pack.close_gaps()
        try:
            self.pack.save()
        except OSError as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.editor.clear()       # nothing loaded any more: no discard prompt
        self._open(DlcPack, self.pack.path, check=False)
        self.app.status("Quest deleted" + (f"; {len(moved)} quest(s) after it "
                                           f"moved up a slot" if moved else ""))

    def _fill_move(self):
        """The other quest packs next to the open one, for Move to."""
        m = self.move_menu
        m.delete(0, "end")
        if not isinstance(self.pack, DlcPack) or self.slot is None:
            m.add_command(label="(select a quest in a quest pack first)",
                          state="disabled")
            return
        here = self.pack.path.name.lower()
        for n in GD.SAVE_PACKS:
            p = self.pack.path.with_name(n)
            if n != here and p.exists():
                m.add_command(label=f"{n}   ({GD.PACK_ROLES[n]})",
                              command=lambda p=p: self.move_quest(p))
        if m.index("end") is None:
            m.add_command(label="(no other quest pack next to this one)",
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
            messagebox.showerror("Can't open", f"{target}\n\n{e}")
            return
        q = Quest(self.pack.record(self.slot))
        no = q.get("quest_no")
        if any(x.get("quest_no") == no for _, x in dst_quests):
            messagebox.showerror("Move to", f"{dst.path.name} already has a "
                                 f"quest #{no}. Delete or renumber one of "
                                 f"them first.")
            return
        if not dst.empty_slots():
            messagebox.showerror("Pack full", f"{dst.path.name} has no empty "
                                 "slot (a pack holds 20 quests).")
            return
        src = dst.copied_from()
        if src and not messagebox.askyesno(
                "Move to", f"{GD.copy_problem(dst.path.name, src)}. #{no} "
                f"won't show up there. Open {dst.path.name} to fix its header."
                f"\n\nMove it anyway?", icon="warning"):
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
                    "Move to", f"{n} already has #{no}"
                    + (", exactly this quest, so this copy can simply be "
                       "deleted." if same else
                       ", a different quest with the same number. Give one "
                       "of them another number first (Settings tab, "
                       "Advanced).")
                    + "\n\nMove it anyway?", icon="warning"):
                return
        why = GD.pack_problem(no, dst.path.name)
        if why and not messagebox.askyesno(
                "Move to", f"{why[0][0].upper()}{why[0][1:]}.\n\nMove it "
                "anyway?", icon="warning"):
            return
        try:
            dst.close_gaps()
            slot = dst.put_slot(self.pack.slot_bytes(self.slot))
            dst.save()
        except (PackError, OSError) as e:
            messagebox.showerror("Move failed", str(e))
            return
        self.pack.clear_slot(self.slot)
        self.pack.close_gaps()
        try:
            self.pack.save()
        except OSError as e:
            messagebox.showerror("Save failed", f"#{no} is now in "
                                 f"{dst.path.name}, but {self.pack.path.name} "
                                 f"couldn't be saved, so it's in both:\n\n{e}")
        self.editor.clear()
        self._open(DlcPack, self.pack.path, check=False)
        self.app.status(f"Moved #{no} to {dst.path.name}, slot {slot + 1}. "
                        f"The game picks it up the next time it starts.")

    def _default_export_dir(self):
        if self.export_dir and self.export_dir.is_dir():
            return self.export_dir
        desk = Path.home() / "Desktop"
        return desk if desk.is_dir() else Path.home()

    def export_quest(self):
        """Save the selected quest as a loose q_NNNNN.quest file (the bare
        record), the file event quest makers send in."""
        if self.pack is None or self.slot is None:
            messagebox.showinfo("Export quest", "Select a quest first.")
            return
        if not self.app.confirm_discard(self.editor):
            return
        q = Quest(self.pack.record(self.slot))
        no = q.get("quest_no")
        if GD.community_block(no) is None:
            blocks = ", ".join(f"{lo}–{hi} {rank}"
                               for lo, hi, rank in GD.COMMUNITY_BLOCKS)
            messagebox.showwarning(
                "Export quest", f"#{no} isn't in the number blocks for "
                f"community event quests: {blocks}. The number sets the rank "
                f"the game lists it under. You can still export it, and "
                f"whoever publishes it can give it a free number in the "
                f"right block.")
        path = filedialog.asksaveasfilename(
            title="Export quest", initialdir=str(self._default_export_dir()),
            initialfile=f"q_{no:05d}.quest", defaultextension=".quest",
            filetypes=[("Quest files", "*.quest"), ("All files", "*.*")])
        if not path:
            return
        rec = self.pack.export_record(self.slot)
        try:
            Path(path).write_bytes(rec)
        except OSError as e:
            messagebox.showerror("Export failed", str(e))
            return
        self.export_dir = Path(path).parent
        self.app.status(f"Exported #{no} to {path} ({len(rec)} bytes)")

    def restore_backup(self):
        if not self.pack:
            return
        bak = self.pack.path.with_name(self.pack.path.name + ".BACKUP")
        if not bak.exists():
            messagebox.showinfo("No backup", f"No {bak.name} yet (one is made "
                                             f"the first time you save).")
            return
        if messagebox.askyesno("Restore backup", f"Replace {self.pack.path}"
                               f"\nwith {bak.name}?"):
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
        ttk.Button(top, text="Game folder…", command=self.setup).pack(
            side="right")

        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True, padx=6)
        self.base = BaseTab(nb, self)
        self.dlc = DlcTab(nb, self)
        nb.add(self.base, text="  Base Game Quests  ")
        nb.add(self.dlc, text="  DLC / Event Quests  ")

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = ttk.Label(root, textvariable=self.status_var,
                                    anchor="w", padding=(8, 3))
        self.status_lbl.pack(fill="x", side="bottom")

        root.bind_all("<Control-s>", lambda e: self._ctrl_s(nb))
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(50, self.start)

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
            "Unsaved changes", "Save changes to the current quest first?")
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
            self.status("No game folder set — the DLC tab still works. "
                        "Click 'Game folder…' to edit base-game quests.",
                        error=True)

    def open_project(self):
        ws = Path(self.cfg.workspace) if self.cfg.workspace else DEFAULT_WORKSPACE
        try:
            self.project = P.Project(self.cfg.game_dirs, self.cfg.region, ws,
                                     P.chacha_mods_dirs(self.cfg.cemu_dirs))
            for p in P.PACKS:
                self.project.ensure_pristine(p)
        except (P.ProjectError, OSError, ValueError) as e:
            self.project = None
            messagebox.showerror("Game folder problem", str(e))
            self.status(str(e), error=True)
            return
        # monster icons and maps come from these game files (decoded once,
        # cached in the workspace)
        art.setup([P.content_dir(p) for p in self.cfg.game_dirs], ws / "art",
                  GD.DATA / "art_layout.json")
        self.game_lbl.config(text=f"Game: {self.cfg.game_dirs[0]}"
                                  + (f" (+{len(self.cfg.game_dirs) - 1})"
                                     if len(self.cfg.game_dirs) > 1 else "")
                                  + f"   ·   region {self.cfg.region}")
        self.base.set_project(self.project)
        adopted = sum(len(self.project.modified(p)) for p in P.PACKS)
        self.status(f"Loaded base-game quests ({self.cfg.region})"
                    + (f"; {adopted} edited quest(s) in the workspace"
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
