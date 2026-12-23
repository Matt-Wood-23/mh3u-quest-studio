"""New event quests for the Japanese game (MH3G HD Ver.).

That game never reads the event packs in the save folder. The Event Quest Fix
pack of MH3U Revival (on Cemu) and Cha-Cha's Japanese build make it load more
quests when it starts, as loose files in a content layer's nativeCafe/quest:

  revival.list         which numbers to load (rQuestList), up to 150
  q_NNNNN.quest        the quests, as in the game's own files
  custom/q_NNNNN.quest the player's own quests: the copies Quest Studio edits

The Revival launcher writes the official event quests there and removes every
q_NNNNN.quest that is neither official nor in custom/ (up to v1.0.2: also
those in custom/, which then have to be put back, see missing()).
"""
import os
import re
import struct
from pathlib import Path

from .lang import T
from .dlc_pack import DATA, PackError
from .quest_format import Quest

LIST = "revival.list"
CUSTOM = "custom"
MAX_QUESTS = 150            # the pack makes room for this many
# The number sets the rank. Other numbers are the game's own quests, or lose
# the quest's small monsters (quest_format.has_arena_block).
BLOCKS = ((20150, 20199, T("low rank")), (20250, 20299, T("high rank")),
          (20350, 20399, T("G rank")))
_NAME = re.compile(r"q_(\d{5})\.quest$")


def quest_list(nos):
    """An rQuestList file naming the quests `nos` (MT Framework XFS)."""
    classes = ((0x7284DAF5, ((b"mQuality", 6, 0x91, 8), (b"No", 1, 0, 8))),
               (0x71134D41, ((b"mAutoDelete", 3, 0, 2), (b"mpArray", 2, 0xA0, 8))),
               (0x6F7DB50A, ((b"quest_no", 6, 0, 8),)))
    names_at = 4 * len(classes) + sum(8 + 0x28 * len(f) for _, f in classes)
    offs, defs, names = [], b"", b""
    for h, fields in classes:
        offs.append(4 * len(classes) + len(defs))
        defs += struct.pack(">IHH", h, len(fields) << 1, 0)
        for name, typ, attr, size in fields:
            defs += struct.pack(">IBBH", names_at + len(names), typ, attr,
                                size) + bytes(0x20)
            names += name + b"\0"
    table = struct.pack(f">{len(offs)}I", *offs) + defs + names
    table += bytes(-len(table) % 4)
    items = b"".join(struct.pack(">HHIII", 0x8002, 2 + i, 0x0C, 1, no)
                     for i, no in enumerate(nos))
    array = struct.pack(">IBI", 1, 1, len(nos)) + items
    array = struct.pack(">HHI", 0x8001, 1, 4 + len(array)) + array
    root = struct.pack(">III", 1, 2, 1) + array
    return (struct.pack(">4sHHIIII", b"\0SFX", 0x0F, 1, 2 + len(nos), 0,
                        len(classes), len(table)) + table
            + struct.pack(">HHI", 0x8000, 0, 4 + len(root)) + root)


def rank_block(quest_no):
    return next((b for b in BLOCKS if b[0] <= quest_no <= b[1]), None)


def _write(path, data):
    """Replace a file in one step (the game or launcher may read it)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _numbers(folder):
    if not folder.is_dir():
        return set()
    return {int(m.group(1)) for m in map(_NAME.match, os.listdir(folder)) if m}


class EventFolder:
    """The player's own event quests in one install (custom/), with the same
    methods the DLC tab uses on a quest pack. `path` is the custom folder."""

    def __init__(self, path):
        self.path = Path(path)
        self.live = self.path.parent
        self.data = []                  # [[file's number or None, record]]
        for no in sorted(_numbers(self.path)):
            rec = (self.path / f"q_{no:05d}.quest").read_bytes()
            q = Quest(rec)
            if not q.japanese or q.get("quest_no") != no:
                raise PackError(T("q_{0:05d}.quest in {1} is not a quest of "
                                  "the Japanese game with that number",
                                  no, self.path))
            self.data.append([no, rec])

    def others(self):
        """Numbers of the event quests here that aren't the player's own."""
        return _numbers(self.live) - {no for no, _ in self.data}

    def missing(self):
        """Own quests the game doesn't get: removed or changed since."""
        out = []
        for no, rec in self.data:
            try:
                same = (self.live / f"q_{no:05d}.quest").read_bytes() == rec
            except OSError:
                same = False
            if not same:
                out.append(no)
        return out

    def has_quest(self, i):
        return 0 <= i < len(self.data)

    def quests(self):
        return [(i, Quest(rec)) for i, (_, rec) in enumerate(self.data)]

    def record(self, i):
        return self.data[i][1]

    export_record = record

    def file_name(self, i):
        return f"q_{Quest(self.data[i][1]).get('quest_no'):05d}.quest"

    def _check(self, data, slot=None):
        data = bytes(data)
        q = Quest(data)
        no = q.get("quest_no")
        if not q.japanese:
            raise PackError(T("that is a quest of the US/EU game"))
        if len(data) > DATA:
            raise PackError(T("quest record is {0} bytes, larger than the "
                              "{1} an event quest can have; shorten the text "
                              "or remove small monsters",
                              len(data), DATA))
        if rank_block(no) is None:
            raise PackError(T("#{0}: event quests of your own need a number "
                              "in ",
                              no)
                            + ", ".join(f"{a}-{b} ({r})" for a, b, r in BLOCKS))
        if no in self.others() or any(
                Quest(rec).get("quest_no") == no
                for i, (_, rec) in enumerate(self.data) if i != slot):
            raise PackError(T("#{0} is already used by another event quest", no))
        return data

    def set_record(self, i, data):
        self.data[i][1] = self._check(data, i)

    def create_quest(self, template, quest_no):
        """Add a copy of an event quest under a new number; returns its slot."""
        if len(self.data) + len(self.others()) >= MAX_QUESTS:
            raise PackError(T("the game loads {0} extra event quests at most", MAX_QUESTS))
        q = Quest(template)
        q.set("quest_no", quest_no)
        self.data.append([None, self._check(q.to_bytes())])
        return len(self.data) - 1

    def delete_quest(self, i):
        self.data.pop(i)

    def save(self):
        """Write custom/, the copies the game loads, and the list."""
        others = self.others_on_disk()
        self.path.mkdir(parents=True, exist_ok=True)
        want = {}
        for entry in self.data:
            entry[0] = Quest(entry[1]).get("quest_no")
            want[entry[0]] = entry[1]
        for no in _numbers(self.path) - set(want):      # deleted or renumbered
            f = self.path / f"q_{no:05d}.quest"
            os.replace(f, f.with_name(f.name + ".BACKUP"))
            if no not in others:
                (self.live / f.name).unlink(missing_ok=True)
        for no, rec in want.items():
            _write(self.path / f"q_{no:05d}.quest", rec)
            _write(self.live / f"q_{no:05d}.quest", rec)
        _write(self.live / LIST, quest_list(sorted(_numbers(self.live))))
        return self.path

    def others_on_disk(self):
        """Like others(), from the files alone (before a save changes them)."""
        return _numbers(self.live) - _numbers(self.path)


def free_number(used, block):
    """The highest free number of a rank block (official quests count up from
    its start), or None."""
    lo, hi, _ = block
    return next((n for n in range(hi, lo - 1, -1) if n not in used), None)
