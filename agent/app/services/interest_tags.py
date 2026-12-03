"""Closed interest vocabulary (A7.5): free-text interests -> tags, entirely local.

`data/interest_tags.yaml` (SHA-256 pinned in CHECKSUMS, fail closed) lists the tags, their multi-language keywords,
the travel styles that imply them and the OpenStreetMap selectors used by the nearby-candidate lookup.
`map_interests` is the only place the raw interest text is read; everything downstream (LLM payloads, Overpass
queries, logs) sees tags only. Matching is case- and diacritic-folded and whole-word.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_FILE = "interest_tags.yaml"
MAX_TAGS = 8
_SEL_PART = re.compile(r"^[a-z0-9_:]+$")


class InterestTagsError(RuntimeError):
    pass


@dataclass(frozen=True)
class TagDef:
    name: str
    keywords: tuple[str, ...]  # folded
    styles: tuple[str, ...]
    osm: tuple[tuple[tuple[str, str], ...], ...]  # OR of ANDs of (key, value)


def fold(text: str) -> str:
    """Lowercase, strip diacritics, collapse everything that is not a letter or digit to single spaces."""
    nfkd = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def _verify(base: Path) -> bytes:
    try:
        pinned = None
        for line in (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 2:
                raise InterestTagsError("malformed CHECKSUMS line")
            if parts[1].lstrip("*") == _FILE:
                pinned = parts[0].lower()
        raw = (base / _FILE).read_bytes()
    except OSError as exc:
        raise InterestTagsError("interest tags data unreadable") from exc
    if not pinned:
        raise InterestTagsError("no pinned checksum for interest_tags.yaml")
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise InterestTagsError("checksum mismatch for interest_tags.yaml")
    return raw


def _selector(text: str) -> tuple[tuple[str, str], ...]:
    pairs = []
    for part in str(text).split("&"):
        k, _, v = part.partition("=")
        if not _SEL_PART.match(k) or not _SEL_PART.match(v):
            raise InterestTagsError("bad OSM selector")
        pairs.append((k, v))
    if not pairs:
        raise InterestTagsError("empty OSM selector")
    return tuple(pairs)


_EXCL_KEY = re.compile(r"^[a-z ]{3,40}$")
MAX_EXCLUDE_PHRASES = 20


def _parse_excludes(doc: dict, names: set[str]) -> dict[str, str]:
    """`exclude_phrases` (A10.9c): folded phrase -> the tag it implies instead of the generic keyword it contains."""
    raw = doc.get("exclude_phrases") or {}
    if not isinstance(raw, dict) or len(raw) > MAX_EXCLUDE_PHRASES:
        raise InterestTagsError("exclude_phrases malformed")
    out: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not _EXCL_KEY.fullmatch(k) or str(v) not in names:
            raise InterestTagsError("exclude_phrases malformed")
        out[fold(k)] = str(v)
    return out


def _load(data_dir: str | None = None) -> dict[str, TagDef]:
    return _load_all(data_dir)[0]


@lru_cache
def _load_all(data_dir: str | None = None) -> tuple[dict[str, TagDef], dict[str, str]]:
    base = Path(data_dir) if data_dir else _DATA_DIR
    try:
        doc = yaml.safe_load(_verify(base))
        out: dict[str, TagDef] = {}
        for name, node in doc["tags"].items():
            kws = tuple(dict.fromkeys(fold(str(k)) for k in node["keywords"] if fold(str(k))))
            out[str(name)] = TagDef(
                name=str(name),
                keywords=kws,
                styles=tuple(str(s).upper() for s in node.get("styles", [])),
                osm=tuple(_selector(x) for x in node.get("osm", [])),
            )
        excludes = _parse_excludes(doc, set(out))
    except InterestTagsError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as exc:
        raise InterestTagsError("interest tags data malformed") from exc
    return out, excludes


def _excludes(data_dir: Path | None = None) -> dict[str, str]:
    try:
        return _load_all(str(data_dir) if data_dir else None)[1]
    except InterestTagsError:
        return {}


def load_tags(data_dir: Path | None = None) -> dict[str, TagDef]:
    """The vocabulary, or {} when the data fails verification (fail closed: no tags, no nearby lookup)."""
    try:
        return _load(str(data_dir) if data_dir else None)
    except InterestTagsError:
        return {}


def vocabulary(data_dir: Path | None = None) -> tuple[str, ...]:
    return tuple(load_tags(data_dir))


def _contains(folded_text: str, folded_kw: str) -> bool:
    return f" {folded_kw} " in f" {folded_text} "


def match_text(text: str, data_dir: Path | None = None) -> set[str]:
    """Tags whose keywords occur as whole words in `text` (used to rank itinerary items; never sent anywhere)."""
    ft = fold(text)
    if not ft:
        return set()
    implied: set[str] = set()
    for phrase, tag in sorted(_excludes(data_dir).items(), key=lambda kv: -len(kv[0])):
        if _contains(ft, phrase):  # "beer gardens" means food, not flowers_gardens
            implied.add(tag)
            ft = " ".join(f" {ft} ".replace(f" {phrase} ", " ").split())
    found = {name for name, t in load_tags(data_dir).items() if any(_contains(ft, k) for k in t.keywords)}
    return found | (implied & set(load_tags(data_dir)))


def map_interests(texts: Iterable[str], styles: Iterable[str] = (), data_dir: Path | None = None) -> list[str]:
    """Closed-vocabulary tags (vocabulary order, at most 8) for free-text interests and travel styles."""
    tags = load_tags(data_dir)
    if not tags:
        return []
    found: set[str] = set()
    for text in texts:
        found |= match_text(str(text)[:200], data_dir)
    wanted_styles = {str(s).upper() for s in styles}
    for name, t in tags.items():
        if wanted_styles & set(t.styles):
            found.add(name)
    return [n for n in tags if n in found][:MAX_TAGS]


def osm_selectors(tag_names: Iterable[str], data_dir: Path | None = None) -> list[tuple[tuple[str, str], ...]]:
    """De-duplicated OSM selectors (each an AND of key/value pairs) for the given tags, vocabulary order."""
    tags = load_tags(data_dir)
    seen: list[tuple[tuple[str, str], ...]] = []
    for n in tag_names:
        for sel in tags[n].osm if n in tags else ():
            if sel not in seen:
                seen.append(sel)
    return seen
