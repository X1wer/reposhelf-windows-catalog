# SPDX-FileCopyrightText: 2026 RepoShelf contributors
# SPDX-License-Identifier: Apache-2.0
"""Detached signature of the Windows catalog (docs/SCHEMA.md, "Signature").

Usage (from the repository root; the PRIVATE key is OUTSIDE the repository):

    python tools/sign_catalog.py --key catalog-win-2026a=C:/secure/place/catalog-win-2026a.key --passin env:RSW_KEY_PASS

Several keys (during a key rotation) are given with several --key options. --passin is the OpenSSL passphrase source
of an encrypted private key (an encrypted PKCS#8 PEM): env:<NAME> (an environment variable) or file:<path outside the
repository>. Give it once for all keys, or once per --key in the same order. Without --passin, OpenSSL asks for the
passphrase of an encrypted key itself. The passphrase is never printed or logged; `pass:` (the passphrase on the
command line) is refused because it would be visible in the process list and the shell history.

Output: dist/v1/catalog.json.sig

Algorithm: ECDSA P-256 / SHA-256 over the EXACT bytes of dist/v1/catalog.json, DER-encoded signature (base64). The
signature is made by the OpenSSL command-line tool; the Python standard library has no ECDSA.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_catalog as bc  # noqa: E402
import validate_catalog as vc  # noqa: E402

ALGORITHM = vc.SIGNATURE_ALGORITHM
SIGNATURE_FORMAT = 1
KEY_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class SigningError(Exception):
    pass


def _inside(path: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def check_passin(spec: str, root: pathlib.Path) -> str:
    """The OpenSSL `-passin` argument if it is an allowed form; otherwise a `SigningError`.

    Error messages never repeat the argument itself: a mistyped argument could contain the passphrase.
    """
    kind, sep, value = spec.partition(":")
    if sep and kind == "env" and ENV_NAME_RE.fullmatch(value):
        if value not in os.environ:
            raise SigningError(f"--passin env:{value}: the environment variable is not set")
        return spec
    if sep and kind == "file" and value:
        path = pathlib.Path(value)
        if _inside(path, root):
            raise SigningError("--passin file:...: the passphrase file must not be inside the repository")
        if not path.is_file():
            raise SigningError("--passin file:...: the passphrase file does not exist")
        return spec
    if sep and kind == "pass":
        raise SigningError("--passin pass:... is refused: the passphrase would be visible in the process list and the "
                           "shell history (use env:<NAME> or file:<path>)")
    raise SigningError("--passin must be env:<NAME> or file:<path outside the repository>")


def _passin_args(passin: str | None) -> list[str]:
    return ["-passin", passin] if passin else []


def sign_bytes(catalog: pathlib.Path, key: pathlib.Path, openssl: str = "openssl", passin: str | None = None) -> bytes:
    """DER-encoded ECDSA signature over the exact bytes of the file."""
    result = subprocess.run(
        [openssl, "dgst", "-sha256", "-sign", str(key), *_passin_args(passin), str(catalog)],
        capture_output=True, check=False,
    )
    if result.returncode != 0 or not result.stdout:
        raise SigningError(f"signing failed ({key.name}): {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def public_key_der(key: pathlib.Path, openssl: str = "openssl", passin: str | None = None) -> bytes:
    """The public key of the private key (SubjectPublicKeyInfo, DER)."""
    result = subprocess.run(
        [openssl, "pkey", "-in", str(key), *_passin_args(passin), "-pubout", "-outform", "DER"],
        capture_output=True, check=False,
    )
    if result.returncode != 0 or not result.stdout:
        raise SigningError(f"the key cannot be read ({key.name}; wrong passphrase or not a private key?)")
    return result.stdout


def check_dist(root: pathlib.Path) -> None:
    """Before signing: the dist is valid and built exactly from the current content of apps/.

    The signature authenticates the file for the clients, so a hand-edited, invalid or apps/-inconsistent dist (for
    example one smuggled in by a pull request) must never be signed.
    """
    try:
        entries = bc.load_entries(root)
    except bc.CatalogError as exc:
        raise SigningError(f"invalid entry(ies):\n{exc}") from exc
    problems, dist_apps = vc.validate_dist(root, bc.load_categories(root))
    problems = problems + vc.contradictions(entries)
    if problems:
        raise SigningError("the dist cannot be signed:\n" + "\n".join(problems))
    if sorted(entries, key=lambda e: e["id"]) != dist_apps:
        raise SigningError("the dist is not built from the current apps/ (first: tools/build_catalog.py --serial N)")


def build_signature_file(signatures: list[tuple[str, bytes]]) -> bytes:
    document = {
        "format": SIGNATURE_FORMAT,
        "signatures": [
            {"keyId": key_id, "algorithm": ALGORITHM, "value": base64.b64encode(der).decode("ascii")}
            for key_id, der in signatures
        ],
    }
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def _passins_for(keys: list, passin: str | list[str] | None) -> list[str | None]:
    if passin is None:
        return [None] * len(keys)
    if isinstance(passin, str):
        return [passin] * len(keys)
    if len(passin) == 0:
        return [None] * len(keys)
    if len(passin) == 1:
        return [passin[0]] * len(keys)
    if len(passin) != len(keys):
        raise SigningError("give --passin once for all keys, or once per --key")
    return list(passin)


def sign(root: pathlib.Path, keys: list[tuple[str, pathlib.Path]], openssl: str = "openssl",
         passin: str | list[str] | None = None) -> pathlib.Path:
    catalog = root / "dist" / "v1" / "catalog.json"
    if not catalog.is_file():
        raise SigningError("dist/v1/catalog.json is missing (first: tools/build_catalog.py)")
    if not keys:
        raise SigningError("at least one --key is needed")
    if len(keys) > vc.MAX_SIGNATURES:
        raise SigningError(f"at most {vc.MAX_SIGNATURES} keys (clients read at most {vc.MAX_SIGNATURES} signatures)")
    passins = _passins_for(keys, passin)
    for (key_id, key_path), key_passin in zip(keys, passins):
        if not KEY_ID_RE.fullmatch(key_id):
            raise SigningError(f"invalid key id: {key_id!r}")
        if _inside(key_path, root):
            raise SigningError(f"the private key must not be inside the repository: {key_path}")
        if not key_path.is_file():
            raise SigningError(f"key file not found: {key_path}")
        if key_passin is not None:
            check_passin(key_passin, root)
    check_dist(root)
    signatures: list[tuple[str, bytes]] = []
    for (key_id, key_path), key_passin in zip(keys, passins):
        # The key must be P-256 and its public part must equal the published keys/<id>.pub: otherwise the clients
        # (and the validator) would not accept the signature anyway, or a wrong key would be put into use.
        published = vc.read_p256_public_key(root / "keys" / f"{key_id}.pub")
        if published is None:
            raise SigningError(f"missing or not a P-256 public key: keys/{key_id}.pub")
        if public_key_der(key_path, openssl, key_passin) != published:
            raise SigningError(f"the given private key is not the pair of keys/{key_id}.pub")
        signatures.append((key_id, sign_bytes(catalog, key_path, openssl, key_passin)))
    out = catalog.with_name("catalog.json.sig")
    out.write_bytes(build_signature_file(signatures))
    # Verify the new signature with the same code that CI uses.
    status, detail = vc.verify_signature(root, openssl)
    if status != "valid":
        out.unlink()
        raise SigningError(f"the new signature cannot be verified: {detail}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path(__file__).resolve().parent.parent)
    parser.add_argument("--key", action="append", default=[], metavar="KEYID=PATH")
    parser.add_argument("--passin", action="append", default=[], metavar="SOURCE",
                        help="OpenSSL passphrase source of an encrypted key: env:<NAME> or file:<path>")
    parser.add_argument("--openssl", default="openssl")
    args = parser.parse_args(argv)
    try:
        keys = []
        for spec in args.key:
            key_id, sep, path = spec.partition("=")
            if not sep:
                raise SigningError(f"--key must be keyId=path ({spec!r})")
            keys.append((key_id, pathlib.Path(path)))
        out = sign(args.root, keys, args.openssl, args.passin)
        print(f"Done: {out.relative_to(args.root).as_posix()} ({len(keys)} signature(s))")
        return 0
    except SigningError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
