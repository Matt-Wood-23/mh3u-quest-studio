"""Reference tables + derived numbers for the editor (all from data/*.json).

- monster names (em-ID) and base HP
- item names (quest/save item id)
- the difficulty ("Nando") table: Nando bytes are row indexes, not percent
- Category flag labels, stage-placement legality, supply crates
"""
import json
import re
import struct
from collections import namedtuple
from pathlib import Path

from . import lang
from .lang import T

DATA = Path(__file__).resolve().parent.parent / "data"


def _load(name):
    with open(DATA / name, encoding="utf8") as f:
        return json.load(f)


_mon = _load("monsters.json")["monsters"]
MONSTERS = {int(k): v["name"] for k, v in _mon.items()}
BASE_HP = {int(k): v["base_hp"] for k, v in _mon.items() if v["base_hp"]}
ITEMS = _load("items_en.json")["items"]          # index == item id
# The picked language's own names for all of these (English: none here)
MONSTERS.update((int(k), n) for k, n in lang.NAMES.get("monsters", {}).items())
_own_names = {}          # (table, id) -> the picked language's name of a DUMMY


def _localized(table, names, own):
    """The language's names for an English list. What the list calls DUMMY (not
    in the US/EU game) and its "(dup of N)" stay marked in every language."""
    out = []
    for i, (en, name) in enumerate(zip(names, own)):
        if en == "DUMMY":
            if name != en:
                _own_names[table, i] = name
            name = en
        elif "(dup of" in en and "(dup of" not in name:
            name = f"{name} {en[en.index('(dup of'):]}"
        out.append(name)
    return out


ITEMS[:] = _localized(0, ITEMS, lang.NAMES.get("items", ITEMS))
QUEST_NAMES = lang.NAMES.get("quests", {})       # "11101" -> name
_nando = _load("nando_table.json")
NANDO_ROWS = _nando["rows"]
_flags = _load("category_flags.json")
FLAG_BITS = _flags["bits"]
HP_CUT_MASK = int(_flags["hp_cut"]["mask"], 16)  # 0x00100010
HP_CUT = _flags["hp_cut"]["factor"]              # 0.55
_place = _load("em_stage_placement.json")
PLACEMENT = {int(k): set(v) for k, v in _place["placement"].items()}
MAP_TO_INTERNAL = {int(k): v for k, v in _place["quest_map_to_internal"].items()}
_supp = _load("supp_sets.json")
_supp = _supp["sets"] if "sets" in _supp else {   # older format: bare lists
    k: {"items": v, "used_by": []} for k, v in _supp.items()}
SUPP_SETS = {int(k): [(it["id"], it["qty"]) for it in v["items"]]
             for k, v in _supp.items()}
# Crate slot (0-39) of each item above. Slots matter: high-rank quests start
# with slots 0-7 only, and many crates leave some of those empty.
SUPP_SLOTS = {int(k): [it.get("slot", i) for i, it in enumerate(v["items"])]
              for k, v in _supp.items()}
SUPP_USERS = {int(k): v.get("used_by", []) for k, v in _supp.items()}
START_AREAS = {int(k): v for k, v in _load("start_areas.json")["maps"].items()}
# The game numbers areas internally; the map shows other numbers on some
# maps. Index = internal area, value = the map's number (0 = base camp).
# {map: {area: [[x, y, z, rx, ry, rz, [em ids]], ...]}}: small.py
SMALL_SPOTS = {int(k): {int(a): s for a, s in v.items()}
               for k, v in _load("small_spots.json")["maps"].items()}
AREA_SHOWN = {int(k): v for k, v in _load("area_labels.json")["maps"].items()}
_spawn = _load("spawn_tables.json")
SIZE_SPREAD = _spawn["size_spread"]     # [Sizeparam] -> [[weight, lo, hi]]
SPAWN_POINTS = {int(em): {int(st): recs for st, recs in per.items()}
                for em, per in _spawn["spawn_points"].items()}
_usage = _load("field_usage.json")
_inv = _load("invaders.json")
INVADER_LISTS = {int(k): v for k, v in _inv["lists"].items()}
INVADER_LIST_COUNT = _inv["count"]          # NoraSetTable 0..count-1

MAP_NAMES = {
    1: T("Deserted Island"), 2: T("Sandy Plains"), 3: T("Flooded Forest"),
    4: T("Tundra"), 5: T("Volcano"), 6: T("Great Desert"), 7: T("Ruins"),
    8: T("Land Arena (event/grudge)"), 9: T("Land Arena"), 10: T("Event Water Arena"),
    11: T("Sacred Land"), 12: T("Water Arena"), 13: T("Misty Peaks"), 14: T("Tower"),
    15: T("Tainted Sea"),
}

_MON_KEYS = {re.sub(r"[^a-z0-9]", "", n.lower()): i for i, n in MONSTERS.items()}


def mon_name(em_id):
    return MONSTERS.get(em_id, f"em{em_id:03d}")


def item_name(item_id):
    if 0 <= item_id < len(ITEMS):
        return ITEMS[item_id]
    return T("item#{0}", item_id)


def map_name(m):
    return MAP_NAMES.get(m, T("map {0}", m))


def area_text(quest_map, a):
    """Internal area number a, named the way the in-game map shows it."""
    if a == 0:
        return T("camp")
    shown = AREA_SHOWN.get(quest_map)
    if shown is None:
        return T("area {0}", a)
    if a < len(shown):
        return T("area {0}", shown[a])
    return T("area ? (game number {0})", a)


def resolve_mon_id(v):
    """em-ID (int or '0x..') or a monster name -> em-ID."""
    if isinstance(v, int):
        return v
    try:
        return int(v, 0)
    except ValueError:
        key = re.sub(r"[^a-z0-9]", "", v.lower())
        if key in _MON_KEYS:
            return _MON_KEYS[key]
        raise ValueError(T("unknown monster {0!r}", v)) from None


# ------------------------------------------------------------ difficulty

def _f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def nando_row(i):
    return NANDO_ROWS[i] if 0 <= i < len(NANDO_ROWS) else None


Stats = namedtuple("Stats", "hp_mult atk_mult dmg_mult est_hp hp_cut")


def monster_stats(em_id, nando_hp, nando_at, nando_etc, category=0):
    """What the game does at spawn (uEnemy::setMaxHp 0x0259FB84):
    max HP = trunc(base HP x row[Nando_hp][0]), then x0.55 when the quest's
    Category has 0x10 or 0x100000. Attack = row[Nando_at][1]; damage the
    monster takes = hit damage x row[Nando_etc][2]. Returns None if any
    index is outside the table."""
    rh, ra, re_ = nando_row(nando_hp), nando_row(nando_at), nando_row(nando_etc)
    if rh is None or ra is None or re_ is None:
        return None
    cut = bool(category & HP_CUT_MASK)
    est = None
    base = BASE_HP.get(em_id)
    if base:
        est = int(_f32(_f32(float(base)) * _f32(rh[0])))
        if cut:
            est = int(_f32(_f32(float(est)) * _f32(HP_CUT)))
    return Stats(rh[0], ra[1], re_[2], est, cut)


# Nando2 (the "row spread") moves each difficulty row at random when the
# monster spawns: 0x020F28D8 picks a weighted offset from the table at
# 0x101F9DDC[Nando2], rolled separately for HP, attack and defense (spawn
# 0x020F32D8). A row below 0 becomes 0; Nando2 of 3 or more counts as 0. A
# game-state check (0x02261DC8, id 0x19, not decoded) can switch 1 to 2.
# In-game, Narg at Nite (HP row 44, Nando2 1) gave rows 42, 42, 43, 43 and
# 45 over five hunts.
NANDO_SPREAD = {1: [(-2, 10), (-1, 25), (0, 25), (1, 20), (2, 20)],
                2: [(-2, 20), (-1, 35), (0, 45)]}
SPREAD_TEXT = {0: T("fixed"), 1: T("−2 to +2 rows each hunt"),
               2: T("−2 to 0 rows each hunt")}


def spread_offsets(spread):
    return [o for o, _ in NANDO_SPREAD.get(spread, [(0, 100)])]


def _span(lo, hi, fmt="{:g}"):
    return fmt.format(lo) if lo == hi else f"{fmt.format(lo)}–{fmt.format(hi)}"


def _pp(x):
    return f"{x:+d}".replace("-", "−")


# Sizeparam (the "size spread") picks one of 35 tables (0x101F9DE8). At spawn
# 0x020F2AAC makes a weighted pick from it, then a value in that entry's
# range: size % = Size + value. Table 0 is empty = exactly Size. Sizeparam 35
# and up reads past the table.
def size_range(size_param):
    """(low, high) in % points added to Size; None past the table."""
    if not 0 <= size_param < len(SIZE_SPREAD):
        return None
    t = SIZE_SPREAD[size_param]
    if not t:
        return (0, 0)
    return (min(lo for _, lo, _ in t), max(hi for _, _, hi in t))


def size_choice(size_param):
    r = size_range(size_param)
    if r is None:
        return T("{0}  past the game's table", size_param)
    if r == (0, 0):
        return T("{0}  exact size", size_param)
    return T("{0}  {1} to {2}%", size_param, _pp(r[0]), _pp(r[1]))


SIZE_CHOICES = [size_choice(p) for p in range(len(SIZE_SPREAD))]


def size_text(size, size_param):
    r = size_range(size_param)
    if r is None:
        return T("size {0}% (the size spread reads past the game's table)", size)
    return T("size {0}%", _span(size + r[0], size + r[1]))


# Starttype (the "spawn type") picks one of the monster's spawn points for
# the quest's map, from the same placement table as the stage check
# (0x101F9C80, read by 0x0216D798). Each point sets the area the monster
# starts in (its area_no).
def spawn_points(em_id, quest_map):
    """[[area, prog_type], ...] or None when there's no list."""
    st = MAP_TO_INTERNAL.get(quest_map)
    if st is None:
        return None
    return SPAWN_POINTS.get(em_id, {}).get(st)


def spawn_area_text(quest_map, a):
    """Where a monster's spawn point puts it. Area 0 is camp for hunters,
    but the one monster spawn point there (Ceadeus on the Ruins) is its
    entrance off the map: it swims into area 1 from there."""
    if a == 0:
        return (T("its entrance (swims into area 1)") if quest_map == 7
                else T("its entrance off the map"))
    return area_text(quest_map, a)


def spawn_choice(v, points, quest_map=None):
    if points is None:
        return str(v)
    if 0 <= v < len(points):
        a = points[v][0]
        return (T("{0}  starts at {1}", v, spawn_area_text(quest_map, a)) if a == 0
                else T("{0}  starts in {1}", v, area_text(quest_map, a)))
    return T("{0}  no such spawn point", v)


# Stamina picks a row of the monster's own stamina table (staminaTblIdx: how
# much stamina it rolls and how long it stays tired, 0x025A6610 / 0x025C2094).
# The rows live in game data, so these are the game's own uses.
STAMINA = {0: T("village quests"), 1: T("Port low and high rank"), 2: T("G rank"),
           3: T("arena quests")}


def stamina_choice(v):
    return f"{v}  {STAMINA.get(v, T('not used by the game'))}"


def _title(tag):
    """'#01102 Farm Aid' -> the quest's name in the picked language."""
    no, _, name = tag.partition(" ")
    return QUEST_NAMES.get(no.lstrip("#").lstrip("0"), name or tag)


def quest_tag(tag):
    """'#01102 Farm Aid' with the name in the picked language."""
    return f"{tag.split(' ', 1)[0]} {_title(tag)}"


_MON_BY_EN = {v["name"]: int(k) for k, v in _mon.items()}


# DemoNo / ProgNo / Ren_pattern: labelled by the quests that use each value.
DEMO_NO = {0: T("none")}
for _v, _uses in _usage["demo_no"].items():
    _u = _uses[0]
    DEMO_NO[int(_v)] = (f"{MONSTERS[_MON_BY_EN[_u['monsters'][0]]]} "
                        f"({_title(_u['quest'])})"
                        if _u["monsters"] else _title(_u["quest"]))
PROG_NO = {0: T("none")}
for _v, _uses in _usage["prog_no"].items():
    PROG_NO[int(_v)] = T("story step of {0}", _title(_uses[0]))
REN_PATTERN = {0: T("none (most quests)")}
for _v, _uses in _usage["ren_pattern"].items():
    _n = sorted({u["monsters"] for u in _uses})
    _lineup = f"{_n[0]}–{_n[-1]}" if len(_n) > 1 else f"{_n[0]}"
    _how = T("{0} quests, e.g.", len(_uses)) if len(_uses) > 1 else T("as in")
    _first = min(u["quest"] for u in _uses)
    REN_PATTERN[int(_v)] = T("{0} monsters ({1} {2})", _lineup, _how, _title(_first))


def stats_text(em_id, nando_hp, nando_at, nando_etc, category=0, spread=0,
               size=None, size_param=0):
    """What the game will apply; ranges when Nando2 spreads the rows."""
    if monster_stats(em_id, nando_hp, nando_at, nando_etc, category) is None:
        return T("Nando values must be 0-127 (the table has 128 rows)")
    offs = spread_offsets(spread)
    stats = [monster_stats(em_id, max(0, nando_hp + o), max(0, nando_at + o),
                           max(0, nando_etc + o), category) for o in offs]
    if any(s is None for s in stats):
        return (T("with this row spread the rows can go past 127, the end of "
                "the game's table"))
    hp = T("HP x") + _span(min(s.hp_mult for s in stats),
                        max(s.hp_mult for s in stats))
    if stats[0].hp_cut:
        hp += " x0.55"
    if stats[0].est_hp is not None:
        hp += " = " + _span(min(s.est_hp for s in stats),
                            max(s.est_hp for s in stats), "{:,}") + T(" HP")
    out = (T("{0}  ·  attack x", hp)
           + _span(min(s.atk_mult for s in stats), max(s.atk_mult for s in stats))
           + T("  ·  damage taken x")
           + _span(min(s.dmg_mult for s in stats), max(s.dmg_mult for s in stats)))
    varies = len(offs) > 1
    if size is not None:
        out += "  ·  " + size_text(size, size_param)
        r = size_range(size_param)
        varies = varies or (r is not None and r != (0, 0))
    if varies:
        out += T("  (varies each hunt)")
    return out


def monster_problems(slot, m, quest_map):
    """Warnings for one monster block (a dict with Type + the block fields)."""
    em = m["Type"]
    if not em:
        return []
    who = T("monster {0}: {1}", slot + 1, mon_name(em))
    out = []
    if m["Num"] == 0:
        out.append(T("{0} has count 0, so it won't appear", who))
    elif m["Size"] == 0:
        out.append(T("{0} has size 0%", who))
    pts = spawn_points(em, quest_map)
    if pts is not None and m["Starttype"] >= len(pts):
        out.append(T("{0} has no spawn type {1} on {2} (the game lists "
                     "0–{3}), so it may start in the wrong place or crash "
                     "the game",
                     who, m['Starttype'], map_name(quest_map), len(pts) - 1))
    if size_range(m["Sizeparam"]) is None:
        out.append(T("{0}: size spread {1} reads past the game's table "
                     "(0–{2})",
                     who, m['Sizeparam'], len(SIZE_SPREAD) - 1))
    if m["Stamina"] not in STAMINA:
        out.append(T("{0}: stamina {1} isn't used by any of the game's "
                     "quests (they use 0–3), so the monster's table may not "
                     "have that row",
                     who, m['Stamina']))
    return out


# ---------------------------------------------------------- category flags

def flag_label(bit):
    b = FLAG_BITS[bit]
    if b["name"]:
        return T(b["name"])
    if b["count"]:
        return T("unknown, set on {0} base quests", b['count'])
    return T("unknown, unused by base quests")


def category_summary(cat):
    """One-liner: named bits by name, the rest as hex masks."""
    known, other = [], []
    for b in range(64):
        if cat >> b & 1:
            name = FLAG_BITS[b]["name"] if b < 32 else None
            (known if name else other).append(T(name) if name else f"0x{1 << b:X}")
    parts = known + ([T("unlabeled {0}", ' '.join(other))] if other else [])
    return "; ".join(parts) if parts else T("no flags")


# ------------------------------------------------------- stage legality

def stage_legal(em_id, quest_map):
    """True/False if known, None if there's no data for the monster/map."""
    stages = PLACEMENT.get(em_id)
    internal = MAP_TO_INTERNAL.get(quest_map)
    if stages is None or internal is None:
        return None
    return internal in stages


def legality_warnings(monsters, quest_map):
    """monsters: iterable of (slot, em_id). The RPX placement table
    (0x101F9C80) has no spawn data for these monster/map pairs; slot 0
    without data crashes the game at quest load."""
    out = []
    for slot, em_id in monsters:
        if em_id and stage_legal(em_id, quest_map) is False:
            sev = (T("WILL CRASH at quest load") if slot == 0
                   else T("may crash or misbehave"))
            out.append(T("monster {0}: {1} has no spawn data for {2} — {3}", slot + 1, mon_name(em_id), map_name(quest_map), sev))
    return out


# --------------------------------------------------------- supply crate

# --------------------------------------------------------- quest groups
# Where a base-game quest shows up, from its quest number.
QUEST_GROUPS = ("Village", "Port", "Event", "Arena", "Moga Woods")


def quest_group(quest_no):
    if quest_no < 1000:
        return "Moga Woods"          # training and Moga Woods free roam
    if quest_no < 11000:
        return "Village"
    if quest_no < 20000:
        return "Port"
    if 20100 <= quest_no < 39000:
        return "Event"               # the game's event-quest numbers
    if 60000 <= quest_no < 62000:
        return "Arena"               # Grudge Matches and Challenge Quests
    return "Other"


def quest_rank(quest_no):
    """0 low / 1 high / 2 G rank from the quest number, None when the
    number doesn't say (Moga Woods, Grudge and Challenge quests)."""
    return next((r for lo, hi, r in _RANK_BY_NO if lo <= quest_no < hi), None)


def supp_set_items(supp_set_no):
    """[(item id, qty)] in a crate, per-hunter duplicates collapsed, or
    None when the game has no such crate."""
    items = SUPP_SETS.get(supp_set_no)
    if items is None:
        return None
    seen, order = set(), []
    for iid, qty in items:
        if (iid, qty) not in seen:
            seen.add((iid, qty))
            order.append((iid, qty))
    return order


def supp_set_summary(supp_set_no):
    """Start-of-quest supply crate (quest/support/suppNNN.supp)."""
    if supp_set_no == 0:
        return T("(no supply crate)")
    order = supp_set_items(supp_set_no)
    if order is None:
        return T("(no supp{0:03d}.supp in the game)", supp_set_no)
    return ", ".join(f"{item_name(i)} x{q}" for i, q in order) or T("(empty)")


# Items in over 80% of crates (First-aid Med, Ration, Map, Torch, ...): the
# picker leaves them out so each entry shows what sets that crate apart.
_CRATE_BASICS = None


def _crate_basics():
    global _CRATE_BASICS
    if _CRATE_BASICS is None:
        crates = [{i for i, _ in v} for v in SUPP_SETS.values() if v]
        count = {}
        for c in crates:
            for i in c:
                count[i] = count.get(i, 0) + 1
        _CRATE_BASICS = {i for i, n in count.items() if n > 0.8 * len(crates)}
    return _CRATE_BASICS


def supp_set_label(n, shown=4):
    """One line for the crate picker: the quests that use the crate, then
    the items that set it apart from the usual basics."""
    if n == 0:
        return T("no supply crate")
    items = SUPP_SETS.get(n)
    if items is None:
        return T("no such crate in the game")
    if not items:
        return T("empty crate")
    users = [_title(u) for u in SUPP_USERS.get(n, [])]
    who = (users[0] + (f" +{len(users) - 1}" if len(users) > 1 else "")
           if users else T("no base quest"))
    extra, seen = [], set()
    for i, q in items:
        if i not in _crate_basics() and i not in seen:
            seen.add(i)
            extra.append(item_name(i) + (f" x{q}" if q > 1 else ""))
    what = ", ".join(extra[:shown]) + (T(" +{0} more", len(extra) - shown)
                                       if len(extra) > shown else "")
    return f"{who} · {what or T('basics only')}"


# How the crate reaches the hunters (game code, US v1.3; EU identical;
# checked in-game). At the start (0x0216BAE0) the box gets crate
# slots 0-39, slots 0-7, or nothing, from the quest's rank and SuppTimeFlag.
# Slots, not items: many crates leave some of slots 0-7 empty (Field Trip's
# set 155 starts with just Map and Torch). The rank comes from the quest
# NUMBER (0x0216BA84), or "arena" when HagiNo is 3. Later deliveries:
# SuppTimeFlag 1 on the timed schedule below, off when HagiNo is 0
# (0x0216D140); SuppTimeFlag 2 after 2 minutes; and, with any flag, once
# SuppEnemyNum x SuppEnemyType are hunted (0x02175F6C).
#
# Timed schedule: table 0x101C5154[time limit // 5] (0x0216BC68), entries
# (minutes left on the clock, chance out of 128). At each the game rolls once
# (0x0216D604); the first hit delivers the rest. Every vanilla quest with a
# timed delivery is 50 minutes long (schedule 10: 3, 6, 9, 12, 15 minutes in,
# the last one certain). Other lengths can end without a delivery, and
# schedules 0, 1 and 12 are empty. 13+ reads past the table.
SUPPLY_SCHEDULES = [
    [], [],
    [(8, 32), (6, 48), (4, 16)],
    [(13, 8), (10, 32), (7, 48), (4, 16)],
    [(18, 8), (15, 32), (12, 32), (9, 32), (6, 16)],
    [(22, 4), (19, 16), (16, 32), (13, 32), (10, 32), (7, 16), (4, 8)],
    [(27, 2), (24, 8), (21, 6), (18, 32), (15, 32), (12, 32), (9, 16), (6, 8)],
    [(31, 2), (28, 4), (25, 8), (22, 16), (19, 16), (16, 32), (13, 32),
     (10, 32), (7, 16), (4, 8)],
    [(36, 2), (33, 2), (30, 4), (27, 8), (24, 8), (21, 16), (18, 32),
     (15, 32), (12, 32), (9, 16), (6, 8)],
    [(42, 2), (39, 2), (36, 4), (33, 4), (30, 8), (27, 8), (24, 16),
     (21, 32), (18, 32), (15, 32), (12, 16), (9, 16), (6, 8)],
    [(47, 8), (44, 16), (41, 32), (38, 64), (35, 128)],
    [(52, 2), (49, 2), (46, 4), (43, 4), (40, 8), (37, 8), (34, 16),
     (31, 16), (28, 16), (25, 32), (22, 32), (19, 32), (16, 16), (13, 16),
     (10, 16), (7, 8), (4, 8)],
    [],
]


def supply_schedule(time_min):
    """([(minute into the quest, chance %)], chance % it never comes), or
    None when the time limit reads past the game's table."""
    i = time_min // 5
    if i >= len(SUPPLY_SCHEDULES):
        return None
    rolls, never = [], 1.0
    for left, c in SUPPLY_SCHEDULES[i]:
        rolls.append((max(0, time_min - left), 100 * c / 128))
        never *= 1 - c / 128
    return rolls, 100 * never


def _pct(x):
    return f"{int(x + 0.5)}%" if x >= 1 or x == 0 else "<1%"


SUPP_TIME = {0: T("Full crate at the start"),
             1: T("By rank; the rest later, on a random timer"),
             2: T("First 8 slots; the rest after 2 minutes"),
             3: T("By rank; the rest only from the hunt delivery")}
HAGI = {0: T("Low rank: no timed delivery"), 1: T("High rank"), 2: T("G rank"),
        3: T("Arena: full crate, no deliveries"), 4: T("Multi-monster hunts")}
_RANK_BY_NO = [(1000, 1600, 0), (1600, 2000, 1), (2000, 2600, 0),
               (2600, 11000, 1), (11000, 11300, 0), (11300, 11600, 1),
               (11600, 12000, 2), (12000, 12300, 0), (12300, 12600, 1),
               (12600, 12900, 2), (20100, 20200, 0), (20200, 20300, 1),
               (20300, 39000, 2)]
RANK_NAMES = (T("low rank"), T("high rank"), T("G rank"), T("arena"))


def supply_rank(quest_no):
    """0 low / 1 high / 2 G rank, as the crate code reads a quest number."""
    return next((r for lo, hi, r in _RANK_BY_NO if lo <= quest_no < hi), 0)


def _items_text(pairs):
    seen, order = set(), []
    for iid, qty in pairs:          # collapse the per-hunter duplicates
        if (iid, qty) not in seen:
            seen.add((iid, qty))
            order.append((iid, qty))
    return ", ".join(f"{item_name(i)} x{q}" for i, q in order)


def supply_plan(quest_no, set_no, flag, hagi, enemy_type, enemy_num,
                time_min=50):
    """(lines, problems): what the box holds at the start and what comes
    later, as the game code reads these fields."""
    if set_no == 0:
        return [T("No supply crate.")], []
    items = SUPP_SETS.get(set_no)
    if items is None:
        return [], [T("there is no supp{0:03d}.supp in the game", set_no)]
    slots = SUPP_SLOTS.get(set_no, list(range(len(items))))
    r = 3 if hagi == 3 else supply_rank(quest_no)
    if flag == 2:
        start = 8
    elif r in (0, 3):
        start = 40
    elif r == 1:
        start = 40 if flag == 0 else 8
    else:
        start = 40 if flag == 0 else 0
    first = [it for it, sl in zip(items, slots) if sl < start]
    held_back = len(first) < len(items)
    lines = [T("Quest {0} counts as {1}", quest_no, RANK_NAMES[r])
             + (T(" (HagiNo 3).") if r == 3 else T(" (from its number)."))]
    if not held_back:
        lines.append(T("At the start: the whole crate."))
    elif first:
        lines.append(T("At the start: {0} only (crate slots 1–8).", _items_text(first)))
    else:
        lines.append(T("At the start: nothing."))
    later, problems = [], []
    if r != 3:
        if flag == 1 and hagi & 0xFF:
            sched = supply_schedule(time_min)
            if sched is None:
                problems.append(T("with a {0}-minute time limit the "
                                  "delivery timer reads past the end of the "
                                  "game's schedule table",
                                  time_min))
            elif not sched[0]:
                if held_back:
                    problems.append(T("with a {0}-minute time limit the game "
                                      "has no delivery schedule, so the timed "
                                      "delivery never comes",
                                      time_min))
            else:
                rolls, never = sched
                mins = ", ".join(str(m) for m, _ in rolls[:-1])
                mins = (T("{0} or {1}", mins, rolls[-1][0]) if mins
                        else str(rolls[-1][0]))
                odds = " / ".join(_pct(c) for _, c in rolls)
                txt = (T("on a random timer, {0} minutes in (chance at "
                         "each: {1})",
                         mins, odds))
                if never > 0:
                    txt += T("; in {0} of runs it never comes", _pct(never))
                    if held_back:
                        problems.append(
                            T("with a {0}-minute time limit the timed "
                              "delivery never comes in {1} of runs (only "
                              "50-minute quests are certain to get it)",
                              time_min, _pct(never)))
                later.append(txt)
        if flag == 2:
            later.append(T("after 2 minutes"))
    if enemy_num and enemy_type:
        later.append(T("after {0} {1} {2} hunted", enemy_num, mon_name(enemy_type), 'is' if enemy_num == 1 else 'are'))
    if later:
        lines.append((T("The rest arrives ") if held_back else T("Deliveries: "))
                     + T("; also ").join(later) + ".")
    if held_back and not later:
        problems.append(T("the rest of the supply crate is never delivered"))
    if enemy_num and not enemy_type:
        problems.append(T("the hunt delivery has a count but no monster"))
    return lines, problems


START_PARAM = {0: T("Base camp"), 1: T("Random area (main hunting maps)"),
               2: T("Fixed area (Ruins, Sacred Land, Tainted Sea)")}
_START_KIND = {1: T("random start"), 2: T("fixed start area")}
ENEMY_LV = {0: T("Low rank (village)"), 1: T("Low rank (hub)"),
            2: T("High rank (village)"), 3: T("High rank (hub)"), 4: T("G rank")}


def start_text(quest_map, start_param):
    """'camp 20%, area 1 15%, …' for this map and StartParam."""
    per = START_AREAS.get(quest_map)
    if not per or not 0 <= start_param < len(per):
        return T("base camp (the game has no list for this value)")
    pairs = per[start_param]
    if len(pairs) == 1:
        a = pairs[0][0]
        return (T("always base camp") if a == 0
                else T("always {0}", area_text(quest_map, a)))
    return ", ".join(f"{area_text(quest_map, a)} {w}%" for a, w in pairs)


def _start_maps(start_param):
    """Maps where this StartParam starts the hunters away from base camp."""
    return [m for m, per in sorted(START_AREAS.items())
            if 0 <= start_param < len(per) and per[start_param] != [[0, 100]]]


def start_warning(quest_map, start_param):
    """Why this StartParam does nothing on this map (the hunters still start
    at base camp), or None when it works here or is 0."""
    if start_param == 0 or quest_map in _start_maps(start_param):
        return None
    where = [map_name(m) for m in _start_maps(start_param)]
    if not where:
        return T("No map uses this value, so it's the same as 0.")
    kind = _START_KIND.get(start_param, T("start list for this value"))
    text = (T("{0} has no {1}, so this is the same as 0", map_name(quest_map), kind)
            if quest_map in START_AREAS else T("this is the same as 0"))
    text += (T(". It only changes the start on ")
             + (", ".join(where[:-1]) + T(" and ") + where[-1]
                if len(where) > 1 else where[0]))
    return text + "."


# ------------------------------------------------- who can join a quest
# SpecialFlag only picks the line the quest board shows (the game's Quest
# message 42 + flag; 28 and up shows nothing). SpecialCondition and
# SpecialCondition2 are the rules the game checks, when the quest is started
# and when someone joins online: both index a 24-entry table (0x101C55F0).

Req = namedtuple("Req", "hr players naked")
NO_REQ = Req(None, 4, False)
COND_COUNT = 24

REQ_TEXT = (
    [T("None.")]
    + [T("Must be HR {0} or higher to initiate/join.", n) for n in range(1, 9)]
    + [T("Must be HR {0} or higher to join. Max participants: {1}", hr, p)
       for p in (1, 2, 4) for hr in (3, 6, 8)]
    + [T("Must remove all armor and talismans to initiate/join."),
       T("Must be HR 3 or higher to join. No armor or talismans."),
       T("Must be HR 6 or higher to join. No armor or talismans.")]
    + [T("Must bring Cha-Cha & Kayamba.")] * 2
    + [T("Must bring Cha-Cha, Kayamba & Unfortunate Mask (on Kayamba).")] * 2
    + [T("No HR restrictions. Max participants: {0}", p) for p in (1, 2, 4)])

# What each line claims, to compare against the rules. The Cha-Cha lines
# claim nothing these rules can check (the game enforces those elsewhere).
REQ_CLAIMS = (
    [NO_REQ, NO_REQ] + [Req(n, 4, False) for n in range(2, 9)]
    + [Req(hr, p, False) for p in (1, 2, 4) for hr in (3, 6, 8)]
    + [Req(None, 4, True), Req(3, 4, True), Req(6, 4, True)]
    + [NO_REQ] * 4
    + [Req(None, p, False) for p in (1, 2, 4)])
assert len(REQ_TEXT) == len(REQ_CLAIMS) == 28
_NO_AUTO_TEXT = {1, 21, 22, 23, 24}   # never picked automatically


def req_text(flag):
    if 0 <= flag < len(REQ_TEXT):
        return REQ_TEXT[flag]
    return T("(nothing shown)")


def cond_name(v):
    if v == 0:
        return T("No rule")
    if 1 <= v <= 11:
        return T("Online players can't join")
    if v == 12:
        return T("No armor or talismans")
    if 13 <= v <= 15:
        return T("Max {0} players", v - 12) if v > 13 else T("Max 1 player")
    if 16 <= v < COND_COUNT:
        return T("HR {0} or higher", v - 14)
    return T("past the end of the game's table")


def rules_of(conds):
    """The combined effect of the two rule values."""
    hr = max((c - 14 for c in conds if 16 <= c < COND_COUNT), default=None)
    players = min((c - 12 for c in conds if 13 <= c <= 15), default=4)
    return Req(hr, players, 12 in conds)


def describe_req(req):
    parts = []
    if req.hr:
        parts.append(T("HR {0}+", req.hr))
    if req.players < 4:
        parts.append(T("max {0} players", req.players) if req.players > 1
                     else T("max 1 player"))
    if req.naked:
        parts.append(T("no armor or talismans"))
    return ", ".join(parts) or T("no limits")


def text_for_rules(conds, current):
    """The board-text value for these rules: current if it already matches,
    else the first matching line, else None (no line describes them)."""
    want = rules_of(conds)
    if 0 <= current < len(REQ_CLAIMS) and REQ_CLAIMS[current] == want:
        return current
    return next((f for f, r in enumerate(REQ_CLAIMS)
                 if r == want and f not in _NO_AUTO_TEXT), None)


def requirement_problems(flag, cond1, cond2):
    """Plain-English problems with a quest's text/rules (empty = fine)."""
    out = []
    for i, c in enumerate((cond1, cond2), 1):
        if c >= COND_COUNT:
            out.append(T("rule {0} = {1} is past the end of the game's "
                         "table (0–{2}), so the game reads unrelated data",
                         i, c, COND_COUNT - 1))
        elif 1 <= c <= 11:
            out.append(T("rule {0} = {1}: nobody will be able to join this "
                         "quest online",
                         i, c))
    want = rules_of((cond1, cond2))
    if not 0 <= flag < len(REQ_CLAIMS):
        if want != NO_REQ:
            out.append(T("the board shows no requirement text, but the "
                         "rules are: {0}",
                         describe_req(want)))
    elif REQ_CLAIMS[flag] != want:
        out.append(T("the board says “{0}” but the rules are: {1}", REQ_TEXT[flag], describe_req(want)))
    return out


# --------------------------------------------------------------- invaders
# The Nora block (6 bytes after the monster blocks), as the game uses it
# (checked in-game):
# - Quest start (0x0216C798): rand%100 < NoraSetPer arms invasions for this
#   run, and NoraPerType becomes the per-attempt chance. Any NoraSetPer > 0
#   also shows the area as unstable (0x0216E56C). NoraPekko skips this roll.
# - The timer (0x0216EC34) waits until the field allows: no more than one
#   monster in the quest's monster list (sQuest+0xB050 -> +0x8644+0x2268), so
#   it starts again only once an invader is gone. Then every 2 minutes it
#   rolls the per-attempt chance. A hit picks a candidate by weight
#   (0x0216E868), skipping any the player's progress hasn't reached, and
#   lowers the chance by 20. A pick that is already one of the quest's
#   monsters is dropped (except on quests 11882 and 20318).
# - On a quest with a Qurupeco the game keeps one invader waiting in the
#   monster list from the quest start, and the Qurupeco's call brings it in,
#   whatever NoraPekko says. The waiting invader also blocks the timer, so on
#   those quests NoraPekko makes no visible difference. Without a Qurupeco,
#   NoraPekko just means no invaders.
# - At most NoraSetMax invaders, and never more than 3.
# - Nothing in the game reads NoraSetType.

INVADER_HARD_MAX = 3
QURUPECOS = {3, 51}                 # Qurupeco, Crimson Qurupeco


def invader_list(n):
    return INVADER_LISTS.get(n, {}).get("candidates", [])


def invader_used_by(n):
    return [quest_tag(u) for u in INVADER_LISTS.get(n, {}).get("used_by", [])]


def invader_list_label(n):
    """'Arzuros 70%, Pink Rathian 30%' for the list picker."""
    if n == 0:
        return T("none")
    if not 0 <= n < INVADER_LIST_COUNT:
        return T("past the end of the game's table")
    return (", ".join(f"{mon_name(c['em'])} {c['weight']}%"
                      for c in invader_list(n)) or "empty")


def invader_lines(n, category=0):
    """Two lines per candidate: chance, star gate and size, then strength."""
    out = []
    for c in invader_list(n):
        out.append(T("{0}: {1}% of picks · needs ★{2} unlocked · {3}", mon_name(c['em']), c['weight'], c['min_star'], size_text(c['Size'], c.get('Sizeparam', 0))))
        out.append("      " + stats_text(c["em"], c["Nando_hp"], c["Nando_at"],
                                         c["Nando_etc"], category,
                                         c.get("Nando2", 0)))
    return out


def invader_problems(per, per_type, set_max, table, pekko, quest_map,
                     main_ems):
    """Plain-English problems with a quest's invader settings (empty =
    fine). main_ems: the em-IDs in the quest's monster slots."""
    if not per and not pekko:
        return []                   # stable: the other fields do nothing
    out = []
    cands = invader_list(table)
    if not 0 <= table < INVADER_LIST_COUNT:
        out.append(T("invader list {0} is past the end of the game's table "
                     "(0–{1}), so the game reads unrelated data",
                     table, INVADER_LIST_COUNT - 1))
    elif not cands:
        out.append(T("invader list {0} is empty, so no invader can appear", table))
    if set_max == 0:
        out.append(T("max invaders is 0, so no invader can appear"))
    if per and not pekko and per_type == 0:
        out.append(T("the chance per attempt is 0%, so no invader can appear"))
    if pekko and not QURUPECOS & set(main_ems):
        out.append(T("the 2-minute timer is skipped (NoraPekko) and the quest "
                   "has no Qurupeco to call invaders, so none can appear"))
    if pekko and not per:
        out.append(T("NoraPekko is on with a start chance of 0; the game's own "
                   "Qurupeco quests all use 100 (0 is untested)"))
    total = len(main_ems) + min(set_max, INVADER_HARD_MAX)
    if cands and total > 5:
        out.append(T("{0} quest monsters + up to {1} invaders is more than "
                     "the 5 monster slots; the game's own quests never go "
                     "past 5 (may crash)",
                     len(main_ems), min(set_max, INVADER_HARD_MAX)))
    for c in cands:
        name = mon_name(c["em"])
        if stage_legal(c["em"], quest_map) is False:
            out.append(T("invader {0} has no spawn data for {1} — may crash "
                         "when it arrives",
                         name, map_name(quest_map)))
        if c["em"] in main_ems:
            out.append(T("invader {0} is already one of the quest's "
                         "monsters, so the game drops it when it's picked",
                         name))
    return out


# ------------------------------------------------------------ quest text
# Checked in-game (US): the game never wraps or scrolls quest
# text. A description line runs past the box's right edge, and lines past 7
# spill off the panel. The quest info header fits a 40-character name (the
# board list cuts names at about 23 with "…", the game's own included). The
# game's own text stays within 29 characters for names and 7 lines of at most
# 39 for descriptions, in all 5 languages.
NAME_MAX = 40
DESC_LINES = 7
DESC_LINE_MAX = 39
# The Japanese game's own text, in half-width characters (a kana or kanji is
# 2): the widest any of its base quests has. Seen in-game: a 31-wide line just
# fits, an 8th line falls out of the box. quest_format.JP_TEXT_MAX has the hard
# limits.
JP_NAME_MAX = 28
JP_DESC_LINE_MAX = 31


def text_width(s):
    """Half-width characters: ASCII and half-width kana 1, the rest 2."""
    return sum(1 if ord(c) < 0x80 or 0xFF61 <= ord(c) <= 0xFF9F else 2
               for c in s)


def _jp_text_problems(q):
    out = []
    w = text_width(q.get_string("name"))
    if w > JP_NAME_MAX:
        out.append(T("name is {0} half-width characters; the Japanese "
                     "game's own names have {1} at most, so it may be cut "
                     "off",
                     w, JP_NAME_MAX))
    lines = q.line_breaks(q.get_string("description")).split("\n")
    if len(lines) > DESC_LINES:
        out.append(T("description has {0} lines; the box is made for {1}", len(lines), DESC_LINES))
    long_ = [n for n, ln in enumerate(lines, 1)
             if text_width(ln) > JP_DESC_LINE_MAX]
    if long_:
        out.append(T("description line {0} {1} wider than any in the "
                     "Japanese game ({2} half-width characters), so it may "
                     "run past the box",
                     ', '.join(map(str, long_)), 'is' if len(long_) == 1 else 'are', JP_DESC_LINE_MAX))
    return out


def text_problems(q):
    """Quest text the game will show badly. Language slots with the same
    problem are reported once."""
    if q.japanese:
        return _jp_text_problems(q)
    found = {}                      # message -> [languages]
    for i, lg in enumerate(q.langs):
        name = q.get_string("name", lang=i)
        if len(name) > NAME_MAX:
            found.setdefault(T("name{{}} is {0} characters; the quest info "
                               "fits about {1}",
                               len(name), NAME_MAX), []).append(lg)
        lines = q.get_string("description", lang=i).split("\r\n")
        if len(lines) > DESC_LINES:
            found.setdefault(T("description{{}} has {0} lines; the box "
                               "shows {1} and the rest spills off the panel",
                               len(lines), DESC_LINES), []).append(lg)
        long_ = [n for n, ln in enumerate(lines, 1) if len(ln) > DESC_LINE_MAX]
        if long_:
            found.setdefault(
                T("description{{}} line {0} {1} over {2} characters; the "
                  "game doesn't wrap, so long lines can run past the box",
                  ', '.join(map(str, long_)), 'is' if len(long_) == 1 else 'are', DESC_LINE_MAX), []).append(lg)
    return [msg.format("" if len(lgs) == len(q.langs)
                       else f" [{', '.join(lgs)}]")
            for msg, lgs in found.items()]


# ------------------------------------------------------------ arena gear
# Gear sets use the save file's (equipment type, id) pairs: 1 chest, 2 arms,
# 3 waist, 4 legs, 5 head, 6 talisman, 7-19 weapons (12 unused).
_eq = _load("equipment_en.json")
EQUIP_TYPES = {int(k): v for k, v in _eq["types"].items()}
EQUIP_NAMES = {int(k): v for k, v in _eq["names"].items()}
CHARM_SKILLS = _eq["charm_skills"]
EQUIP_TYPES.update((int(k), n) for k, n in lang.NAMES.get("types", {}).items())
EQUIP_TYPES[6] = T("Talisman")
EQUIP_NAMES.update((int(k), _localized(int(k), EQUIP_NAMES[int(k)], n))
                   for k, n in lang.NAMES.get("equip", {}).items())
CHARM_SKILLS = lang.NAMES.get("skills", CHARM_SKILLS)
WEAPON_TYPES = sorted(t for t in EQUIP_TYPES if t >= 7)
BOWGUN_TYPES = (11, 13)          # these load shots from the ammo pouch
ARENA_KINDS = ((60000, 61000, T("Grudge Match")), (61000, 62000, T("Challenge")))
# The Arena Clerk's lists are fixed tables of quest numbers in the game code
# (0x10026FF4): Grudge Match 60000-60011, Challenge Quest 61000-61009. The
# Challenge list reads its quests from the quest4 event pack when it opens.
GRUDGE_LISTED = range(60000, 60012)
CHALLENGE_LISTED = range(61000, 61010)
CHALLENGE_PACK = "quest4"
ARENA_B_RANK = 1800              # the game adds a fixed B rank of 30:00
# The save folder's event packs. The Event Quests list reads quest1, quest2
# and quest3, in that order, when the game starts. In each pack it counts the
# filled slots (N) and reads slots 1..N, so a quest after an empty slot can
# fall past the end and not show. A pack that is a renamed copy of another
# (DlcPack.copied_from) is skipped whole.
SAVE_PACKS = ("quest1", "quest2", "quest3", "quest4")
EVENT_PACKS = ("quest1", "quest2", "quest3")
PACK_ROLES = {"quest1": T("event quests"), "quest2": T("event quests"),
              "quest3": T("event quests"), "quest4": T("Arena Challenge quests")}
# Number blocks the community event quests use (Capcom's own are 20102-20104,
# 20201-20210 and 20302-20324).
COMMUNITY_BLOCKS = ((20150, 20199, T("low rank")), (20250, 20299, T("high rank")),
                    (20350, 20399, T("G rank")))


# Items and gear only the Japanese game has are called DUMMY in the US/EU one,
# under the same numbers.
_jp_names = _load("jp_names.json")


def use_region(region):
    """Name the crossover tickets and gear when editing the Japanese game's
    quests; for the others they stay DUMMY, as in the game."""
    jp = region == "jp"
    for t, table, names in ((0, ITEMS, _jp_names["items"]),
                            *((int(t), EQUIP_NAMES[int(t)], n)
                              for t, n in _jp_names["gear"].items())):
        for i, name in names.items():
            table[int(i)] = (_own_names.get((t, int(i)), name) if jp
                             else "DUMMY")


# English for the texts of the Japanese game's quests: that game carries the
# US/EU quest files too (it never reads them), with the same quests under the
# same numbers. Project.english_texts reads them; nine event quests are DUMMY
# there and have our translation in jp_names.json. "English" stands for the
# picked language here, unless that is Japanese: then there is nothing to add.
_english = {}            # (quest number or None, field, Japanese text) -> English


def use_english(texts):
    """texts: [(quest number, {field: Japanese}, {field: English})]."""
    _english.clear()
    for no, ja, en in texts:
        en = _jp_names["quests"].get(str(no), en)
        for f, t in ja.items():
            e = en.get(f, "").strip()
            if t.strip() and e and e != "DUMMY":
                _english[no, f, t] = e
                _english.setdefault((None, f, t), e)      # copies of the quest


def english(q, field):
    """English for one of a Japanese quest's texts, or None: the quest is a
    US/EU one, or the text isn't the game's own."""
    if not q.japanese:
        return None
    t = q.get_string(field)
    return (_english.get((q.get("quest_no"), field, t))
            or _english.get((None, field, t)))


def quest_name(q):
    """The quest's name for lists and titles, in the picked language where
    there is one."""
    here = q.langs.index(lang.CODE) if lang.CODE in q.langs else 0
    return (english(q, "name") or q.get_string("name", here)
            or q.get_string("name"))


def equip_name(etype, eid):
    if not eid:
        return T("(none)")
    names = EQUIP_NAMES.get(etype)
    if names is None:
        return T("type {0} #{1}", etype, eid)
    return names[eid] if 0 <= eid < len(names) else f"#{eid}"


def equip_choices(etype):
    """[(id, name)] for a picker: the game's DUMMY slots and its display
    copies of DLC names are left out."""
    out = [(0, T("(none)"))]
    for i, n in enumerate(EQUIP_NAMES.get(etype, [])):
        if i and n not in ("DUMMY", "") and "(dup of" not in n \
                and not n.startswith("(None"):
            out.append((i, n))
    return out


def charm_skill_name(i):
    if not i:
        return T("(none)")
    return CHARM_SKILLS[i] if 0 <= i < len(CHARM_SKILLS) else T("skill #{0}", i)


def arena_kind(quest_no):
    for lo, hi, name in ARENA_KINDS:
        if lo <= quest_no < hi:
            return name
    return None


def clock(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}"


def arena_set_summary(gear):
    t, i = gear["equip"][0]
    return (f"{EQUIP_TYPES.get(t, T('no weapon'))}: {equip_name(t, i)}"
            if i else T("no weapon"))


def arena_pack_problem(quest_no, pack):
    """Challenge Quests only list from the quest4 event pack; Grudge Matches
    always come from the base game, so a pack copy never lists."""
    if not pack:
        return []
    if quest_no in GRUDGE_LISTED:
        return [T("Grudge Matches (60000–60011) always come from the base "
                  "game files, so #{0} in {1} won't show up in the game",
                  quest_no, pack)]
    if quest_no in CHALLENGE_LISTED and pack.lower() != CHALLENGE_PACK:
        return [T("Challenge Quests are read from the {0} pack, so #{1} in "
                  "{2} won't show up in the game",
                  CHALLENGE_PACK, quest_no, pack)]
    return []


def pack_problem(quest_no, pack):
    """Why a quest in this event pack won't show up in the game, or [].
    `pack` is the pack's file name; loose .quest files and packs under other
    names only get the arena checks."""
    if not pack:
        return []
    arena = arena_pack_problem(quest_no, pack)
    if arena or quest_no in CHALLENGE_LISTED:
        return arena
    p = pack.lower()
    if p == CHALLENGE_PACK:
        return [T("{0} only feeds the Arena's Challenge list (61000–61009), "
                  "so #{1} won't show up; event quests go in quest1, quest2 "
                  "or quest3",
                  CHALLENGE_PACK, quest_no)]
    return []


def copy_problem(pack, original):
    """Why nothing in a pack that is a renamed copy of `original` shows up."""
    return (T("{0} is a renamed copy of {1} (its header still says {2}), "
              "and the game skips the whole file",
              pack, original, original))


def community_block(quest_no):
    """The rank block a community event quest number is in, or None."""
    for lo, hi, rank in COMMUNITY_BLOCKS:
        if lo <= quest_no <= hi:
            return rank
    return None


def arena_problems(q):
    """Gear-set checks for the save dialog (pack_problem covers which pack
    an arena quest has to be in)."""
    out = []
    no = q.get("quest_no")
    if not q.arena_sets:
        return out
    kind = arena_kind(no)
    filled = [i for i, g in enumerate(q.arena_sets)
              if any(v for p in g["equip"] for v in p)]
    if filled and not kind:
        out.append(T("gear sets are filled in, but only Grudge Match "
                     "(60000-60999) and Challenge (61000-61999) quests hand "
                     "them out; #{0} is neither",
                     no))
    if not kind:
        return out
    if no not in GRUDGE_LISTED and no not in CHALLENGE_LISTED:
        out.append(T("the Arena Clerk only lists Grudge Matches 60000-60011 "
                     "and Challenge Quests 61000-61009, so #{0} won't show "
                     "up in the game",
                     no))
    for i, g in enumerate(q.arena_sets, 1):
        t, wid = g["equip"][0]
        if not wid:
            out.append(T("gear set {0} has no weapon", i))
        elif t in BOWGUN_TYPES and not any(n for _, n in g["ammo"]):
            out.append(T("gear set {0} is a bowgun with an empty ammo pouch", i))
        stacks = {}
        for item, num in g["pouch"]:
            if item and num:
                stacks[item] = stacks.get(item, 0) + 1
        dup = [item_name(it) for it, c in stacks.items() if c > 1]
        if dup:
            out.append(T("gear set {0} has {1} in more than one pouch slot; "
                         "the game merges them into one stack, capped at "
                         "what the pouch can hold",
                         i, ', '.join(dup)))
    s, a = q.get("arena_time_s"), q.get("arena_time_a")
    if s and a and s >= a:
        out.append(T("S rank time {0} isn't faster than A rank {1}", clock(s), clock(a)))
    if a and a > q.get("time_min") * 60:
        out.append(T("A rank time {0} is longer than the {1}-minute time "
                     "limit",
                     clock(a), q.get('time_min')))
    return out
