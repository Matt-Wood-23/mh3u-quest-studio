#!/usr/bin/env python3
"""MH3U base-game quest record (type 0x1BBFD18E, 'QTDS' magic, LE) —
offset-tracking parser + in-place editor library.

Format: facts/04_quest_schema.md. The same record format is used by the
base-game quests in quest00/01.arc (US and EU, 413/413 byte-identical
round-trip each) and by the DLC event quests in the quest1-4 save packs.
Every field's byte offset is recorded so records can be EDITED:

- scalars / monster blocks / reward records: patched in place (fixed size)
- strings (u32 len + utf8, 5 languages; Japanese game: 1, Shift-JIS): spliced — record length changes,
  which is safe because the loader parses sequentially (offsets already
  float with string lengths) and the ARC entry is re-sized on repack.

After any splice the record is re-parsed so all offsets stay valid.
"""
import struct

from .lang import T

NLANG = 5
LANGS = ["en", "fr", "de", "it", "es"]

# Quests of the Japanese game (MH3G HD Ver.) are the same record with ONE text
# per field, in Shift-JIS, with plain \n line breaks (412/412 of its base quests
# checked). The u32 5 after the magic is there too: a version, not the language
# count. Nothing in the record says which kind it is, so it is told apart by
# reading it (see _count_langs); no Japanese quest also reads as a Western one.
JP_LANGS = ["ja"]
JP_ENCODING = "cp932"
FORMAT_VERSION = 5
_TEXT_GAPS = (2, 2, 2, 6, 0, 0)     # bytes after each of the six text fields

# The Japanese game copies each text into a fixed space in the live quest
# (sQuest+0xB058: +0, +0x20, +0x60, +0xA0, +0xE4, +0x104..0x1DD) without
# checking its length; longer text overwrites what follows (seen in-game: wrong
# monster icons and quest type). Bytes, without the closing zero.
JP_TEXT_MAX = {"name": 29, "objective": 61, "sub_objective": 61,
               "failure": 61, "client": 31, "description": 217}

STRING_FIELDS = ["name", "objective", "sub_objective", "failure",
                 "client", "description"]

MON_FIELDS = ("Type", "Settype", "Starttype", "Num", "Nando_hp", "Nando_at",
              "Nando_etc", "Nando2", "Size", "Sizeparam", "Stamina")
MON_SLOTS = 5
MON_SIZE = 11

# Nando_hp/at/etc are ROW INDEXES into the RPX difficulty table (128 rows at
# 0x101F9E74), not percentages. 127 is the last row; higher values read past
# the table into unrelated data.
NANDO_FIELDS = ("Nando_hp", "Nando_at", "Nando_etc")
NANDO_MAX = 127

REWARD_SLOTS = 32          # per table; two tables (Reward1 = A, Reward2 = B)
REWARD_REGION = REWARD_SLOTS * 4 * 2   # 256 bytes, fixed capacity
REWARD_GIVEN = 8           # most rewards the game gives from one table

# Clr_Pattern (how objective records A/B combine — DTI rQuestData names)
CLR_PATTERNS = {0: T("single"), 1: T("A and B"), 2: T("A or B")}

# low u16 of ClrParam — objective record type (corpus-observed)
OBJ_TYPES = {
    0x0000: T("(none)"),       # hunt-all-main-monsters default
    0x0001: T("Hunt"),         # id = em-ID
    0x0002: T("Deliver"),      # id = item (1-based items.txt line)
    0x0081: T("Capture"),      # id = em-ID
    0x0101: T("Slay"),         # id = em-ID
    0x8101: T("Slay small"),   # id = em-ID (small monsters share the enum)
    0x0404: T("Repel"),        # siege: Lagiacrus/Ceadeus intro quests
    0x2515: T("Repel siege"),  # Jhen Mohran family (paired with a Slay B-record)
    0x4014: T("Repel siege"),  # Ceadeus "slay or repel"
    0x2000: T("Siege dmg?"),   # B-record on Jhen quests (num ~1000-1300)
}


class QuestFormatError(ValueError):
    pass


# The end block after the objectives (game reader 0x02077128): arena rank
# times, then the unlock rule. 21 bytes in every quest.
END_BLOCK = 21

# Arena block: the placed-monster list (em_set, 45-byte entries) and the gear
# sets (ac_equip, 172 bytes each). The game reads it only for the quest
# numbers in has_arena_block (0x02076C6C).
EM_SET_SIZE = 45
ARENA_SET_SIZE = 172
ARENA_EQUIP = 9      # (type, id): weapon, -, -, head, chest, waist, arms, legs, talisman
ARENA_SKILLS = 2     # talisman skills: (skill tree, points as s8)
ARENA_POUCH = 24     # (item, count)
ARENA_AMMO = 8       # (item, count)
ARENA_SLOT_NAMES = (T("Weapon"), "(unused)", "(unused)", T("Head"), T("Chest"),
                    T("Waist"), T("Arms"), T("Legs"), T("Talisman"))
# equipment type of each armor/talisman slot (save-file equipment enum)
ARENA_SLOT_TYPE = {3: 5, 4: 1, 5: 3, 6: 2, 7: 4, 8: 6}


def has_arena_block(quest_no):
    """Quest numbers whose record carries the placed-monster + gear lists:
    20100-20399 (event quests) and 60000-69999 (Grudge Match / Challenge)."""
    return 201 <= quest_no // 100 <= 203 or quest_no // 10000 == 6


# One placed monster (small monsters, fish, boulders). Little-endian in a
# quest record, big-endian in a base quest's quest_btl file.
_PLACED = "II" "B" "I" "BBB" "5B" "3f" "3f"
PLACED_FIELDS = ("Type", "Num", "b8", "u9", "Stay", "Area", "Mode",
                 "b16", "b17", "b18", "b19", "b20", "x", "y", "z",
                 "rx", "ry", "rz")


def unpack_placed(b, endian="<"):
    return dict(zip(PLACED_FIELDS, struct.unpack(endian + _PLACED, b)))


def pack_placed(m, endian="<"):
    return struct.pack(endian + _PLACED, *(m[f] for f in PLACED_FIELDS))


def unpack_arena_set(b):
    v = struct.unpack("<86H", b)
    pairs = [[v[2 * i], v[2 * i + 1]] for i in range(43)]
    return {"equip": pairs[0:9], "skills": pairs[9:11],
            "pouch": pairs[11:35], "ammo": pairs[35:43]}


def pack_arena_set(s):
    pairs = (list(s["equip"]) + list(s["skills"]) + list(s["pouch"]) +
             list(s["ammo"]))
    if len(pairs) != 43:
        raise QuestFormatError(T("gear set needs 9 + 2 + 24 + 8 entries"))
    flat = [int(x) for p in pairs for x in p]
    if any(not 0 <= x <= 0xFFFF for x in flat):
        raise QuestFormatError(T("gear set value outside 0-65535"))
    return struct.pack("<86H", *flat)


def skill_points(raw):
    """Talisman skill points are stored as a signed byte (254 = -2)."""
    return raw - 256 if 128 <= raw <= 255 else raw


def skill_raw(points):
    if not -128 <= points <= 127:
        raise QuestFormatError(T("skill points {0} outside -128..127", points))
    return points & 0xFF


def _texts_fit(d, nlang):
    """Does the record read right with `nlang` texts per field?"""
    pos = 8
    for gap in _TEXT_GAPS:
        for _ in range(nlang):
            if pos + 4 > len(d):
                return False
            pos += 4 + struct.unpack_from("<I", d, pos)[0]
        pos += gap
    # small-monster ids, category, monsters, invaders, rewards, money cluster
    return pos + 10 + MON_SLOTS * MON_SIZE + 6 + REWARD_REGION + 94 <= len(d)


def _count_langs(d):
    """5 for a Western record, 1 for a Japanese one."""
    return len(JP_LANGS) if not _texts_fit(d, NLANG) and _texts_fit(d, 1) else NLANG


class Quest:
    def __init__(self, data):
        self.data = bytearray(data)
        self.nlang = _count_langs(self.data)
        self._parse()

    @property
    def japanese(self):
        """A quest of the Japanese game (one text per field, Shift-JIS)."""
        return self.nlang == len(JP_LANGS)

    @property
    def langs(self):
        return JP_LANGS if self.japanese else LANGS

    @property
    def encoding(self):
        return JP_ENCODING if self.japanese else "utf8"

    def line_breaks(self, text):
        """`text` with the line breaks this game's quests use."""
        text = text.replace("\r\n", "\n")
        return text if self.japanese else text.replace("\n", "\r\n")

    # ------------------------------------------------------------- parse

    def _parse(self):
        d = self.data
        if bytes(d[:4]) != b"QTDS":
            raise QuestFormatError(T("bad magic {0!r}", bytes(d[:4])))
        self._scalar = {}   # name -> (offset, struct fmt)
        self._str_off = {}  # field -> [offset of u32 len prefix] * nlang
        self.val = {}       # parsed values (display convenience)
        pos = 4

        def u(fmt):
            nonlocal pos
            (v,) = struct.unpack_from(fmt, d, pos)
            pos += struct.calcsize(fmt)
            return v

        def scalar(name, fmt):
            nonlocal pos
            self._scalar[name] = (pos, fmt)
            self.val[name] = u(fmt)

        def strs(name):
            nonlocal pos
            offs, vals = [], []
            for _ in range(self.nlang):
                offs.append(pos)
                n = u("<I")
                vals.append(bytes(d[pos:pos + n]))
                pos += n
            self._str_off[name] = offs
            self.val[name] = vals

        if u("<I") != FORMAT_VERSION:
            raise QuestFormatError(T("format version != 5"))
        strs("name")
        scalar("quest_no", "<H")
        strs("objective")
        scalar("star", "B")
        scalar("map", "B")
        strs("sub_objective")
        scalar("time_min", "<H")
        strs("failure")
        # The header mirrors rQuestData's DTI order exactly (failure ptrs end
        # at +0x1AB, then these three u16s, then client/description ptrs).
        scalar("special_flag", "<H")    # DTI SpecialFlag u16 (+0x1AC)
        scalar("special_cond", "<H")    # DTI SpecialCondition (+0x1AE)
        scalar("special_cond2", "<H")   # DTI SpecialCondition2 (+0x1B0)
        strs("client")
        strs("description")
        scalar("main_zako1", "B")
        scalar("main_zako2", "B")
        # DTI Category u64 (+0x1E0; game code tests bits of the low word at
        # +0x1E4). Bits 0x10 / 0x100000 = monster HP x0.55. Verified against
        # a live dump: file 05 00 01 01 00 00 00 00 -> live 0x0000000001010005.
        scalar("category", "<Q")

        self._mon_off = []
        self.monsters = []
        for _ in range(MON_SLOTS):
            self._mon_off.append(pos)
            self.monsters.append(dict(zip(MON_FIELDS, d[pos:pos + MON_SIZE])))
            pos += MON_SIZE

        # Nora block = invaders (DTI names, 6 x u8): SetPer != 0 = unstable,
        # SetMax = max invaders, SetTable = invader list 0x101EBE5C[n]
        scalar("nora_set_per", "B")
        scalar("nora_per_type", "B")
        scalar("nora_set_type", "B")
        scalar("nora_set_max", "B")
        scalar("nora_set_table", "B")
        scalar("nora_pekko", "B")

        # Reward region: FIXED 256 bytes = 64 x 4B slots holding the two
        # tables INTERLEAVED: even slots = Reward1 (table A), odd slots =
        # Reward2 (table B). The game's reader (0x02076F2C) reads slot pairs
        # into Reward1[i] (+0x290) and Reward2[i] (+0x310), i = 0..31.
        # Slot = [item u16][num u8][per u8]; each table ends at its own first
        # id==0 slot (every game quest: no line after a gap, totals 100 %).
        self._rewards_start = pos
        if pos + REWARD_REGION + 94 > len(d):
            raise QuestFormatError(
                T("record too short for reward+tail cluster ({0} bytes, "
                  "tail starts {1})",
                  len(d), pos))
        self.reward1, self.reward1_after_gap = self._parse_reward_table(1)
        self.reward2, self.reward2_after_gap = self._parse_reward_table(2)
        pos += REWARD_REGION

        # money / settings / zako / objective cluster: fixed offsets from
        # here on. Names and widths follow the game's own reader (0x02076D10)
        # and writer (0x02077354), which store into the DTI fields below.
        self._money_off = pos
        scalar("contract", "<i")        # Contract (fee)
        scalar("reward_money", "<i")    # Reward (zenny)
        scalar("penalty", "<i")         # Penalty (== ceil(reward/3))
        scalar("main_hrp", "<i")        # MainHRPoint
        scalar("failure_hrp", "<i")     # FailureHRPoint
        scalar("hagi_no", "B")          # HagiNo (0-4)
        scalar("prog_no", "B")          # ProgNo (0 except 14 quests)
        scalar("enemy_lv", "B")         # EnemyLv (0-4)
        scalar("demo_no", "B")          # DemoNo: intro cutscene, 0 = none
        scalar("item_set_no", "<H")     # ItemSetNo (0 in every base quest)
        scalar("supp_set_no", "<H")     # SuppSetNo: start crate suppNNN.supp
        scalar("supp_time_flag", "<H")  # SuppTimeFlag (0-3)
        scalar("supp_enemy_type", "<H") # SuppEnemyType
        scalar("supp_enemy_num", "<H")  # SuppEnemyNum
        scalar("start_param", "<H")     # StartParam (0-2)
        scalar("ren_pattern", "<H")     # Ren_pattern (0-8)
        scalar("rannyu_limite", "<H")   # Rannyu_limite (0 in every base quest)
        scalar("zako_ptr", "<I")        # ZakoDataPtr (0 / 0x908)
        scalar("zako_nando_hp", "<I")   # live 608
        scalar("zako_nando_at", "<I")   # live 612
        scalar("zako_nando_etc", "<I")  # live 616
        scalar("zako_param1", "<H")     # live 620
        scalar("zako_id1", "<H")        # live 622
        scalar("zako_num1", "<H")       # live 624
        scalar("zako_param2", "<H")     # live 626
        scalar("zako_id2", "<H")        # live 628
        scalar("zako_num2", "<H")       # live 630
        scalar("zako_ptr2", "<I")       # written from ZakoDataPtr again
        scalar("enemy_box_type", "<I")  # EnemyBoxType (2-4)
        # objective records (DTI: Clr_Pattern, ClrParam/Id/Num A+B)
        scalar("clr_pattern", "<H")     # live 636: see CLR_PATTERNS
        scalar("obj1_param", "<I")      # live 640: low u16 = type, OBJ_TYPES
        scalar("obj1_id", "<H")         # live 644: em-ID / item id per type
        scalar("obj1_num", "<h")        # live 646
        scalar("obj2_param", "<I")      # live 648
        scalar("obj2_id", "<H")         # live 652
        scalar("obj2_num", "<h")        # live 654
        # end block: arena rank times (seconds) and the unlock rule
        # (counters per openSource bit; shown when the sum over openFlag's
        # bits reaches openNum)
        if pos + END_BLOCK <= len(d):
            scalar("arena_time_s", "<H")    # ArenaTimeS
            scalar("arena_time_a", "<H")    # ArenaTimeA
            scalar("open_flag", "<Q")       # openFlag
            scalar("open_source", "<Q")     # openSource
            scalar("open_num", "B")         # openNum
        self._rest_off = pos
        self._parse_arena(pos)

    def _parse_arena(self, pos):
        """em_set + ac_equip lists. self.arena_sets stays empty when the
        quest number has no arena block or the bytes don't fit one."""
        d = self.data
        self.em_set_count = 0
        self.arena_sets = []
        self._ac_off = None
        self.arena_end = None
        if "open_num" not in self._scalar or not has_arena_block(
                self.get("quest_no")):
            return
        try:
            (ne,) = struct.unpack_from("<I", d, pos)
            p = pos + 4 + ne * EM_SET_SIZE
            (na,) = struct.unpack_from("<I", d, p)
        except struct.error:
            return
        end = p + 4 + na * ARENA_SET_SIZE
        if ne > 1000 or na > 64 or end > len(d):
            return
        self.em_set_count = ne
        self._em_off = pos + 4
        self._ac_off = p + 4
        self.arena_sets = [unpack_arena_set(bytes(
            d[self._ac_off + i * ARENA_SET_SIZE:
              self._ac_off + (i + 1) * ARENA_SET_SIZE])) for i in range(na)]
        self.arena_end = end

    def _reward_slot(self, table, i):
        """Byte offset of line i (0-31) of reward table 1 (A) or 2 (B)."""
        return self._rewards_start + (2 * i + table - 1) * 4

    def _parse_reward_table(self, table):
        """(lines, lines after the first gap). The table ends at its first
        empty line; lines after it are kept apart (warned about, cleared on
        save) — no game quest has any."""
        lines, after, gap = [], [], False
        for i in range(REWARD_SLOTS):
            rec = struct.unpack_from("<HBB", self.data,
                                     self._reward_slot(table, i))
            if rec[0] == 0:
                gap = True
            elif gap:
                after.append(rec)
            else:
                lines.append(rec)
        return lines, after

    # ----------------------------------------------------------- getters

    def get(self, name):
        off, fmt = self._scalar[name]
        return struct.unpack_from(fmt, self.data, off)[0]

    def get_string(self, field, lang=0, decode=True):
        raw = self.val[field][lang]
        return raw.decode(self.encoding, "replace") if decode else raw

    def to_bytes(self):
        return bytes(self.data)

    @property
    def rewards(self):
        """Both tables, Reward1 first (legacy accessor)."""
        return self.reward1 + self.reward2

    # ----------------------------------------------------------- setters

    def set(self, name, value):
        off, fmt = self._scalar[name]
        struct.pack_into(fmt, self.data, off, value)
        self.val[name] = value

    def set_string(self, field, text, langs=None):
        """text: str or bytes; langs: indexes into self.langs (None = all).
        Splices the length-prefixed string(s), then re-parses so all offsets
        stay valid."""
        enc = text if isinstance(text, bytes) else self._encode(field, text)
        new = struct.pack("<I", len(enc)) + enc
        langs = range(self.nlang) if langs is None else langs
        for lang in sorted(langs, reverse=True):  # back-to-front keeps offsets valid
            off = self._str_off[field][lang]
            old_len = struct.unpack_from("<I", self.data, off)[0]
            self.data[off:off + 4 + old_len] = new
        self._parse()

    def _encode(self, field, text):
        if not self.japanese:
            return text.encode("utf8")
        text = self.line_breaks(text)
        bad = []
        for c in dict.fromkeys(text):
            try:
                c.encode(JP_ENCODING)
            except UnicodeEncodeError:
                bad.append(c)
        if bad:
            raise QuestFormatError(
                T("{0}: the Japanese game's text has no {1} (no accented "
                  "letters or emoji)",
                  field.replace('_', ' '), ' '.join(bad)))
        enc = text.encode(JP_ENCODING)
        if len(enc) > JP_TEXT_MAX[field]:
            raise QuestFormatError(
                T("{0} is {1} letters long (a kana or kanji counts as 2); "
                  "the Japanese game has room for {2}",
                  field.replace('_', ' '), len(enc), JP_TEXT_MAX[field]))
        return enc

    def set_monster(self, slot, **fields):
        off = self._mon_off[slot]
        for k, v in fields.items():
            if k not in MON_FIELDS:
                raise QuestFormatError(T("unknown monster field {0!r}", k))
            if not 0 <= int(v) <= 255:
                raise QuestFormatError(T("{0}={1} out of u8 range", k, v))
            self.data[off + MON_FIELDS.index(k)] = int(v)
        self.monsters[slot] = dict(zip(MON_FIELDS,
                                       self.data[off:off + MON_SIZE]))

    def clear_monster(self, slot):
        off = self._mon_off[slot]
        self.data[off:off + MON_SIZE] = bytes(MON_SIZE)
        self.monsters[slot] = dict(zip(MON_FIELDS, bytes(MON_SIZE)))

    def reward_capacity(self):
        """Lines per table (fixed region, tables interleaved)."""
        return REWARD_SLOTS

    def reward_problems(self):
        """Warnings about the reward tables, as text lines.

        The game's roll (0x02170F2C, called per table by 0x02171690) walks a
        table up to its first empty line: every 0 % line is given as a fixed
        reward, then up to REWARD_GIVEN rewards in all are rolled, each pick
        = rand % (the table's total) walked through the chances."""
        out = []
        for name, lines, after in (("A", self.reward1, self.reward1_after_gap),
                                   ("B", self.reward2, self.reward2_after_gap)):
            if after:
                out.append(T("Reward table {0}: {1} line(s) after an empty "
                             "line are never given (the game stops at the "
                             "first empty line). Changing the table clears "
                             "them.",
                             name, len(after)))
            fixed = sum(1 for _, _, p in lines if p == 0)
            if fixed > REWARD_GIVEN:
                out.append(T("Reward table {0} has {1} lines at 0 % (always "
                             "given), but the game has room for {2} rewards "
                             "per table: the extra ones overwrite other "
                             "rewards.",
                             name, fixed, REWARD_GIVEN))
            total = sum(p for _, _, p in lines)
            if total and total != 100:
                out.append(T("Reward table {0} adds up to {1} %: the game "
                             "picks out of the total, so each line's real "
                             "chance is its value / {2} (the game's own "
                             "quests use 100 %).",
                             name, total, total))
        return out

    def set_reward_table(self, table, records):
        """table: 1 (A, even slots) or 2 (B, odd slots). Writes the records
        into the table's 32 lines and zeroes every line after them, which
        also clears lines left after an earlier gap."""
        if table not in (1, 2):
            raise QuestFormatError(T("table must be 1 or 2"))
        records = [tuple(r) for r in records]
        if len(records) > REWARD_SLOTS:
            raise QuestFormatError(
                T("{0} reward records > {1} slots", len(records), REWARD_SLOTS))
        if any(r[0] == 0 for r in records):
            raise QuestFormatError(T("a reward line has item id 0 (that "
                                   "would end the table early)"))
        for i in range(REWARD_SLOTS):
            rec = records[i] if i < len(records) else (0, 0, 0)
            struct.pack_into("<HBB", self.data, self._reward_slot(table, i),
                             *rec)
        if table == 1:
            self.reward1, self.reward1_after_gap = records, []
        else:
            self.reward2, self.reward2_after_gap = records, []

    @property
    def has_placed(self):
        """Event and arena quests carry their small monsters themselves."""
        return self._ac_off is not None

    @property
    def placed(self):
        """The placed monsters of an event / arena quest, as 45-byte lines."""
        if self._ac_off is None:
            return []
        return [bytes(self.data[o:o + EM_SET_SIZE]) for o in range(
            self._em_off, self._em_off + self.em_set_count * EM_SET_SIZE,
            EM_SET_SIZE)]

    def set_placed(self, lines):
        if self._ac_off is None:
            raise QuestFormatError(T("this quest number has no monster list"))
        if any(len(ln) != EM_SET_SIZE for ln in lines):
            raise QuestFormatError(T("a placed monster is 45 bytes"))
        end = self._em_off + self.em_set_count * EM_SET_SIZE
        self.data[self._em_off - 4:end] = (struct.pack("<I", len(lines))
                                           + b"".join(lines))
        self._parse()

    def set_arena_set(self, i, gear):
        """Overwrite gear set i (a dict like unpack_arena_set returns)."""
        if self._ac_off is None or not 0 <= i < len(self.arena_sets):
            raise QuestFormatError(T("this quest has no gear set {0}", i + 1))
        o = self._ac_off + i * ARENA_SET_SIZE
        self.data[o:o + ARENA_SET_SIZE] = pack_arena_set(gear)
        self.arena_sets[i] = unpack_arena_set(bytes(
            self.data[o:o + ARENA_SET_SIZE]))

    def set_rewards(self, records):
        """Legacy shim: single list, split Reward1-first like the `rewards`
        property (first len(reward1) records -> table 1, rest -> table 2)."""
        n1 = len(self.reward1)
        self.set_reward_table(1, records[:n1] if len(records) >= n1
                              else records)
        self.set_reward_table(2, records[n1:] if len(records) >= n1 else [])

    # ----------------------------------------------------------- display

    def objectives(self):
        """Decoded objective records: (clr_pattern, [(type, param_hi, id,
        num), ...]) — one or two records, zero records dropped."""
        recs = []
        for k in ("obj1", "obj2"):
            param = self.get(f"{k}_param")
            t, hi = param & 0xFFFF, param >> 16
            i, n = self.get(f"{k}_id"), self.get(f"{k}_num")
            if param or i or n:
                recs.append((t, hi, i, n))
        return self.get("clr_pattern"), recs

    def objective_text(self, mon_name=None, item_name=None):
        """Human summary of the decoded objective, e.g. 'Hunt 2 x em012'.
        mon_name/item_name: optional id->str resolvers."""
        pattern, recs = self.objectives()
        if not recs:
            return T("(default: hunt all main monsters)")
        parts = []
        for t, hi, i, n in recs:
            verb = OBJ_TYPES.get(t, T("type 0x{0:x}", t))
            if t == 2:
                tgt = item_name(i) if item_name else T("item {0}", i)
            elif t in (1, 0x81, 0x101, 0x8101, 0x404, 0x2515, 0x4014):
                tgt = mon_name(i) if mon_name else f"em{i:03d}"
            else:
                tgt = T("id {0}", i)
            parts.append(f"{verb} {n} x {tgt}" if n > 1 else f"{verb} {tgt}")
        joiner = {1: T(" AND "), 2: T(" OR ")}.get(pattern, " / ")
        return joiner.join(parts)

    def summary(self):
        mons = ", ".join(f"em{m['Type']:03d}x{m['Num']}"
                         for m in self.monsters if m["Type"])
        return (T("#{0:05d} {1}* map{2:2d} {3}min [{4}] {5!r}", self.get('quest_no'), self.get('star'), self.get('map'), self.get('time_min'), mons or T('no large mon'), self.get_string('name')))


def identity_rewrite(data):
    """Self-test: parse, write every field back with its own value, and
    return the result — must equal the input byte-for-byte."""
    q = Quest(data)
    for name in list(q._scalar):
        q.set(name, q.get(name))
    for slot in range(MON_SLOTS):
        q.set_monster(slot, **q.monsters[slot])
    q.set_reward_table(1, list(q.reward1))
    q.set_reward_table(2, list(q.reward2))
    for i, gear in enumerate(list(q.arena_sets)):
        q.set_arena_set(i, gear)
    for field in STRING_FIELDS:
        for lang in range(q.nlang):
            q.set_string(field, q.get_string(field, lang, decode=False),
                         langs=[lang])
    return q.to_bytes()
