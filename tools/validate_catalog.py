# SPDX-FileCopyrightText: 2026 RepoShelf contributors
# SPDX-License-Identifier: Apache-2.0
"""Automatic validation of the Windows catalog (CI). Usage from the repository root:

    python tools/validate_catalog.py                       # entries, contradictions, dist, signature (if present)
    python tools/validate_catalog.py --require-signature   # the dist signature is mandatory (main branch, PRs)

It checks:
  * the JSON syntax and schema of the entries, required and unknown fields (build_catalog.validate_entry);
  * duplicate ids and repositories, that the file name matches the id, the repository path format;
  * metadata contradictions (the same repositoryId in two entries);
  * the header and entries of dist/v1/catalog.json (platform "windows", serial, times, 1-20000 entries, at most
    8 MiB) and that it is the deterministic output of build_catalog.py; the icons next to it;
  * the signature in dist/v1/catalog.json.sig against the public keys in keys/*.pub (OpenSSL).

It does NOT check the repository's availability or repositoryId with the GitHub API (network-independent,
deterministic CI); that is part of the human review (docs/SUBMISSION.md). Being listed is not a security
certification.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_catalog as bc  # noqa: E402

MAX_SIGNATURE_FILE = 16 * 1024
# Clients read at most this many signatures; a valid signature further down the list would not count for them.
MAX_SIGNATURES = 8
SIGNATURE_ALGORITHM = "ecdsa-p256-sha256"
# The start of the SubjectPublicKeyInfo DER of a P-256 (secp256r1) public key (uncompressed point, 91 bytes in total).
P256_SPKI_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")
P256_SPKI_LENGTH = 91


def read_p256_public_key(path: pathlib.Path) -> bytes | None:
    """The DER content of the PEM file if it is a proper P-256 public key; otherwise `None`.

    The client only accepts secp256r1 keys, and signatures are labelled `ecdsa-p256-sha256`: a key of another curve
    or type (for example RSA or P-384) cannot count as trusted here either. Symbolic links are not followed.
    """
    if path.is_symlink() or not path.is_file():
        return None
    try:
        lines = [line.strip() for line in path.read_text(encoding="ascii").strip().splitlines()]
    except (OSError, UnicodeDecodeError):
        return None
    if len(lines) < 3 or lines[0] != "-----BEGIN PUBLIC KEY-----" or lines[-1] != "-----END PUBLIC KEY-----":
        return None
    try:
        der = base64.b64decode("".join(lines[1:-1]), validate=True)
    except ValueError:
        return None
    return der if len(der) == P256_SPKI_LENGTH and der.startswith(P256_SPKI_PREFIX) else None


def trusted_keys(root: pathlib.Path) -> tuple[dict[str, pathlib.Path], list[str]]:
    """(key id -> file, problems): of the `keys/*.pub` files only proper P-256 keys are trusted."""
    keys: dict[str, pathlib.Path] = {}
    problems: list[str] = []
    for path in sorted((root / "keys").glob("*.pub")):
        key_id = path.name[: -len(".pub")]
        if not bc.ID_RE.fullmatch(key_id):
            problems.append(f"keys/{path.name}: invalid key id")
        elif read_p256_public_key(path) is None:
            problems.append(f"keys/{path.name}: not a proper P-256 (secp256r1) public key")
        else:
            keys[key_id] = path
    return keys, problems


def contradictions(entries: list[dict]) -> list[str]:
    """Contradictions between valid entries that a single entry's check cannot see."""
    problems: list[str] = []
    by_repo_id: dict[int, str] = {}
    for e in entries:
        repo_id = e["source"].get("repositoryId")
        if repo_id is not None:
            if repo_id in by_repo_id:
                problems.append(f"{e['id']}: the repositoryId ({repo_id}) is already used by {by_repo_id[repo_id]}")
            by_repo_id.setdefault(repo_id, e["id"])
    return problems


def validate_dist(root: pathlib.Path, categories: set[str], now: dt.datetime | None = None) -> tuple[list[str], list[dict]]:
    """(problems, built entries) of dist/v1/catalog.json."""
    path = root / "dist" / "v1" / "catalog.json"
    if path.is_symlink() or not path.is_file():
        return ["dist/v1/catalog.json is missing (or not a regular file)"], []
    size = path.stat().st_size
    if size > bc.MAX_CATALOG_BYTES:
        return [f"dist: the catalog is {size} bytes; at most {bc.MAX_CATALOG_BYTES} (8 MiB) are allowed"], []
    raw = path.read_bytes()
    try:
        catalog = bc.parse_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return [f"dist: invalid JSON ({exc})"], []
    if not isinstance(catalog, dict):
        return ["dist: the root is not an object"], []
    problems: list[str] = []
    if tuple(catalog) != bc.CATALOG_KEYS:
        problems.append(f"dist: the top-level fields must be exactly {', '.join(bc.CATALOG_KEYS)}, in this order")
    schema_version = catalog.get("schemaVersion")
    if not bc._is_int(schema_version) or schema_version != bc.SCHEMA_VERSION:
        problems.append(f"dist: schemaVersion must be {bc.SCHEMA_VERSION}")
    if catalog.get("platform") != bc.PLATFORM:
        problems.append(f'dist: platform must be "{bc.PLATFORM}"')
    serial = catalog.get("catalogSerial")
    if not bc._is_int(serial) or not 1 <= serial <= bc.MAX_SERIAL:
        problems.append(f"dist: catalogSerial must be an integer between 1 and {bc.MAX_SERIAL}")
    generated, expires = bc.parse_time(catalog.get("generatedAt")), bc.parse_time(catalog.get("expiresAt"))
    if generated is None or expires is None:
        problems.append("dist: invalid generatedAt / expiresAt (YYYY-MM-DDTHH:MM:SSZ)")
    else:
        problem = bc.catalog_time_problem(generated, expires, now)
        if problem:
            problems.append(f"dist: {problem}")
    apps = catalog.get("apps")
    if not isinstance(apps, list):
        return problems + ["dist: missing apps list"], []
    if not apps:
        problems.append("dist: empty apps list (clients would reject it)")
    elif len(apps) > bc.MAX_ENTRIES:
        problems.append(f"dist: more than {bc.MAX_ENTRIES} entries (clients would reject the catalog)")
    ids: set[str] = set()
    for app in apps:
        app_id = app.get("id") if isinstance(app, dict) else None
        errors = bc.validate_entry(app, f"{app_id}.json", categories, built=True)
        problems.extend(f"dist/{app_id}: {e}" for e in errors)
        if isinstance(app_id, str):
            if app_id in ids:
                problems.append(f"dist/{app_id}: duplicate id")
            ids.add(app_id)
    if [a.get("id") for a in apps if isinstance(a, dict)] != sorted(ids):
        problems.append("dist: the entries are not sorted by id (or an id is repeated)")
    if not problems and bc.serialize(catalog) != raw:
        problems.append("dist: not the deterministic output of build_catalog.py (edited by hand?)")
    problems.extend(dist_icon_problems(root, apps))
    return problems, apps


def dist_icon_problems(root: pathlib.Path, apps: list) -> list[str]:
    """`dist/v1/icons` contains exactly the referenced icons, with the hash recorded in the catalog."""
    directory = root / "dist" / "v1" / bc.ICONS_DIR
    expected = {a["id"]: a["iconSha256"] for a in apps
                if isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("iconSha256"), str)}
    present = {p.name: p for p in directory.iterdir()} if directory.is_dir() else {}
    problems: list[str] = []
    for app_id, sha in sorted(expected.items()):
        path = present.pop(f"{app_id}.png", None)
        if path is None or path.is_symlink() or not path.is_file():
            problems.append(f"dist/{app_id}: the icon is missing (dist/v1/icons/{app_id}.png)")
        elif bc.sha256_hex(path.read_bytes()) != sha:
            problems.append(f"dist/{app_id}: the icon's hash differs from iconSha256")
    problems.extend(f"dist/v1/icons/{name}: not referenced by the catalog" for name in sorted(present))
    return problems


def verify_signature(root: pathlib.Path, openssl: str = "openssl") -> tuple[str, str | None]:
    """('valid', keyId) / ('missing', None) / ('invalid', reason)."""
    catalog = root / "dist" / "v1" / "catalog.json"
    sig_path = catalog.with_name("catalog.json.sig")
    if not sig_path.exists() and not sig_path.is_symlink():
        return "missing", None
    if sig_path.is_symlink() or not sig_path.is_file():
        return "invalid", "the signature file is not a regular file"
    if sig_path.stat().st_size > MAX_SIGNATURE_FILE:
        return "invalid", "signature file too large"
    try:
        document = bc.parse_json(sig_path.read_text(encoding="utf-8"))
        signatures = document["signatures"]
        if not bc._is_int(document.get("format")) or document.get("format") != 1 or not isinstance(signatures, list):
            return "invalid", "unknown signature format"
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return "invalid", "malformed signature file"
    keys, _ = trusted_keys(root)
    with tempfile.TemporaryDirectory() as tmp:
        for i, sig in enumerate(signatures[:MAX_SIGNATURES]):
            if not isinstance(sig, dict) or sig.get("algorithm") != SIGNATURE_ALGORITHM:
                continue
            key_id = sig.get("keyId")
            key = keys.get(key_id) if isinstance(key_id, str) else None
            if key is None:
                continue
            try:
                der = base64.b64decode(sig.get("value", ""), validate=True)
            except (ValueError, TypeError):
                continue
            der_path = pathlib.Path(tmp) / f"sig{i}.der"
            der_path.write_bytes(der)
            result = subprocess.run(
                [openssl, "dgst", "-sha256", "-verify", str(key), "-signature", str(der_path), str(catalog)],
                capture_output=True, check=False,
            )
            if result.returncode == 0:
                return "valid", key_id
    return "invalid", "no valid signature with a known public key"


def validate(root: pathlib.Path, require_signature: bool, openssl: str = "openssl") -> tuple[list[str], list[str]]:
    """(problems, notes)."""
    problems: list[str] = []
    notes: list[str] = []
    categories = bc.load_categories(root)
    try:
        entries = bc.load_entries(root)
    except bc.CatalogError as exc:
        problems.extend(str(exc).splitlines())
        entries = []
    problems.extend(contradictions(entries))
    dist_problems, dist_apps = validate_dist(root, categories)
    problems.extend(dist_problems)
    if entries and dist_apps and sorted(entries, key=lambda e: e["id"]) != dist_apps:
        notes.append("apps/ and dist/ differ: after merging, a maintainer rebuilds and re-signs dist")
    keys, key_problems = trusted_keys(root)
    problems.extend(key_problems)
    # The list of trusted keys comes from the repository: a pull request could add its own key there. The output
    # shows the reviewer which keys count as trusted and which one verified the signature (docs/SUBMISSION.md).
    notes.append("trusted keys in keys/: " + (", ".join(sorted(keys)) or "none"))
    status, detail = verify_signature(root, openssl)
    if status == "valid":
        notes.append(f"signature OK ({detail})")
    elif status == "invalid":
        problems.append(f"dist: invalid signature: {detail}")
    elif require_signature:
        problems.append("dist: catalog.json.sig is missing")
    else:
        notes.append("no signature (mandatory with --require-signature, as on the main branch)")
    return problems, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent.parent)
    parser.add_argument("--require-signature", action="store_true")
    parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args(argv)
    problems, notes = validate(args.root, args.require_signature, args.openssl)
    for note in notes:
        print(f"NOTE: {note}")
    if problems:
        print("ERROR:\n" + "\n".join(problems), file=sys.stderr)
        return 1
    print("OK: the catalog is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
