# SPDX-FileCopyrightText: 2026 RepoShelf contributors
# SPDX-License-Identifier: Apache-2.0
"""Builds the Windows catalog from the `apps/*.json` entries into `dist/v1/catalog.json`.

Usage (from the repository root):

    python tools/build_catalog.py --serial 2
    python tools/build_catalog.py --check      # only check that the entries are valid, write nothing

The script uses only the Python standard library. CI validation is in validate_catalog.py, signing in
sign_catalog.py (docs/SUBMISSION.md).

Rules (docs/SCHEMA.md is authoritative):
  * the file name is the `id` + `.json`; the `id` is unique and valid;
  * the repository (`owner/name`, case-insensitive) is unique;
  * the category is one of `categories.json`;
  * the serial (`catalogSerial`) can only grow, by at most 1000 at a time;
  * the optional icon `icons/<id>.png` is a PNG, square, 48-512 pixels, at most 64 KiB. Its SHA-256 goes into the
    built entry (`iconSha256`) and the image is copied to `dist/v1/icons/<id>.png`.

The validator must NEVER be more permissive than the client: anything the client would reject must be rejected here
too, otherwise CI is green while clients skip the entry (above a 20% error rate, the whole catalog).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re
import sys
import unicodedata

SCHEMA_VERSION = 1
PLATFORM = "windows"
# The exact top-level fields of the built catalog, in their serialized order.
CATALOG_KEYS = ("schemaVersion", "platform", "catalogSerial", "generatedAt", "expiresAt", "apps")
DEFAULT_VALIDITY_DAYS = 90
MAX_VALIDITY_DAYS = 366
# The client's upper bound for the serial; a mistyped huge serial would lock out every later catalog.
MAX_SERIAL = 1 << 40
MAX_SERIAL_STEP = 1000
MAX_ENTRIES = 20_000
MAX_CATALOG_BYTES = 8 * 1024 * 1024
# Clients reject a catalog generated more than 24 hours in the future.
MAX_FUTURE = dt.timedelta(hours=24)
MIN_YEAR, MAX_YEAR = 2020, 2100
MAX_REPOSITORY_ID = 1 << 53
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
OWNER_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
LANGUAGE_RE = re.compile(r"[a-z]{2}(?:-[A-Z]{2})?")
EXECUTABLE_SEGMENT_RE = re.compile(r'[^<>:"/\\|?*\x00-\x1f]+')
EXE_SUFFIX_RE = re.compile(r"\.[eE][xX][eE]")

ALLOWED_KEYS = {
    "id", "name", "source", "summary", "keywords", "category", "assetFilter", "installType", "executable", "signers",
    "signingCertSha256",
}
# Computed by this tool; allowed only in the built catalog, never in apps/*.json.
BUILT_ONLY_KEYS = {"iconSha256"}
ALLOWED_SOURCE_KEYS = {"provider", "repository", "repositoryId"}
ALLOWED_SIGNER_KEYS = {"cn", "o"}
PROVIDERS = {"github"}
INSTALL_TYPES = ("portable", "msix", "msi", "exe")
# Windows reserved device names: no file or folder of this name can be created there (the id is also the app's
# folder name on the user's computer, and apps/<id>.json must be checkable out on Windows).
RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(10)} | {f"lpt{i}" for i in range(10)}
# Safe text (docs/SCHEMA.md): no code point of these Unicode general categories - control, format (bidirectional
# controls, zero-width characters, soft hyphen ...), unpaired surrogate, private use, unassigned, line and paragraph
# separator - and no leading or trailing white space. Same rule as in the Android catalog.
FORBIDDEN_CATEGORIES = {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}

MAX_NAME = 100
MAX_SUMMARY_LANGUAGES = 10
MAX_SUMMARY = 200
MAX_KEYWORDS = 30
MAX_KEYWORD = 40
MAX_EXECUTABLE = 200
MAX_SIGNERS = 10
MAX_SIGNER_FIELD = 200
MAX_CERTS = 10

ASSET_FILTER_MAX_LENGTH = 200
ASSET_FILTER_MAX_COST = 22

# Icons. Stricter than the client on purpose.
ICONS_DIR = "icons"
MAX_ICON_BYTES = 64 * 1024
MIN_ICON_PX = 48
MAX_ICON_PX = 512
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class CatalogError(Exception):
    pass


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def utf16_length(text: str) -> int:
    """Length of the text in UTF-16 code units (the client counts length limits this way)."""
    return sum(2 if ord(c) > 0xFFFF else 1 for c in text)


def is_safe_text(text: str) -> bool:
    """Displayable text: no invisible or reordering code point (against name spoofing), no outer white space."""
    return text == text.strip() and all(unicodedata.category(c) not in FORBIDDEN_CATEGORIES for c in text)


def is_valid_text(value: object, max_length: int) -> bool:
    """A string of 1..max_length UTF-16 code units of safe text."""
    return isinstance(value, str) and 1 <= utf16_length(value) <= max_length and is_safe_text(value)


def has_case_insensitive_duplicates(texts: list[str]) -> bool:
    """True if two texts are equal ignoring case.

    Compared after NFC normalization both by Unicode case folding and by upper-casing, so that no case-insensitive
    comparison a client may use (for example ordinal upper-case comparison, where dotless `ı` equals `i`) finds a
    duplicate that the validator missed.
    """
    normalized = [unicodedata.normalize("NFC", t) for t in texts]
    for fold in (str.casefold, lambda t: t.upper().casefold()):
        folded = [fold(t) for t in normalized]
        if len(set(folded)) != len(folded):
            return True
    return False


def parse_time(value: object) -> dt.datetime | None:
    """A `YYYY-MM-DDTHH:MM:SSZ` time as an aware UTC datetime, or `None`."""
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        return None
    try:
        return dt.datetime.strptime(value, TIME_FORMAT).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def catalog_time_problem(generated_at: dt.datetime, expires_at: dt.datetime, now: dt.datetime | None = None) -> str | None:
    """The problem of a catalog's generatedAt / expiresAt pair (the client's rules), or `None`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if expires_at <= generated_at:
        return "expiresAt must be after generatedAt"
    if expires_at - generated_at > dt.timedelta(days=MAX_VALIDITY_DAYS):
        return f"the validity may be at most {MAX_VALIDITY_DAYS} days (clients reject a longer one)"
    if generated_at.year < MIN_YEAR or expires_at.year >= MAX_YEAR:
        return f"generatedAt / expiresAt must be between {MIN_YEAR} and {MAX_YEAR}"
    if generated_at > now + MAX_FUTURE:
        return "generatedAt is more than 24 hours in the future (clients reject it)"
    return None


def asset_filter_violation(pattern: str) -> str | None:
    """The problem of an `assetFilter`, or `None` if it is allowed.

    The same rule as in the client (`AssetFilterSyntax`) and in the Android catalog: the filter runs on the user's
    computer against file names chosen by the repository owner, so only regular expressions with a predictably bounded
    running time are accepted (against ReDoS). Allowed: literals, `.`, character classes, `\\d` `\\w` `\\s`, escaped
    punctuation, `^` `$`, `|`, groups and lookahead; repetition (`*` `+` `?`) only on a single character or character
    class. Cost: 8 points for every `*` / `+`, 1 point for every `?` and `|`, 8 points if the pattern is not anchored
    with `^`; at most 22.
    """
    if not pattern or len(pattern) > ASSET_FILTER_MAX_LENGTH:
        return f"the length must be 1 to {ASSET_FILTER_MAX_LENGTH} characters"
    if any(not " " <= c <= "~" for c in pattern):
        return "only printable ASCII characters are allowed"
    n = len(pattern)
    i = depth = stars = choices = 0
    top_level_alternation = False
    quantifiable = False  # whether the previous element was a single character or character class

    def at(index: int) -> str | None:
        return pattern[index] if index < n else None

    def escape_violation(following: str | None) -> str | None:
        if following is None:
            return "truncated escape"
        if following.isalnum() and following not in "dws":
            return f"unsupported escape: \\{following}"
        return None

    while i < n:
        c = pattern[i]
        if c == "\\":
            problem = escape_violation(at(i + 1))
            if problem:
                return problem
            i += 2
            quantifiable = True
        elif c == "[":
            j = i + 1
            if at(j) == "^":
                j += 1
            if at(j) == "]":
                j += 1
            while j < n and pattern[j] != "]":
                if pattern[j] == "\\":
                    problem = escape_violation(at(j + 1))
                    if problem:
                        return problem
                    j += 2
                elif pattern[j] == "[":
                    return "nested character classes are not allowed"
                elif pattern[j] == "&" and at(j + 1) == "&":
                    return "character class intersection is not allowed"
                else:
                    j += 1
            if j >= n:
                return "unterminated character class"
            i = j + 1
            quantifiable = True
        elif c == "(":
            if at(i + 1) == "?":
                if at(i + 2) not in (":", "=", "!"):
                    return "only (?:...), (?=...) and (?!...) groups are allowed"
                i += 3
            else:
                i += 1
            depth += 1
            quantifiable = False
        elif c == ")":
            depth -= 1
            if depth < 0:
                return "unbalanced parenthesis"
            i += 1
            quantifiable = False
        elif c == "|":
            choices += 1
            if depth == 0:
                top_level_alternation = True
            i += 1
            quantifiable = False
        elif c in "*+?":
            if not quantifiable:
                return "repetition is only allowed on a single character or character class"
            if c == "?":
                choices += 1
            else:
                stars += 1
            if at(i + 1) in ("?", "+", "*", "{"):
                return "lazy, possessive or stacked repetition is not allowed"
            i += 1
            quantifiable = False
        elif c in "{}":
            return "counted repetition is not allowed"
        elif c in "^$":
            i += 1
            quantifiable = False
        else:
            i += 1
            quantifiable = True
    if depth != 0:
        return "unterminated group"
    anchored = pattern.startswith("^") and not top_level_alternation
    cost = 8 * stars + choices + (0 if anchored else 8)
    if cost > ASSET_FILTER_MAX_COST:
        return "too many repetitions or alternatives: the running time cannot be bounded (anchor the pattern with ^, or simplify it)"
    return None


def repository_problem(repository: object) -> str | None:
    """The problem of a `source.repository` value (`owner/name`), or `None`."""
    parts = repository.split("/") if isinstance(repository, str) else []
    if len(parts) != 2:
        return "must be owner/name (not a URL)"
    owner, name = parts
    if not OWNER_RE.fullmatch(owner) or "--" in owner or owner.endswith("-"):
        return "invalid owner (1-39 letters, digits or single hyphens, not starting or ending with a hyphen)"
    # GitHub strips a `.git` suffix from repository names, so such a name can never be a real repository.
    if not REPO_RE.fullmatch(name) or name in (".", "..") or name.lower().endswith(".git"):
        return "invalid repository name"
    return None


def executable_problem(path: object) -> str | None:
    """The problem of an `executable` value (a relative path inside a portable package), or `None`."""
    if not isinstance(path, str) or not 1 <= utf16_length(path) <= MAX_EXECUTABLE:
        return f"must be a relative path of 1-{MAX_EXECUTABLE} characters"
    for segment in path.split("/"):
        if not EXECUTABLE_SEGMENT_RE.fullmatch(segment):
            return 'empty path segment, or a forbidden character (< > : " \\ | ? * or a control character); use / as separator'
        if segment in (".", "..") or segment.endswith((".", " ")):
            return "a path segment must not be . or .. or end with a dot or a space"
    if not EXE_SUFFIX_RE.fullmatch(path[-4:]):
        return "must end with .exe"
    return None


def signer_problem(signer: object) -> str | None:
    """The problem of one `signers` item, or `None`."""
    if not isinstance(signer, dict):
        return "must be an object {cn, o}"
    unknown = set(signer) - ALLOWED_SIGNER_KEYS
    if unknown:
        return f"unknown field(s): {', '.join(sorted(unknown))}"
    if not is_valid_text(signer.get("cn"), MAX_SIGNER_FIELD):
        return f"cn is required: 1-{MAX_SIGNER_FIELD} characters of safe text"
    if "o" in signer and not is_valid_text(signer["o"], MAX_SIGNER_FIELD):
        return f"o, if given, is 1-{MAX_SIGNER_FIELD} characters of safe text"
    return None


def validate_entry(entry: object, filename: str, categories: set[str], built: bool = False) -> list[str]:
    """The problems of an entry (an empty list means valid).

    [built]: an entry of the built catalog (`dist`), which may also contain the tool-computed `iconSha256`. That field
    is forbidden in `apps/*.json`: the icon hash is always computed by the tool from the image file.
    """
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ["the entry is not a JSON object"]
    unknown = set(entry) - ALLOWED_KEYS - (BUILT_ONLY_KEYS if built else set())
    if unknown:
        errors.append(f"unknown field(s): {', '.join(sorted(unknown))}"
                      + (" (iconSha256 is computed by build_catalog.py from icons/<id>.png)" if "iconSha256" in unknown else ""))
    if built and "iconSha256" in entry:
        icon = entry["iconSha256"]
        if not isinstance(icon, str) or not SHA256_RE.fullmatch(icon):
            errors.append("iconSha256 must be a lower-case, 64-digit hex value")

    entry_id = entry.get("id")
    if not isinstance(entry_id, str) or not ID_RE.fullmatch(entry_id):
        errors.append("invalid or missing id (lower-case letters, digits, . _ -; 2-64 characters)")
    elif entry_id.split(".")[0] in RESERVED_NAMES:
        errors.append(f"the id ({entry_id}) is a reserved device name on Windows")
    elif entry_id.endswith("."):
        # Windows drops a trailing dot from folder names: "ab." would share the install folder of "ab".
        errors.append(f"the id ({entry_id}) must not end with a dot")
    elif filename != f"{entry_id}.json":
        errors.append(f"the file name ({filename}) does not match the id ({entry_id}.json)")

    if not is_valid_text(entry.get("name"), MAX_NAME):
        errors.append(f"invalid or missing name (1-{MAX_NAME} characters of safe text: no control or invisible characters, "
                      "no leading or trailing white space)")

    source = entry.get("source")
    if not isinstance(source, dict):
        errors.append("missing source object")
    else:
        unknown_source = set(source) - ALLOWED_SOURCE_KEYS
        if unknown_source:
            errors.append(f"unknown source field(s): {', '.join(sorted(unknown_source))}")
        provider = source.get("provider")
        if not isinstance(provider, str) or provider not in PROVIDERS:
            errors.append("source.provider can currently only be 'github'")
        problem = repository_problem(source.get("repository"))
        if problem:
            errors.append(f"invalid source.repository: {problem}")
        if "repositoryId" in source and (not _is_int(source["repositoryId"]) or not 0 < source["repositoryId"] <= MAX_REPOSITORY_ID):
            errors.append("source.repositoryId must be a positive integer, at most 2^53")

    if "summary" in entry:
        summary = entry["summary"]
        if not isinstance(summary, dict) or not 1 <= len(summary) <= MAX_SUMMARY_LANGUAGES:
            errors.append(f"summary must be an object of 1-{MAX_SUMMARY_LANGUAGES} languages")
        else:
            bad_keys = [k for k in summary if not LANGUAGE_RE.fullmatch(k)]
            if bad_keys:
                errors.append(f"invalid summary language key(s) {', '.join(map(repr, bad_keys))} (for example en, hu, pt-BR)")
            bad_values = [k for k, v in summary.items() if not is_valid_text(v, MAX_SUMMARY)]
            if bad_values:
                errors.append(f"invalid summary value(s) for {', '.join(map(repr, bad_values))} "
                              f"(1-{MAX_SUMMARY} characters of safe text)")

    keywords = entry.get("keywords", [])
    if not isinstance(keywords, list) or len(keywords) > MAX_KEYWORDS or any(not is_valid_text(k, MAX_KEYWORD) for k in keywords):
        errors.append(f"keywords must be at most {MAX_KEYWORDS} texts of 1-{MAX_KEYWORD} characters of safe text")
    elif has_case_insensitive_duplicates(keywords):
        errors.append("duplicate keyword (keywords are compared ignoring case)")

    category = entry.get("category")
    if not isinstance(category, str) or category not in categories:
        errors.append(f"unknown category: {category!r}")

    if "assetFilter" in entry:
        asset_filter = entry["assetFilter"]
        if not isinstance(asset_filter, str):
            errors.append("assetFilter must be a string")
        else:
            problem = asset_filter_violation(asset_filter)
            if problem:
                errors.append(f"assetFilter not allowed: {problem} (docs/SCHEMA.md)")
            else:
                try:
                    re.compile(asset_filter)
                except re.error as exc:
                    errors.append(f"invalid assetFilter: {exc}")

    install_type = entry.get("installType")
    if "installType" in entry and (not isinstance(install_type, str) or install_type not in INSTALL_TYPES):
        errors.append(f"installType must be one of {', '.join(INSTALL_TYPES)}")

    if "executable" in entry:
        problem = executable_problem(entry["executable"])
        if problem:
            errors.append(f"invalid executable: {problem}")
        if "installType" in entry and install_type != "portable":
            errors.append("executable is only allowed when installType is absent or portable")

    if "signers" in entry:
        signers = entry["signers"]
        if not isinstance(signers, list) or not 1 <= len(signers) <= MAX_SIGNERS:
            errors.append(f"signers must be a list of 1-{MAX_SIGNERS} objects")
        else:
            seen: set[tuple[str, str | None]] = set()
            for index, signer in enumerate(signers):
                problem = signer_problem(signer)
                if problem:
                    errors.append(f"signers[{index}]: {problem}")
                    continue
                identity = (signer["cn"], signer.get("o"))
                if identity in seen:
                    errors.append(f"signers[{index}]: duplicate signer")
                seen.add(identity)

    if "signingCertSha256" in entry:
        certs = entry["signingCertSha256"]
        if (not isinstance(certs, list) or not 1 <= len(certs) <= MAX_CERTS
                or any(not isinstance(c, str) or not SHA256_RE.fullmatch(c) for c in certs)):
            errors.append(f"signingCertSha256 must be a list of 1-{MAX_CERTS} lower-case, 64-digit hex values")
        elif len(set(certs)) != len(certs):
            errors.append("duplicate signingCertSha256 value")

    try:
        json.dumps(entry, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        errors.append("the entry contains an unpaired surrogate (not valid Unicode)")
    return errors


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    """A JSON object without repeated keys (the reviewer must not see something else than what the tool uses)."""
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("repeated key in a JSON object")
    return dict(pairs)


def _reject_constant(name: str) -> object:
    raise ValueError(f"non-standard JSON constant: {name}")


def parse_json(text: str) -> object:
    """Strict JSON: no repeated keys, no NaN / Infinity."""
    return json.loads(text, object_pairs_hook=reject_duplicate_keys, parse_constant=_reject_constant)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Width and height from the IHDR chunk, or `None` if the data is not a PNG."""
    if (len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[8:12] != (13).to_bytes(4, "big")
            or data[12:16] != b"IHDR"):
        return None
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def icon_problems(data: bytes) -> list[str]:
    if len(data) > MAX_ICON_BYTES:
        return [f"must be at most {MAX_ICON_BYTES // 1024} KiB ({len(data)} bytes)"]
    size = png_dimensions(data)
    if size is None:
        return ["not a PNG image"]
    width, height = size
    if width != height:
        return [f"must be square ({width}x{height})"]
    if not MIN_ICON_PX <= width <= MAX_ICON_PX:
        return [f"must be {MIN_ICON_PX} to {MAX_ICON_PX} pixels ({width}x{height})"]
    return []


def load_icons(root: pathlib.Path, ids: set[str]) -> dict[str, bytes]:
    """The `icons/<id>.png` icons (id -> bytes). The folder may only contain valid PNGs of existing entries."""
    directory = root / ICONS_DIR
    if not directory.exists() and not directory.is_symlink():
        return {}
    if directory.is_symlink() or not directory.is_dir():
        raise CatalogError(f"{ICONS_DIR}: must be a regular folder")
    icons: dict[str, bytes] = {}
    problems: list[str] = []
    for path in sorted(directory.iterdir()):
        label = f"{ICONS_DIR}/{path.name}"
        if path.is_symlink() or not path.is_file():
            problems.append(f"{label}: must be a regular file (not a symbolic link or folder)")
        elif not path.name.endswith(".png"):
            problems.append(f"{label}: only <id>.png icons may be in the folder")
        elif path.name[:-4] not in ids:
            problems.append(f"{label}: there is no entry with this id")
        else:
            data = path.read_bytes()
            errors = icon_problems(data)
            if errors:
                problems.extend(f"{label}: {e}" for e in errors)
            else:
                icons[path.name[:-4]] = data
    if problems:
        raise CatalogError("\n".join(problems))
    return icons


def load_categories(root: pathlib.Path) -> set[str]:
    return set(json.loads((root / "categories.json").read_text(encoding="utf-8"))["categories"])


def load_entries(root: pathlib.Path) -> list[dict]:
    """The valid entries in their built form (with `iconSha256` for entries that have an icon)."""
    categories = load_categories(root)
    entries: list[dict] = []
    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_repos: dict[str, str] = {}
    for path in sorted((root / "apps").glob("*.json")):
        if path.is_symlink() or not path.is_file():
            problems.append(f"{path.name}: must be a regular file (not a symbolic link)")
            continue
        try:
            entry = parse_json(path.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            problems.append(f"{path.name}: invalid JSON ({exc})")
            continue
        errors = validate_entry(entry, path.name, categories)
        if not errors:
            repo_key = entry["source"]["repository"].lower()
            if entry["id"] in seen_ids:
                errors.append("duplicate id")
            if repo_key in seen_repos:
                errors.append(f"the repository is already listed: {seen_repos[repo_key]}")
        if errors:
            problems.extend(f"{path.name}: {e}" for e in errors)
            continue
        seen_ids.add(entry["id"])
        seen_repos[entry["source"]["repository"].lower()] = path.name
        entries.append(entry)
    if problems:
        raise CatalogError("\n".join(problems))
    icons = load_icons(root, seen_ids)
    return [dict(e, iconSha256=sha256_hex(icons[e["id"]])) if e["id"] in icons else e for e in entries]


def write_icons(root: pathlib.Path, entries: list[dict]) -> None:
    """`dist/v1/icons` contains exactly the icons referenced by the catalog (stale ones are deleted)."""
    out = root / "dist" / "v1" / ICONS_DIR
    wanted = {f"{e['id']}.png": (root / ICONS_DIR / f"{e['id']}.png").read_bytes() for e in entries if "iconSha256" in e}
    if out.is_dir():
        for path in out.iterdir():
            if path.name not in wanted:
                path.unlink()
    if wanted:
        out.mkdir(parents=True, exist_ok=True)
        for name, data in wanted.items():
            (out / name).write_bytes(data)


def build(entries: list[dict], serial: int, generated_at: dt.datetime, validity_days: int,
          now: dt.datetime | None = None) -> dict:
    if not _is_int(serial) or not 1 <= serial <= MAX_SERIAL:
        raise CatalogError(f"catalogSerial must be between 1 and {MAX_SERIAL}")
    if not 1 <= validity_days <= MAX_VALIDITY_DAYS:
        raise CatalogError(f"the validity must be 1 to {MAX_VALIDITY_DAYS} days")
    if not entries:
        raise CatalogError("an empty catalog cannot be built (clients would reject it)")
    if len(entries) > MAX_ENTRIES:
        raise CatalogError(f"at most {MAX_ENTRIES} entries are allowed (clients would reject the catalog)")
    expires_at = generated_at + dt.timedelta(days=validity_days)
    problem = catalog_time_problem(generated_at, expires_at, now)
    if problem:
        raise CatalogError(problem)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "platform": PLATFORM,
        "catalogSerial": serial,
        "generatedAt": generated_at.strftime(TIME_FORMAT),
        "expiresAt": expires_at.strftime(TIME_FORMAT),
        "apps": sorted(entries, key=lambda e: e["id"]),
    }


def serialize(catalog: dict) -> bytes:
    # Deterministic output: UTF-8 without BOM, LF line endings, two-space indentation, final newline (the signature
    # covers the exact bytes).
    return (json.dumps(catalog, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def previous_serial(out: pathlib.Path) -> int | None:
    """The serial of the existing built catalog, or `None` if there is none yet."""
    if not out.exists() and not out.is_symlink():
        return None
    try:
        previous = parse_json(out.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise CatalogError(f"the existing dist/v1/catalog.json cannot be read ({exc}); the serial check needs it") from exc
    serial = previous.get("catalogSerial") if isinstance(previous, dict) else None
    if not _is_int(serial) or not 1 <= serial <= MAX_SERIAL:
        raise CatalogError("the existing dist/v1/catalog.json has no valid catalogSerial; the serial check needs it")
    return serial


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent.parent)
    parser.add_argument("--serial", type=int, help="the new catalogSerial (must be greater than the existing one)")
    parser.add_argument("--generated-at", help="YYYY-MM-DDTHH:MM:SSZ UTC time (default: now)")
    parser.add_argument("--validity-days", type=int, default=DEFAULT_VALIDITY_DAYS)
    parser.add_argument("--check", action="store_true", help="only check the entries, write nothing")
    args = parser.parse_args(argv)

    try:
        entries = load_entries(args.root)
        if args.check:
            print(f"OK: {len(entries)} valid entries")
            return 0
        if args.serial is None:
            raise CatalogError("--serial is required")
        out = args.root / "dist" / "v1" / "catalog.json"
        previous = previous_serial(out)
        if previous is not None:
            if args.serial <= previous:
                raise CatalogError(f"the serial can only grow (current: {previous}, requested: {args.serial})")
            # Against typos: clients remember the higher serial for good, there is no way back.
            if args.serial > previous + MAX_SERIAL_STEP:
                raise CatalogError(f"the serial may grow by at most {MAX_SERIAL_STEP} at a time "
                                   f"(current: {previous}, requested: {args.serial})")
        if args.generated_at:
            generated = parse_time(args.generated_at)
            if generated is None:
                raise CatalogError("--generated-at must be YYYY-MM-DDTHH:MM:SSZ")
        else:
            generated = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        data = serialize(build(entries, args.serial, generated, args.validity_days))
        if len(data) > MAX_CATALOG_BYTES:
            raise CatalogError(f"the catalog would be {len(data)} bytes; at most {MAX_CATALOG_BYTES} (8 MiB) are allowed")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        write_icons(args.root, entries)
        print(f"Done: {out.relative_to(args.root).as_posix()} ({len(entries)} entries, catalogSerial={args.serial})")
        return 0
    except (CatalogError, UnicodeEncodeError) as exc:
        print(f"ERROR:\n{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
