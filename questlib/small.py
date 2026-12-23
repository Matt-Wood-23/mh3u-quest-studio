"""Small monsters of an event or arena quest: the placed-monster list in its
record (quest_format.Quest.placed). Base quests keep theirs in a file of their
own (quest/btl/q_NNNNN.quest_btl), which isn't edited here.

Checked in the game: Num is how many times a monster appears in all (it comes
back a while after it dies; 255 = no limit), Mode 1 stands there from the
start, Mode 3 doesn't. A guest online gets the host's list with the quest.

New monsters only go where the game's own quests put one (small_spots.json),
so none ends up inside a wall or under the ground.
"""
from . import gamedata as GD
from .lang import T
from .quest_format import pack_placed, unpack_placed

ENDLESS = 255
MAX_LINES = 120             # the most any quest of the game has
MAX_AREA = 12               # and in one area (its event and arena quests)
ZAKO_PTR = 0x908            # ZakoDataPtr of every quest with a list, else 0
TIMES = [1, 2, 3, 4, 5, 6, ENDLESS]
NEAR = 100.0
NOT_IN_SPOTS = (35, 79, 80, 83)     # Giggi eggs, boulders


def times_text(n):
    return T("no limit") if n == ENDLESS else "once" if n == 1 else T("{0} times", n)


def split(lines):
    """(filler, first list, later lists) as unpacked lines. Some lists start
    with one junk line; a few quests have a second list after the first (the
    area drops back), which the game switches to during the quest."""
    ms = [unpack_placed(b) for b in lines]
    filler = []
    while ms and ms[0]["b8"] != 255:
        filler.append(ms.pop(0))
    end = next((i for i in range(1, len(ms))
                if ms[i]["Area"] < ms[i - 1]["Area"]), len(ms))
    return filler, ms[:end], ms[end:]


def join(filler, first, later):
    """The record's lines again. The first list goes in area order, which the
    game relies on."""
    first = sorted(first, key=lambda m: m["Area"])
    return [pack_placed(m) for m in
            ((filler if first or later else []) + first + later)]


def areas(quest_map):
    return sorted(GD.SMALL_SPOTS.get(quest_map, {}))


def species(quest_map, area):
    """Monsters the game puts in this area, most common first."""
    n = {}
    for s in GD.SMALL_SPOTS.get(quest_map, {}).get(area, []):
        for em in s[6]:
            n[em] = n.get(em, 0) + 1
    return sorted(n, key=lambda em: (-n[em], em))


def _taken(spot, lines, area):
    return any(m["Area"] == area and sum(
        (spot[i] - m[k]) ** 2 for i, k in enumerate("xyz")) < NEAR ** 2
        for m in lines)


def free_spots(quest_map, area, em, lines):
    """Places left in an area for this monster: where the game has it itself."""
    return [s for s in GD.SMALL_SPOTS.get(quest_map, {}).get(area, [])
            if em in s[6] and not _taken(s, lines, area)]


def area_full():
    return T("An area can have {0} small monsters at most, as in the game's "
             "own quests.", MAX_AREA)


def crowded(lines):
    """Areas with more small monsters than any of the game's own quests has:
    a quest made elsewhere. (New ones can't be added past MAX_AREA.)"""
    _, first, later = split(lines)
    out = set()
    for ms in (first, later):
        n = {}
        for m in ms:
            n[m["Area"]] = n.get(m["Area"], 0) + 1
        out |= {a for a, k in n.items() if k > MAX_AREA}
    return sorted(out)


def new_line(spot, area, em, times):
    m = dict.fromkeys(("u9", "Stay", "b16", "b17", "b18", "b19", "b20"), 0)
    m.update(Type=em, Num=times, b8=255, Area=area, Mode=1)
    m.update(zip(("x", "y", "z", "rx", "ry", "rz"), map(float, spot[:6])))
    return m


def off_map(lines, quest_map):
    """True when most of the list isn't where this map's own quests put small
    monsters: the quest's map was changed."""
    known = GD.SMALL_SPOTS.get(quest_map)
    _, first, later = split(lines)
    ms = [m for m in first + later
          if m["Mode"] == 1 and m["Type"] not in NOT_IN_SPOTS]
    if not ms:
        return False
    if not known:
        return True
    hit = sum(any(sum((s[i] - m[k]) ** 2 for i, k in enumerate("xyz"))
                  < NEAR ** 2 for s in known.get(m["Area"], [])) for m in ms)
    return hit * 2 < len(ms)
