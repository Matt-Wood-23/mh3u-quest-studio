"""The editor's Small monsters tab (event and arena quests)."""
import tkinter as tk
from tkinter import ttk

from . import gamedata as GD
from . import small as SM
from .lang import T
from .theme import ERR_FG, MUTED

NO_LIST = (T("The small monsters of the game's own Village and Port quests are in "
           "separate files, which Quest Studio doesn't edit. Event quests "
           "(20100–20399) and arena quests have them in the quest itself."))
ABOUT = (T("Monsters come back a while after they die, as often as set here. New "
         "ones stand where the game's own quests put that monster. Online, "
         "guests get the host's small monsters with the quest."))


class SmallMonsterTab(ttk.Frame):
    """load(q) shows a quest's list; apply(q) writes it back when changed.
    current_map() = the map chosen on the Settings tab."""

    def __init__(self, parent, current_map):
        super().__init__(parent, padding=8)
        self.current_map = current_map
        self.filler, self.first, self.later = [], [], []
        self.loaded = None
        self.info = ttk.Label(self, foreground=MUTED, justify="left",
                              wraplength=640)
        self.info.pack(anchor="w", pady=(0, 6))
        self.body = ttk.Frame(self)

        add = ttk.LabelFrame(self.body, text=T("Add"), padding=8)
        add.pack(fill="x", pady=(0, 6))
        self.area_var, self.em_var = tk.StringVar(), tk.StringVar()
        self.count_var = tk.StringVar(value="1")
        self.times_var = tk.StringVar(value=SM.times_text(2))
        times = [SM.times_text(n) for n in SM.TIMES]
        self.area_cb = ttk.Combobox(add, textvariable=self.area_var, width=20,
                                    state="readonly", postcommand=self._areas)
        self.em_cb = ttk.Combobox(add, textvariable=self.em_var, width=22,
                                  state="readonly", postcommand=self._species)
        self.count_cb = ttk.Combobox(add, textvariable=self.count_var, width=4,
                                     state="readonly",
                                     values=[str(i) for i in range(1, 11)])
        self.times_cb = ttk.Combobox(add, textvariable=self.times_var, width=9,
                                     state="readonly", values=times)
        for c, (label, w) in enumerate((("Area", self.area_cb),
                                        (T("Monster"), self.em_cb),
                                        (T("How many"), self.count_cb),
                                        (T("Each appears"), self.times_cb))):
            ttk.Label(add, text=label).grid(row=0, column=c, sticky="w",
                                            padx=(0, 8))
            w.grid(row=1, column=c, sticky="w", padx=(0, 8))
        ttk.Button(add, text=T("Add"), command=self.add).grid(row=1, column=4)
        self.area_cb.bind("<<ComboboxSelected>>", lambda e: self._area_picked())
        self.em_cb.bind("<<ComboboxSelected>>", lambda e: self._room())
        self.room = ttk.Label(add, foreground=MUTED)
        self.room.grid(row=2, column=0, columnspan=5, sticky="w", pady=(4, 0))

        box = ttk.Frame(self.body)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("area", "em", "times", "note"),
                                 show="headings", height=14)
        for c, t, w in (("area", "Area", 130), ("em", T("Monster"), 170),
                        ("times", T("Appears"), 90), ("note", "", 260)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w", stretch=c == "note")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Delete>", lambda e: self.remove())

        bf = ttk.Frame(self.body)
        bf.pack(fill="x", pady=(6, 0))
        ttk.Button(bf, text=T("Remove selected"), command=self.remove).pack(
            side="left")
        ttk.Button(bf, text=T("Remove all"), command=self.remove_all).pack(
            side="left", padx=6)
        ttk.Label(bf, text=T("Selected ones appear")).pack(side="left",
                                                        padx=(16, 4))
        self.set_var = tk.StringVar()
        cb = ttk.Combobox(bf, textvariable=self.set_var, width=9,
                          state="readonly", values=times)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self.set_times())
        self.msg = ttk.Label(self.body, foreground=ERR_FG)
        self.msg.pack(anchor="w", pady=(4, 0))

    # ------------------------------------------------------ quest <-> tab
    def load(self, q):
        self.loaded = q.placed if q.has_placed else None
        self.filler, self.first, self.later = SM.split(self.loaded or [])
        self.body.pack_forget()
        self.info.config(text=NO_LIST if self.loaded is None else ABOUT)
        if self.loaded is not None:
            self.body.pack(fill="both", expand=True)
        self.area_var.set("")
        self.em_var.set("")
        self.room.config(text="")
        self.refresh()

    def lines(self):
        """The edited list; the very same bytes while nothing changed."""
        filler, first, later = SM.split(self.loaded)
        if (first, later) == (self.first, self.later):
            return self.loaded
        return SM.join(self.filler, self.first, self.later)

    def apply(self, q):
        if self.loaded is None or not q.has_placed:
            return
        new = self.lines()
        if new != q.placed:
            q.set_placed(new)
            q.set("zako_ptr", (q.get("zako_ptr") or SM.ZAKO_PTR) if new else 0)

    # ------------------------------------------------------------- list
    def refresh(self, text=""):
        self.tree.delete(*self.tree.get_children())
        qmap = self.current_map() if self.loaded is not None else 0
        self.first.sort(key=lambda m: m["Area"])
        for part, ms in (("f", self.first), ("l", self.later)):
            for i, m in enumerate(ms):
                note = (T("comes later in the quest") if part == "l" else
                        T("not there from the start") if m["Mode"] == 3 else "")
                self.tree.insert("", "end", iid=f"{part}{i}", values=(
                    GD.area_text(qmap, m["Area"]), GD.mon_name(m["Type"]),
                    SM.times_text(m["Num"]), note))
        self.msg.config(text=text)

    def _picked(self):
        """Selected lines of the first list; later lists stay as they are."""
        return [self.first[int(i[1:])] for i in self.tree.selection()
                if i[0] == "f"]

    def _keep_note(self):
        return (T("Lines that come later in the quest can't be changed here.")
                if any(i[0] == "l" for i in self.tree.selection()) else "")

    def remove(self):
        gone = {id(m) for m in self._picked()}
        note = self._keep_note()
        self.first = [m for m in self.first if id(m) not in gone]
        self.refresh(note)
        self._room()

    def remove_all(self):
        self.first = []
        self.refresh(T("The ones that come later in the quest stay.")
                     if self.later else "")
        self._room()

    def set_times(self):
        n = next(n for n in SM.TIMES if SM.times_text(n) == self.set_var.get())
        keep, note = self.tree.selection(), self._keep_note()
        for m in self._picked():
            m["Num"] = n
        self.refresh(note)
        self.tree.selection_set(keep)

    # -------------------------------------------------------------- add
    def _areas(self):
        qmap = self.current_map()
        self.area_ids = sorted(SM.areas(qmap), key=lambda a: (
            a != 0, len(GD.area_text(qmap, a)), GD.area_text(qmap, a)))
        self.area_cb.config(values=[GD.area_text(qmap, a)
                                    for a in self.area_ids])
        if not self.area_ids:
            self.room.config(text=T("The game has no small monsters on this map."))

    def _area(self):
        self._areas()
        i = self.area_cb.current()
        return self.area_ids[i] if 0 <= i < len(self.area_ids) else None

    def _species(self):
        a = self._area()
        self.em_ids = [] if a is None else SM.species(self.current_map(), a)
        self.em_cb.config(values=[GD.mon_name(e) for e in self.em_ids])

    def _em(self):
        self._species()
        i = self.em_cb.current()
        return self.em_ids[i] if 0 <= i < len(self.em_ids) else None

    def _area_picked(self):
        self._species()
        if self._em() is None:
            self.em_var.set("")
        self._room()

    def _free(self):
        a, em = self._area(), self._em()
        return ([] if a is None or em is None else
                SM.free_spots(self.current_map(), a, em, self.first))

    def _left(self):
        """How many more of the picked monster fit into the picked area."""
        here = sum(m["Area"] == self._area() for m in self.first)
        return max(0, min(len(self._free()), SM.MAX_AREA - here,
                          SM.MAX_LINES - len(self.filler) - len(self.first)
                          - len(self.later)))

    def _room(self):
        if self._em() is not None:
            self.room.config(text=T("Room for {0} more {1} in this area.", self._left(), self.em_var.get()))
        else:
            self.room.config(text="")

    def add(self):
        area, em = self._area(), self._em()
        if area is None or em is None:
            self.msg.config(text=T("Pick an area and a monster first."))
            return
        n = int(self.count_var.get())
        times = next(t for t in SM.TIMES
                     if SM.times_text(t) == self.times_var.get())
        room = self._left()
        for s in self._free()[:min(n, room)]:
            self.first.append(SM.new_line(s, area, em, times))
        full = sum(m["Area"] == area for m in self.first) >= SM.MAX_AREA
        self.refresh("" if n <= room else
                     T("There was only room for {0}.", room)
                     + (" " + SM.area_full() if full else ""))
        self._room()
