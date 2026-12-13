#!/usr/bin/env python3
"""The repository's own tool, run by the workflows in .github/workflows/ (Python 3.11+, standard library only).

  check                       the package and the listing, against the rules the game and the mod browser apply
  next-version [--bump B]     the version of the next release (B: auto, patch, minor, major) and whether to write it
  set-version VERSION         writes VERSION into package/resource.toml
  pack [--out DIR]            package/ as <name>-<version>.zip: deterministic, files at the zip's root
  notes --version V --out F   the release notes: the commits since the last release
  setup --repo OWNER/NAME     turns a fresh copy of the template into your mod (run once, by the Set up workflow)

This is a first check, not the game's: it does not decode textures or models and does not know the game's ids.
The launcher runs the full check when a player installs the zip, and so does the indexer of projavalanche.com/mods.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
import zlib
from pathlib import Path

ROOT = Path(os.environ.get("MOD_ROOT", ".")).resolve()
PACKAGE = ROOT / "package"
MANIFEST = PACKAGE / "resource.toml"
LISTING = ROOT / "avalanche-mod.toml"
TEMPLATE = ROOT / ".github" / "template"

# ------------------------------------------------------------------ the rules
# From the wiki: Resource-Packages and Mod-Limits (https://github.com/MnkyArts/ProjectAvalanche/wiki).
NAME = re.compile(r"^[a-z0-9_.-]{1,64}$")
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
TAG = re.compile(r"^v?((0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*))$")
PART = re.compile(r"^[A-Za-z0-9_.+-]+$")
DEVICES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
# The manifest's tables as the game reads them (ssx-content manifest.rs; [shaders] and [actionscript] declare GPU
# code and Flash menus, which the mod browser shows under "Needs").
TABLES = {"resource", "add", "override", "patch", "scripts", "files", "shaders", "actionscript", "dependencies",
          "permissions", "settings"}
RESOURCE_KEYS = {"name", "version", "title", "authors", "description", "api", "type", "priority", "replaces"}
TYPES = {"mod", "map", "gamemode", "script", "library"}
SCRIPT_KEYS = {"client", "server", "shared"}
FILE_KEYS = {"include", "lazy", "server_only"}
# Left out of the zip and of the checks: files an editor or a system leaves behind.
JUNK = {".gitkeep", ".DS_Store", "Thumbs.db", "desktop.ini"}
MiB = 1024 * 1024

# From projavalanche.com/mods/publish/ (the listing file).
LISTING_KEYS = {"format", "summary", "categories", "gallery", "links"}
CATEGORIES = {"cosmetic", "overhaul", "quality-of-life", "realism", "fun", "competitive", "soundtrack", "translation",
              "accessibility", "utility"}
LINK_KEYS = {"issues", "discord", "donate", "wiki"}
HOSTILE = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f؜​-‏ -‮⁠-⁩﻿]")

# ---------------------------------------------------------------- reporting
GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"


class Report:
    def __init__(self) -> None:
        self.errors = 0
        self.warnings = 0

    def _say(self, level: str, path: Path | None, line: int | None, msg: str) -> None:
        rel = path.relative_to(ROOT).as_posix() if path else ""
        if GITHUB:
            where = f" file={rel}" + (f",line={line}" if line else "") if rel else ""
            print(f"::{level}{where}::{msg}")
        else:
            where = f"{rel}:{line}: " if rel and line else f"{rel}: " if rel else ""
            print(f"{where}{level}: {msg}")

    def error(self, msg: str, path: Path | None = None, line: int | None = None) -> None:
        self.errors += 1
        self._say("error", path, line, msg)

    def warn(self, msg: str, path: Path | None = None, line: int | None = None) -> None:
        self.warnings += 1
        self._say("warning", path, line, msg)


def line_of(text: str, key: str) -> int | None:
    """The first line that sets `key` (best effort, for the annotation)."""
    m = re.search(rf'^\s*"?{re.escape(key)}"?\s*=', text, re.M)
    return text.count("\n", 0, m.start()) + 1 if m else None


def load_toml(path: Path, r: Report, limit: int) -> tuple[dict, str] | None:
    if not path.is_file():
        r.error(f"{path.relative_to(ROOT).as_posix()} is missing")
        return None
    raw = path.read_bytes()
    if len(raw) > limit:
        r.error(f"larger than {limit // 1024} KiB", path)
        return None
    try:
        text = raw.decode("utf-8")
        return tomllib.loads(text), text
    except UnicodeDecodeError:
        r.error("not UTF-8", path)
    except tomllib.TOMLDecodeError as e:
        m = re.search(r"line (\d+)", str(e))
        r.error(f"not valid TOML: {e}", path, int(m.group(1)) if m else None)
    return None


def output(**values: str) -> None:
    """Step outputs for the workflow (and the same lines on stdout)."""
    lines = [f"{k}={v}" for k, v in values.items()]
    print("\n".join(lines))
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


# ------------------------------------------------------------------- files
def package_files(r: Report | None = None) -> list[str]:
    """Every file of the package as a package path, sorted; checks the path rules on the way."""
    out: list[str] = []
    seen: dict[str, str] = {}
    total = 0
    for p in sorted(PACKAGE.rglob("*")):
        rel = p.relative_to(PACKAGE).as_posix()
        if p.name in JUNK:
            continue
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            if r:
                r.error("a link or special file: packages hold plain files and folders only", p)
            continue
        if r:
            for part in rel.split("/"):
                if part in (".", "..") or not PART.match(part) or part.endswith("."):
                    r.error(f"the name '{part}' may use A-Z a-z 0-9 _ . + - only, and may not end in '.'", p)
                    break
                if part.split(".")[0].lower() in DEVICES:
                    r.error(f"'{part}' is a Windows device name", p)
                    break
            if len(rel.encode()) > 512:
                r.error("the path is longer than 512 bytes", p)
            if rel.count("/") >= 32:
                r.error("deeper than 32 folders", p)
            low = rel.lower()
            if low in seen and seen[low] != rel:
                r.error(f"'{rel}' and '{seen[low]}' differ only in case: they are one file on Windows", p)
            seen[low] = rel
        if p.is_file():
            size = p.stat().st_size
            total += size
            if r and size > 512 * MiB:
                r.error("larger than 512 MiB", p)
            out.append(rel)
    if r:
        if len(out) > 65_534:
            r.error(f"{len(out)} files: a package holds at most 65 534")
        if total > 2048 * MiB:
            r.error("the package is larger than 2 GiB")
    return out


def image_size(data: bytes) -> tuple[str, int, int] | None:
    """('png' | 'jpeg', width, height) from a PNG's or a JPEG's header, or None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                return "jpeg", int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def pattern_regex(pattern: str) -> re.Pattern[str]:
    """A package path pattern as a regex: `*` any characters within a folder name, `**` as a whole segment any
    number of folders, `?` one character, `[abc]` / `[a-z]` one of a set."""
    segs = pattern.split("/")
    out = []
    for i, seg in enumerate(segs):
        last = i == len(segs) - 1
        if seg == "**":
            out.append(".*" if last else "(?:[^/]+/)*")
            continue
        rx, j = "", 0
        while j < len(seg):
            c = seg[j]
            if c == "*":
                rx += "[^/]*"
            elif c == "?":
                rx += "[^/]"
            elif c == "[" and (k := seg.find("]", j + 1)) > j + 1:
                rx += "[" + re.sub(r"[\\^]", lambda m: "\\" + m.group(0), seg[j + 1:k]) + "]"
                j = k
            else:
                rx += re.escape(c)
            j += 1
        out.append(rx if last else rx + "/")
    return re.compile("^" + "".join(out) + "$")


# ------------------------------------------------------------------- check
def package_name(value: object) -> bool:
    return isinstance(value, str) and NAME.fullmatch(value) is not None and value not in (".", "..", "ssx", "ava")


def check_replaces(r: Report, res: dict, text: str) -> None:
    """Package succession in [resource], not a list of content ids."""
    names = res["replaces"]
    line = line_of(text, "replaces")
    if not isinstance(names, list) or len(names) > 8:
        r.error("`replaces` must be a list of at most 8 package names", MANIFEST, line)
        return
    seen = set()
    for i, old in enumerate(names):
        if not package_name(old):
            r.error(f"`replaces[{i}]` must be a valid, non-reserved package name", MANIFEST, line)
        elif old == res.get("name"):
            r.error(f"`replaces[{i}]`: a package cannot replace itself", MANIFEST, line)
        elif old in seen:
            r.error(f"`replaces[{i}]`: duplicate package name {old}", MANIFEST, line)
        else:
            seen.add(old)


def check_manifest(r: Report, files: list[str]) -> dict | None:
    loaded = load_toml(MANIFEST, r, 256 * 1024)
    if not loaded:
        return None
    doc, text = loaded
    for table in doc:
        if table not in TABLES:
            m = re.search(rf"^\s*\[{re.escape(table)}\]", text, re.M)
            r.error(f"unknown table [{table}]", MANIFEST, text.count("\n", 0, m.start()) + 1 if m else None)
    res = doc.get("resource")
    if not isinstance(res, dict):
        r.error("the [resource] table is missing", MANIFEST)
        return None
    for key in res:
        if key not in RESOURCE_KEYS:
            r.error(f"unknown key `{key}` in [resource], expected one of {', '.join(sorted(RESOURCE_KEYS))}", MANIFEST, line_of(text, key))
    name, version, api = res.get("name"), res.get("version"), res.get("api")
    if not package_name(name):
        r.error("`name` must be 1 to 64 of a-z 0-9 _ . - and not . or .. or ssx or ava", MANIFEST, line_of(text, "name"))
    if "replaces" in res:
        check_replaces(r, res, text)
    if not isinstance(version, str) or not VERSION.match(version):
        r.error("`version` must be MAJOR.MINOR.PATCH, numbers without leading zeros", MANIFEST, line_of(text, "version"))
    if not isinstance(api, int) or isinstance(api, bool) or api < 1:
        r.error("`api` must be an integer of 1 or more", MANIFEST, line_of(text, "api"))
    title = res.get("title", "")
    if not isinstance(title, str) or "\n" in title or len(title.encode()) > 256 or HOSTILE.search(title):
        r.error("`title` must be one line of at most 256 bytes", MANIFEST, line_of(text, "title"))
    authors = res.get("authors", [])
    if not isinstance(authors, list) or len(authors) > 1024 or any(
            not isinstance(a, str) or not a or "\n" in a or len(a.encode()) > 256 for a in authors):
        r.error("`authors` must be a list of names, each one line of 1 to 256 bytes", MANIFEST, line_of(text, "authors"))
    elif not authors:
        r.warn("`authors` is empty: the mod's page shows the GitHub account instead", MANIFEST, line_of(text, "authors"))
    desc = res.get("description", "")
    if not isinstance(desc, str) or len(desc.encode()) > 4096:
        r.error("`description` must be text of at most 4 096 bytes", MANIFEST, line_of(text, "description"))
    if res.get("type", "mod") not in TYPES:
        r.error(f"`type` must be one of {', '.join(sorted(TYPES))}", MANIFEST, line_of(text, "type"))
    if not isinstance(res.get("priority", 0), int) or isinstance(res.get("priority", 0), bool):
        r.error("`priority` must be an integer", MANIFEST, line_of(text, "priority"))

    have = set(files)
    for table in ("add", "override", "patch"):
        entries = doc.get(table, {})
        if not isinstance(entries, dict):
            r.error(f"[{table}] must be a table", MANIFEST)
            continue
        if len(entries) > 16_384:
            r.error(f"[{table}] has {len(entries)} entries, at most 16 384", MANIFEST)
        for cid, target in entries.items():
            paths = [target] if isinstance(target, str) else list(target.values()) if isinstance(target, dict) else None
            if paths is None or not all(isinstance(p, str) for p in paths):
                r.error(f"[{table}] \"{cid}\" must name a file, or files by role", MANIFEST, line_of(text, cid))
                continue
            if table != "add" and ":" not in cid:
                r.error(f"[{table}] \"{cid}\" needs a namespace (ssx:, ava: or a package's name)", MANIFEST, line_of(text, cid))
            if table == "add" and ":" in cid:
                r.error(f"[add] \"{cid}\" is added in your own namespace: leave the namespace out", MANIFEST, line_of(text, cid))
            for p in paths:
                if p not in have:
                    r.error(f"[{table}] \"{cid}\" names {p}, which is not in package/", MANIFEST, line_of(text, cid))
    for table, keys in (("scripts", SCRIPT_KEYS), ("files", FILE_KEYS), ("shaders", {"files"}), ("actionscript", {"files"})):
        t = doc.get(table, {})
        if not isinstance(t, dict):
            r.error(f"[{table}] must be a table", MANIFEST)
            continue
        for key, patterns in t.items():
            if key not in keys:
                r.error(f"unknown key `{key}` in [{table}], expected one of {', '.join(sorted(keys))}", MANIFEST, line_of(text, key))
                continue
            if not isinstance(patterns, list) or len(patterns) > 1024 or not all(isinstance(p, str) for p in patterns):
                r.error(f"[{table}] {key} must be a list of at most 1 024 path patterns", MANIFEST, line_of(text, key))
                continue
            for pat in patterns:
                if table == "scripts" and not pat.endswith(".luau"):
                    r.error(f"[scripts] {key}: \"{pat}\" must end in .luau", MANIFEST, line_of(text, key))
                elif table == "shaders" and not pat.endswith(".wgsl"):
                    r.error(f"[shaders] files: \"{pat}\" must end in .wgsl", MANIFEST, line_of(text, key))
                elif not any(pattern_regex(pat).match(f) for f in files):
                    r.warn(f"[{table}] {key}: \"{pat}\" matches no file", MANIFEST, line_of(text, key))
    for f in files:
        if f.lower().endswith((".png", ".jpg", ".jpeg")):
            with open(PACKAGE / f, "rb") as fh:
                info = image_size(fh.read(64 * 1024))
            if not info:
                r.error("not a PNG or JPEG its extension says it is", PACKAGE / f)
            elif info[1] > 4096 or info[2] > 4096:
                r.error(f"{info[1]} × {info[2]}: textures are at most 4 096 × 4 096", PACKAGE / f)
    return res


def check_listing(r: Report) -> None:
    loaded = load_toml(LISTING, r, 64 * 1024)
    if not loaded:
        return
    doc, text = loaded
    for key in doc:
        if key not in LISTING_KEYS:
            r.error(f"unknown key `{key}`, expected one of {', '.join(sorted(LISTING_KEYS))}", LISTING, line_of(text, key))
    if doc.get("format") != 1:
        r.error("`format = 1` is missing", LISTING, line_of(text, "format"))
    summary = doc.get("summary")
    if not isinstance(summary, str) or not summary.strip() or "\n" in summary or len(summary) > 120 or HOSTILE.search(summary):
        r.error("`summary` must be one line of 1 to 120 characters", LISTING, line_of(text, "summary"))
    cats = doc.get("categories")
    if not isinstance(cats, list) or not 1 <= len(cats) <= 3 or len(set(map(str, cats))) != len(cats):
        r.error("`categories` must list 1 to 3 different categories", LISTING, line_of(text, "categories"))
    else:
        for c in cats:
            if c not in CATEGORIES:
                r.error(f"unknown category \"{c}\", expected one of {', '.join(sorted(CATEGORIES))}", LISTING, line_of(text, "categories"))
    gallery = doc.get("gallery", {})
    if not isinstance(gallery, dict) or set(gallery) - {"icon", "images"}:
        r.error("[gallery] may hold `icon` and `images` only", LISTING, line_of(text, "gallery"))
        gallery = {}

    def picture(rel: object, limit: int, what: str, square: bool = False) -> None:
        if not isinstance(rel, str) or rel.startswith("/") or ".." in rel.split("/"):
            r.error(f"{what}: a path in this repository, like media/icon.png", LISTING, line_of(text, "icon" if square else "images"))
            return
        p = ROOT / rel
        if not p.is_file():
            r.error(f"{what}: {rel} is not in the repository", LISTING, line_of(text, "icon" if square else "images"))
            return
        data = p.read_bytes()
        info = image_size(data)
        if not info:
            r.error(f"{what}: PNG or JPEG only", p)
        elif len(data) > limit:
            r.error(f"{what}: larger than {limit // MiB} MiB", p)
        elif square and (info[1] != info[2] or info[1] < 256):
            r.error(f"{what}: square and at least 256 × 256 ({info[1]} × {info[2]})", p)

    if "icon" in gallery:
        picture(gallery["icon"], MiB, "the icon", square=True)
    else:
        r.warn("no icon: the browser shows the title's first letter", LISTING)
    images = gallery.get("images", [])
    if not isinstance(images, list) or len(images) > 12:
        r.error("`images` must list at most 12 pictures", LISTING, line_of(text, "images"))
    else:
        for i, img in enumerate(images):
            if not isinstance(img, dict) or set(img) - {"file", "caption"} or "file" not in img:
                r.error(f"images[{i}] must be {{ file = \"media/….jpg\", caption = \"…\" }}", LISTING, line_of(text, "images"))
                continue
            cap = img.get("caption", "")
            if not isinstance(cap, str) or "\n" in cap or len(cap) > 200 or HOSTILE.search(cap):
                r.error(f"images[{i}]: the caption must be one line of at most 200 characters", LISTING, line_of(text, "images"))
            picture(img["file"], 8 * MiB, f"images[{i}]")
    links = doc.get("links", {})
    if not isinstance(links, dict):
        r.error("[links] must be a table", LISTING)
        links = {}
    for key, url in links.items():
        if key not in LINK_KEYS:
            r.error(f"unknown link `{key}`, expected one of {', '.join(sorted(LINK_KEYS))}", LISTING, line_of(text, key))
        elif not isinstance(url, str) or not re.match(r"^https://[^\s/]+(/\S*)?$", url):
            r.error(f"`{key}` must be an https:// address", LISTING, line_of(text, key))
        elif key == "discord" and not re.match(r"^https://(discord\.gg|discord\.com)/", url):
            r.error("`discord` must be a discord.gg or discord.com invite", LISTING, line_of(text, key))


def cmd_check(_: argparse.Namespace) -> int:
    r = Report()
    files = package_files(r) if PACKAGE.is_dir() else []
    if not PACKAGE.is_dir():
        r.error("the package/ folder is missing")
    res = check_manifest(r, files)
    check_listing(r)
    if not any((ROOT / n).is_file() for n in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")):
        r.error("no LICENSE file: the mod browser lists mods with a licence only")
    if not (ROOT / "README.md").is_file():
        r.warn("no README.md: it is your mod's page on projavalanche.com/mods")
    name = f"{res.get('name')} {res.get('version')}" if res else "the package"
    print(f"check: {name}: {len(files)} files, {r.errors} errors, {r.warnings} warnings")
    return 1 if r.errors else 0


# ----------------------------------------------------------------- version
def read_resource() -> dict:
    return tomllib.loads(MANIFEST.read_text("utf-8"))["resource"]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def parse(v: str) -> tuple[int, int, int]:
    a, b, c = v.split(".")
    return int(a), int(b), int(c)


def last_release() -> tuple[str, tuple[int, int, int]] | None:
    """The highest version tag (v1.2.3 or 1.2.3)."""
    best = None
    for tag in git("tag", "--list").split():
        if m := TAG.match(tag):
            v = parse(m.group(1))
            if best is None or v > best[1]:
                best = (tag, v)
    return best


def commits_since(tag: str | None) -> list[tuple[str, str]]:
    """(subject, body) of the commits since `tag`, newest first, without merges and this workflow's own commits."""
    rng = [f"{tag}..HEAD"] if tag else ["HEAD"]
    raw = git("log", "--no-merges", "--format=%s%x1f%b%x1e", *rng)
    out = []
    for rec in raw.split("\x1e"):
        if not rec.strip():
            continue
        subject, _, body = rec.strip("\n").partition("\x1f")
        if re.match(r"^(Release v\d|Set up the mod from the template)", subject):
            continue
        out.append((subject.strip(), body.strip()))
    return out


def cmd_next_version(a: argparse.Namespace) -> int:
    if TEMPLATE.is_dir():
        print("::notice::This is the template (or a copy not set up yet): nothing is released." if GITHUB else
              "This is the template, or a copy that is not set up yet: nothing is released.")
        output(skip="true", reason="template")
        return 0
    current = read_resource()["version"]
    last = last_release()
    # On a push, the newest commit's message may say "#beta" or "[skip release]".
    head = git("log", "-1", "--format=%B") if a.push else ""
    beta = a.beta == "true" or "#beta" in head
    if re.search(r"\[(skip release|release skip)\]", head, re.I):
        output(skip="true", reason="skip-marker")
        return 0
    if last is None or parse(current) > last[1]:
        # The first release, or a version the creator set by hand: released as it is.
        version, write, bump = current, False, "none"
    else:
        bump = a.bump
        if bump == "auto":
            text = "\n".join(f"{s}\n{b}" for s, b in commits_since(last[0]))
            if re.search(r"#major\b|BREAKING[ -]CHANGE|^\w+(\(.+\))?!:", text, re.M):
                bump = "major"
            elif re.search(r"#minor\b|^feat(\(.+\))?:", text, re.M):
                bump = "minor"
            else:
                bump = "patch"
        major, minor, patch = last[1]
        version = {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[bump]
        write = True
    if any(TAG.match(t) and TAG.match(t).group(1) == version for t in git("tag", "--list").split()):
        print(f"{version} is released already: raise `version` in package/resource.toml", file=sys.stderr)
        return 1
    output(skip="false", version=version, write=str(write).lower(), bump=bump, prerelease=str(beta).lower())
    return 0


def cmd_set_version(a: argparse.Namespace) -> int:
    if not VERSION.match(a.version):
        print(f"not a version: {a.version}", file=sys.stderr)
        return 1
    lines = MANIFEST.read_text("utf-8").splitlines(keepends=True)
    table, done = None, False
    for i, line in enumerate(lines):
        if m := re.match(r"^\s*\[([^\]]+)\]\s*(#.*)?$", line):
            table = m.group(1).strip()
        elif table == "resource" and not done and re.match(r"^\s*version\s*=", line):
            lines[i] = re.sub(r'=\s*"[^"]*"', f'= "{a.version}"', line, count=1)
            done = True
    if not done:
        print("no `version` in [resource]", file=sys.stderr)
        return 1
    MANIFEST.write_text("".join(lines), "utf-8")
    if read_resource()["version"] != a.version:
        print("the version was not written", file=sys.stderr)
        return 1
    print(f"package/resource.toml: version = \"{a.version}\"")
    return 0


# -------------------------------------------------------------------- pack
def cmd_pack(a: argparse.Namespace) -> int:
    res = read_resource()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"{res['name']}-{res['version']}.zip"
    # Like the game's `mod pack`: files at the root, sorted, dated 1980-01-01, Unix 0644, deflated, no extra fields;
    # the same package always gives the same bytes. An entry above 1 MiB that deflate would shrink more than 100
    # times is stored instead, as the game's zip reader refuses such an entry.
    with zipfile.ZipFile(zip_path, "w", allowZip64=False) as z:
        for rel in package_files():
            data = (PACKAGE / rel).read_bytes()
            info = zipfile.ZipInfo(rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            if len(data) > MiB and len(data) > 100 * len(zlib.compress(data, 9)):
                info.compress_type = zipfile.ZIP_STORED
            z.writestr(info, data, compresslevel=9)
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    output(zip=zip_path.as_posix(), sha256=digest, name=res["name"], version=res["version"], title=res.get("title") or res["name"])
    return 0


# ------------------------------------------------------------------- notes
def cmd_notes(a: argparse.Namespace) -> int:
    last = last_release()
    items = []
    for subject, _ in commits_since(last[0] if last else None):
        clean = re.sub(r"\s*(#(major|minor|beta)\b|\[(skip release|release skip)\])", "", subject, flags=re.I).strip()
        clean = re.sub(r"^\w+(\([^)]*\))?!?:\s*", "", clean)  # "feat: a second board" -> "A second board"
        clean = clean[:1].upper() + clean[1:]
        if clean:
            items.append(f"- {clean}")
    text = "First release.\n" if last is None else ("\n".join(items) or "- Small changes.") + "\n"
    Path(a.out).write_text(text, "utf-8")
    print(text, end="")
    return 0


# ------------------------------------------------------------------- setup
def cmd_setup(a: argparse.Namespace) -> int:
    if not TEMPLATE.is_dir():
        print("Set up already.")
        output(changed="false")
        return 0
    owner, _, repo = a.repo.partition("/")
    name = re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9_.-]", "-", repo.lower())).strip("-._")[:64].strip("-._")
    if not name or name in ("ssx", "ava"):
        name = "my-mod"
    title = re.sub(r"[-_.]+", " ", repo).strip()
    title = (title[:1].upper() + title[1:]) if title else name
    year = str(datetime.date.today().year)

    text = MANIFEST.read_text("utf-8")
    text = re.sub(r'(?m)^(\s*name\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}{json.dumps(name)}', text, count=1)
    text = re.sub(r'(?m)^(\s*title\s*=\s*)"[^"]*"', lambda m: f'{m.group(1)}{json.dumps(title)}', text, count=1)
    text = re.sub(r'(?m)^(\s*authors\s*=\s*)\[[^\]]*\]', lambda m: f'{m.group(1)}[{json.dumps(owner)}]', text, count=1)
    MANIFEST.write_text(text, "utf-8")

    fill = {"{{title}}": title, "{{name}}": name, "{{repo}}": a.repo, "{{owner}}": owner, "{{year}}": year}
    readme = (TEMPLATE / "README.md").read_text("utf-8")
    for k, v in fill.items():
        readme = readme.replace(k, v)
    (ROOT / "README.md").write_text(readme, "utf-8")
    lic = ROOT / "LICENSE"
    if lic.is_file():
        lic.write_text(lic.read_text("utf-8").replace("[year]", year).replace("[fullname]", owner), "utf-8")
    shutil.rmtree(TEMPLATE)
    output(changed="true", name=name, title=title)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    n = sub.add_parser("next-version")
    n.add_argument("--bump", choices=["auto", "patch", "minor", "major"], default="auto")
    n.add_argument("--beta", choices=["true", "false"], default="false")
    n.add_argument("--push", action="store_true", help="the release was started by a push (reads #beta, [skip release])")
    n.set_defaults(fn=cmd_next_version)
    s = sub.add_parser("set-version")
    s.add_argument("version")
    s.set_defaults(fn=cmd_set_version)
    k = sub.add_parser("pack")
    k.add_argument("--out", default="dist")
    k.set_defaults(fn=cmd_pack)
    o = sub.add_parser("notes")
    o.add_argument("--version", required=True)
    o.add_argument("--out", required=True)
    o.set_defaults(fn=cmd_notes)
    u = sub.add_parser("setup")
    u.add_argument("--repo", required=True)
    u.set_defaults(fn=cmd_setup)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
