"""Reads a Path of Building (PoE2) build code: compressed XML written as letters. A link to a code works too: the same sites
and addresses Path of Building itself downloads from."""
import base64
import hashlib
import html
import re
import urllib.request
import zlib

import store

TOO_BIG = 8_000_000  # far more than any real build unpacks to
ATTRIBUTE = re.compile(r'([\w:]+)="([^"]*)"')
NAME = r"([\w-]+(?:/[\w-]+)*)/?(?:[?#]\S*)?$"
LINKS = (  # what you paste -> where its code is
    (r"pobb\.in/", "https://pobb.in/pob/{}"),
    (r"maxroll\.gg/poe2/pob/", "https://maxroll.gg/poe2/api/pob/{}"),
    (r"poe\.ninja/(?:poe2/)?pob/", "https://poe.ninja/poe2/pob/raw/{}"),
    (r"pob\.codes/b/", "https://api.pob.codes/{}/raw"),
    (r"poe2db\.tw/pob/", "https://poe2db.tw/pob/{}/raw"),
)


def link_of(text):
    """The address to get the code from, if this is a link the app knows."""
    for site, raw in LINKS:
        found = re.match(r"(?:https?://)?(?:www\.)?" + site + NAME, text.strip(), re.I)
        if found:
            return raw.format(found[1])
    return None


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "PoE2Companion"})
    with urllib.request.urlopen(request, timeout=20) as reply:
        return reply.read(1_000_000).decode("ascii", "replace")


def unpack(code):
    code = "".join(code.split())
    if not code:
        raise ValueError("Paste a build code first.")
    if code.lower().startswith(("http:", "https:", "www.", "pobb.in")):
        raise ValueError("The app cannot open that link. Use pobb.in, Maxroll, poe.ninja, "
                         "pob.codes or poe2db, or paste the build code itself.")
    try:
        data = base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
        text = zlib.decompressobj().decompress(data, TOO_BIG).decode("utf-8", "replace")
    except (ValueError, zlib.error):
        raise ValueError("That is not a build code. Copy the whole code and try again.")
    if "<PathOfBuilding2>" not in text:
        raise ValueError("That code is not from Path of Building for PoE 2.")
    return text


def read_nodes(text):
    """The passive numbers of the tree the build was saved on."""
    tree = re.search(r"<Tree\b([^>]*)>(.*?)</Tree>", text, re.S)
    # a build can hold several trees (levelling, end game): take the one it was saved on
    specs = re.findall(r"<Spec\b([^>]*?)(?:/>|>(.*?)</Spec>)", tree[2], re.S) if tree else []
    if not specs:
        return set()
    active = dict(ATTRIBUTE.findall(tree[1])).get("activeSpec", "1")
    number = int(active) - 1 if active.isdigit() else 0
    attributes, inside = specs[number if 0 <= number < len(specs) else 0]
    nodes = set(re.findall(r"\d+", dict(ATTRIBUTE.findall(attributes)).get("nodes", "")))
    # the second weapon set shares points with the first, the planner shows the first
    for second in re.findall(r'<WeaponSet2\b[^>]*\bnodes="([^"]*)"', inside):
        nodes -= set(re.findall(r"\d+", second))
    return nodes


def read(code):
    """{"class", "ascendancy", "level", "nodes": passive numbers as text}."""
    text = unpack(code)
    build = re.search(r"<Build\b([^>]*)>", text)
    if not build:
        raise ValueError("This build code has no passive tree in it.")
    build = dict(ATTRIBUTE.findall(build[1]))
    nodes = read_nodes(text)
    if not nodes:
        raise ValueError("This build code has no passive tree in it.")
    level = build.get("level", "")
    return {"class": build.get("className", ""), "ascendancy": build.get("ascendClassName", ""),
            "level": level if level.isdigit() else "", "nodes": nodes}


# ---- the rest of the build: gems, gear, jewels and the creator's notes --------------
RANGE = re.compile(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")
TAG = re.compile(r"\{([^}]*)\}")


def plain(text):
    """Without Path of Building's colour codes and the game's link markup."""
    text = re.sub(r"\^x[0-9A-Fa-f]{6}|\^\d", "", html.unescape(text))
    text = re.sub(r"<[^>]*>\{([^}]*)\}", r"\1", text)
    return re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", text)


def attributes(text):
    return {name: html.unescape(value) for name, value in ATTRIBUTE.findall(text)}


def rolled(line, roll):
    """"+(28-30) to Strength" with the roll the creator has -> "+30 to Strength"."""
    def value(match):
        low, high = float(match[1]), float(match[2])
        places = max(len(x.partition(".")[2]) for x in match.groups())
        return f"{low + roll * (high - low):.{places}f}"
    return RANGE.sub(value, line)


def item(text):
    """One item as Path of Building writes it: a few headings, then its stats."""
    lines = [x.strip() for x in plain(text.split("<ModRange")[0]).splitlines() if x.strip()]
    if not lines or not lines[0].startswith("Rarity:"):
        return None
    rarity = lines[0].split(":", 1)[1].strip().title()
    names = []
    for line in lines[1:3]:
        if ":" in line:
            break
        names.append(line)
        if rarity in ("Normal", "Magic"):
            break
    found = {"rarity": rarity, "name": names[0] if names else "Item",
             "base": names[1] if len(names) > 1 else "", "runes": [], "implicit": [],
             "mods": []}
    variants, start, implicits = set(), len(lines), 0
    for index, line in enumerate(lines):
        key, _, value = line.partition(":")
        if key == "Rune" and value.strip() != "None":
            found["runes"].append(value.strip())
        elif key.startswith("Selected") and "Variant" in key:
            variants.add(value.strip())
        elif key == "Implicits" and value.strip().isdigit():
            start, implicits = index + 1, int(value)
            break
    for number, line in enumerate(lines[start:]):
        tags, roll, wanted = TAG.findall(line), 0.5, True
        for tag in tags:
            kind, _, value = tag.partition(":")
            if kind == "range":
                try:
                    roll = float(value.split(",")[0])
                except ValueError:
                    pass
            elif kind == "variant" and variants:
                wanted = bool(variants & set(value.split(",")))
        words = rolled(TAG.sub("", line).strip(), roll)
        if wanted and words:
            found["implicit" if number < implicits else "mods"].append(words)
    return found


def skills(text, main):
    """[[(gem name, level, quality, is a support), ...], ...], the main skill first."""
    block = re.search(r"<Skills\b([^>]*)>(.*?)</Skills>", text, re.S)
    if not block:
        return []
    active = attributes(block[1]).get("activeSkillSet", "1")
    inside = block[2]
    for head, body in re.findall(r"<SkillSet\b([^>]*)>(.*?)</SkillSet>", inside, re.S):
        if attributes(head).get("id") == active:
            inside = body
    groups = []
    for number, (head, body) in enumerate(
            re.findall(r"<Skill\b([^>]*?)(?<!/)>(.*?)</Skill>", inside, re.S), start=1):
        if attributes(head).get("enabled") == "false":
            continue
        gems = []
        for raw in re.findall(r"<Gem\b([^>]*?)/?>", body):
            gem = attributes(raw)
            if gem.get("enabled") != "false" and gem.get("nameSpec"):
                support = ("SupportGem" in gem.get("gemId", "")
                           or "Support" in gem.get("skillId", ""))
                gems.append((gem["nameSpec"], gem.get("level", ""), gem.get("quality", "0"),
                             support))
        if gems and gems not in [g for _, g in groups]:
            groups.append((number != main, gems))
    return [gems for _, gems in sorted(groups, key=lambda g: g[0])]


def details(text):
    """Everything to show as a guide, from the unpacked XML of a build."""
    build = re.search(r"<Build\b([^>]*)>", text)
    main = attributes(build[1]).get("mainSocketGroup", "") if build else ""
    items = {}
    for number, body in re.findall(r'<Item id="(\d+)"[^>]*>(.*?)</Item>', text, re.S):
        found = item(body)
        if found:
            items[number] = found
    gear = []
    block = re.search(r"<Items\b([^>]*)>(.*?)</Items>", text, re.S)
    if block:
        active = attributes(block[1]).get("activeItemSet", "1")
        inside = block[2]
        for head, body in re.findall(r"<ItemSet\b([^>]*)>(.*?)</ItemSet>", inside, re.S):
            if attributes(head).get("id") == active:
                inside = body
        for raw in re.findall(r"<Slot\b([^>]*)>", inside):
            slot = attributes(raw)
            if slot.get("itemId") in items:
                name = slot.get("name", "").replace(" Swap", " (second set)")
                gear.append((name, items[slot["itemId"]]))
    allocated = read_nodes(text)
    jewels = []
    for raw in re.findall(r"<Socket\b([^>]*)>", text):
        socket = attributes(raw)
        jewel = items.get(socket.get("itemId"))
        if jewel and socket.get("nodeId") in allocated and jewel not in jewels:
            jewels.append(jewel)
    notes = re.search(r"<Notes>(.*?)</Notes>", text, re.S)
    return {"skills": skills(text, int(main) if main.isdigit() else 1), "gear": gear,
            "jewels": jewels, "notes": plain(notes[1]).strip() if notes else ""}


# ---- codes kept on this computer, so a guide opens again without downloading ---------
def keep(code):
    key = hashlib.sha1(code.encode()).hexdigest()[:16]
    folder = store.FOLDER / "builds"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.txt").write_text(code, encoding="utf-8")
    return key


def kept(key):
    """The code saved under this key, or None."""
    try:
        return (store.FOLDER / "builds" / f"{key}.txt").read_text(encoding="utf-8")
    except OSError:
        return None
