"""Finds new PoE2 builds and keeps builds.json up to date: up to 20 for each ascendancy,
newest first; new ones push out the
oldest and those from an earlier patch. Only links are stored. The listing is https://www.poebuilds.cc ; a link goes
in only if its code loads, is for that ascendancy, and has skills and gear."""
import html
import http.client
import json
import re
import time
import urllib.request
from pathlib import Path

import pob

HERE = Path(__file__).parent
LIST, REJECTED = HERE / "builds.json", HERE / "rejected.json"
SITE, KEEP, PER_CREATOR = "https://www.poebuilds.cc", 20, 4
CODE = re.compile(r'href="(https://(?:pobb\.in|poe\.ninja/poe2/pob|maxroll\.gg/poe2/pob|'
                  r'pob\.codes/b|poe2db\.tw/pob)/[^"]+)"')
pages = {}
outdated = set()  # links the site no longer marks as the current patch


def page(path):
    if path not in pages:
        time.sleep(1)  # gentle on the site
        try:
            request = urllib.request.Request(SITE + path,
                                             headers={"User-Agent": "PoE2Companion"})
            with urllib.request.urlopen(request, timeout=30) as reply:
                pages[path] = reply.read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as problem:
            print("page failed:", path, problem, flush=True)
            pages[path] = ""
    return pages[path]


def cards(text):
    """(creator, video title, link, ascendancy) for each current-patch build on a page."""
    for part in text.split('<div class="build-card" ')[1:]:
        title = re.search(r'class="build-card-title"[^>]*?title="([^"]*)"', part)
        creator = re.search(r'build-card-tag--author">([^<]*)<', part)
        ascendancy = re.search(r'class="pill-asc">([^<]*)<', part)
        link = CODE.search(part)
        if link and "build-card-tag--version-current" not in part:
            outdated.add(link[1])
        elif title and link:
            name = " ".join(c for c in html.unescape(title[1]).split())
            name = "".join(c for c in name if c < "\U00010000" and c not in "\ufe0f\u200d")
            yield (html.unescape(creator[1]) if creator else "unknown",
                   name if len(name) <= 72 else name[:70].rsplit(" ", 1)[0] + "\u2026",
                   link[1], html.unescape(ascendancy[1]) if ascendancy else None)


def check(link, class_name, ascendancy):
    """True if it fits, False if it never will, None if it could not be downloaded."""
    address = pob.link_of(link)
    if not address:
        return False  # written in a way the app could not open either
    time.sleep(0.3)
    try:
        code = pob.download(address)
    except (OSError, ValueError, http.client.HTTPException):
        return None
    try:
        build, guide = pob.read(code), pob.details(pob.unpack(code))
    except ValueError:
        return False
    return (build["class"] == class_name and build["ascendancy"] == ascendancy
            and len(guide["skills"]) >= 3 and len(guide["gear"]) >= 6)


def slug(name):
    return name.lower().replace(" ", "-")


def update_one(class_name, ascendancy, old, rejected):
    """New builds first, then the ones we had, KEEP at most."""
    base = f"/poe2/{slug(class_name)}"
    own = page(f"{base}/{slug(ascendancy)}")
    new, known = [], {b[2] for b in old}

    def take(text, per_creator):
        for creator, title, link, shown in cards(text):
            if len(new) >= KEEP or link in known or link in rejected or shown not in (
                    None, ascendancy):
                continue
            if sum(b[0] == creator for b in new + old) >= per_creator:
                continue
            fits = check(link, class_name, ascendancy)
            if fits:
                new.append([creator, title, link])
                known.add(link)
            elif fits is False:
                rejected.add(link)

    # the pages for each skill, this ascendancy's first
    skill_pages = (re.findall(rf'href="({base}/{slug(ascendancy)}/[\w-]+)"', own)
                   + re.findall(rf'href="({base}/[\w-]+)"', page(base)))
    # a few per creator for variety; if that leaves it short, as many as they have
    for per_creator in (PER_CREATOR, KEEP):
        take(own, per_creator)
        take(page(base), per_creator)
        for path in dict.fromkeys(skill_pages):
            if len(old) + len(new) >= KEEP:
                break
            take(page(path), per_creator)
        if len(old) + len(new) >= KEEP:
            break
    kept = sorted(old, key=lambda b: b[2] in outdated)  # outdated ones go first
    return (new + kept)[:KEEP], len(new)


def main():
    saved = json.loads(LIST.read_text(encoding="utf-8"))
    rejected = set(json.loads(REJECTED.read_text(encoding="utf-8"))) if REJECTED.exists() \
        else set()
    added = 0
    for class_name, ascendancies in saved["builds"].items():
        for ascendancy, old in ascendancies.items():
            ascendancies[ascendancy], count = update_one(class_name, ascendancy, old, rejected)
            added += count
            print(f"{class_name} | {ascendancy}: {len(ascendancies[ascendancy])} "
                  f"({count} new)", flush=True)
            if ascendancies[ascendancy] != old:  # saved as it goes, so a stopped run loses nothing
                saved["updated"] = time.strftime("%Y-%m-%d")
                LIST.write_text(json.dumps(saved, ensure_ascii=False, indent=1),
                                encoding="utf-8")
    REJECTED.write_text(json.dumps(sorted(rejected), indent=1), encoding="utf-8")
    print("new builds:", added)


if __name__ == "__main__":
    main()
