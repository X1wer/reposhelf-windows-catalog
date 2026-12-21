<!-- SPDX-FileCopyrightText: 2026 RepoShelf contributors -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Windows catalog schema – schemaVersion 1

The RepoShelf Windows catalog is a public list of open-source **Windows** apps published as GitHub Releases. It
contains only the data needed for searching, identification and choosing the right release file. READMEs, release
notes and the installable files themselves are not part of it: RepoShelf Windows requests them directly from the
listed repository.

This catalog is separate from the Android catalog (`reposhelf-catalog`): it has its own repository, its own signing key
and its own `platform` marker, so an Android catalog can never be accepted by the Windows client or the other way
round.

**Being listed in the catalog is not a security certification.**

## Files

| File | Role |
|---|---|
| `apps/<id>.json` | One app's entry. Contributors edit these (one app per file → few merge conflicts). |
| `icons/<id>.png` | Optional icon of an entry (see [Icons](#icons)). |
| `categories.json` | The fixed list of category IDs. |
| `schema/app-entry.v1.schema.json` | JSON Schema (draft 2020-12) of an entry – documentation; the Python validator is authoritative. |
| `schema/catalog.v1.schema.json` | JSON Schema of the built catalog – documentation. |
| `dist/v1/catalog.json` | The built catalog downloaded by the app. Generated; never edited by hand. |
| `dist/v1/catalog.json.sig` | Detached signature(s) of `catalog.json`. |
| `dist/v1/icons/<id>.png` | Copies of the icons referenced by the built catalog. Generated. |
| `keys/<keyId>.pub` | Public keys of the catalog signing keys (PEM). Private keys are never in the repository. |
| `tools/` | `build_catalog.py` (validate and build), `validate_catalog.py` (CI validation), `sign_catalog.py` (signing), tests. |

## The built catalog (`dist/v1/catalog.json`)

```json
{
  "schemaVersion": 1,
  "platform": "windows",
  "catalogSerial": 1,
  "generatedAt": "2026-12-21T00:00:00Z",
  "expiresAt": "2027-03-21T00:00:00Z",
  "apps": [ { "...": "entries, sorted by id" } ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `schemaVersion` | yes | Major schema version. A client only processes the major versions it knows (see below). |
| `platform` | yes | Always `"windows"`. The client rejects any other value. |
| `catalogSerial` | yes | Monotonically increasing integer, 1 … 2^40. Clients reject a catalog with a lower serial than the one they accepted (rollback protection); an equal serial is only accepted with identical content. `build_catalog.py` allows increasing it by at most 1000 at a time (against typos). |
| `generatedAt` | yes | Build time (ISO 8601, UTC, `YYYY-MM-DDTHH:MM:SSZ`). Clients reject a catalog generated more than 24 hours in the future. |
| `expiresAt` | yes | Until when the catalog counts as fresh: after `generatedAt`, at most 366 days later (90 days recommended). **Clients do not accept an already expired catalog from the network**; they keep their existing catalog and say that it may be out of date. |
| `apps` | yes | The entries (1–20,000). Clients do not accept an empty catalog. |

The build is deterministic: UTF-8 without BOM, LF line endings, two-space indentation, entries sorted by `id`, a final
newline. The file may be at most 8 MiB.

## An entry (`apps/<id>.json`)

```json
{
  "id": "notepad-plus-plus",
  "name": "Notepad++",
  "source": { "provider": "github", "repository": "notepad-plus-plus/notepad-plus-plus", "repositoryId": 33014811 },
  "summary": { "en": "A fast, free editor for text files and source code.", "hu": "Gyors, ingyenes szerkesztő szöveges fájlokhoz és forráskódhoz." },
  "keywords": ["text editor", "szövegszerkesztő"],
  "category": "productivity",
  "assetFilter": "^npp\\.[0-9.]+\\.portable\\.(?:x64|arm64)\\.zip$",
  "installType": "portable",
  "executable": "notepad++.exe",
  "signers": [ { "cn": "NOTEPAD++", "o": "NOTEPAD++" } ]
}
```

| Field | Required | Rule | Purpose |
|---|---|---|---|
| `id` | yes | `^[a-z0-9][a-z0-9._-]{1,63}$`, not ending with `.` (Windows drops a trailing dot from folder names), unique, equal to the file name; the part before the first `.` must not be a Windows reserved device name (`con`, `prn`, `aux`, `nul`, `com0`–`com9`, `lpt0`–`lpt9`) | Stable catalog ID. Also the name of the app's folder on the user's computer. Cannot change after publication. |
| `name` | yes | 1–100 characters (UTF-16 units) after trimming; no control, invisible or bidirectional-override characters (see [Safe text](#safe-text)) | Displayed name, search, Start menu shortcut name. |
| `source.provider` | yes | currently only `github` | Source provider. Clients skip entries with an unknown provider (forward compatibility). |
| `source.repository` | yes | `owner/name`: owner `^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$` (no `--`, no trailing `-`), name `^[A-Za-z0-9._-]{1,100}$` and not `.` or `..` | The repository path (not a full URL). |
| `source.repositoryId` | recommended | positive integer, at most 2^53 | GitHub's permanent repository ID. If a repository with a different ID appears under the name (the original was deleted and someone recreated it), clients refuse to install or update from it. |
| `summary` | no | an object of 1–10 language keys (`^[a-z]{2}(?:-[A-Z]{2})?$`); each value 1–200 characters (UTF-16 units), safe text | A one-sentence description **written for this catalog** (never copied from the app's README or website), shown under the big install button. Clients use the user's interface language, then `en`, then the GitHub repository description. |
| `keywords` | no | up to 30, each 1–40 characters, safe text; no duplicates (case-insensitive) | Search keywords – English and Hungarian are welcome. Clients search ignoring accents and case. |
| `category` | yes | one of `categories.json` | Category. Clients treat an unknown category as `other`. |
| `assetFilter` | no | a **restricted** regular expression of at most 200 characters (see below) | Selects the candidate release files by file name. |
| `installType` | no | one of `portable`, `msix`, `msi`, `exe` | Only release files of this type are considered. Without it, the client chooses by its own preference order (portable → msix → msi → exe). |
| `executable` | no | relative path with `/` separators; 1–200 characters; every segment `^[^<>:"/\\|?*\x00-\x1f]+$`, not `.` or `..`, not ending with `.` or space; must end with `.exe` (any case). Only allowed when `installType` is absent or `portable`. | The main program inside a portable package (after a single common top-level folder is removed). Without it, the client picks the only `.exe` at the top level, or one whose name matches the app or repository name. |
| `signers` | no | 1–10 objects `{ "cn": <1–200 chars>, "o": <1–200 chars, optional> }`, safe text, no duplicates | Expected Authenticode publisher of the main file: the signature must be valid, chain to a root trusted by Windows, and the signing certificate's Common Name (and Organization, if given) must be exactly equal. Survives certificate renewal. |
| `signingCertSha256` | no | 1–10 lower-case, 64-digit hex values, no duplicates | Expected SHA-256 fingerprint(s) of the signing certificate (DER). Accepted also when Windows does not trust the issuer (for example a self-signed certificate), but the signature itself must be valid. |

If `signers` and/or `signingCertSha256` are present, the main file must match **at least one** of them; an unsigned or
differently signed file is never installed. Without them, the client records the signer seen at the first installation
("trust on first use") and enforces it for later updates.

Built-only field (added by `build_catalog.py`, rejected in `apps/*.json`):

| Field | Rule | Purpose |
|---|---|---|
| `iconSha256` | lower-case, 64-digit hex | SHA-256 of `icons/<id>.png`. The client only shows an icon whose bytes match, so the signed catalog authenticates the image too. |

Unknown fields are rejected by the validator in `apps/*.json` (to catch typos) but ignored by clients in the built
catalog (forward compatibility).

Category IDs: `communication`, `development`, `education`, `games`, `graphics`, `internet`, `maps`, `multimedia`,
`productivity`, `reading`, `science`, `security`, `system`, `utilities`, `other`.

### Release file types

The client classifies release files by extension; everything else (source archives, checksums, signatures, other
platforms) is never offered for installation.

| `installType` | Extensions | How RepoShelf Windows installs it |
|---|---|---|
| `portable` | `.zip`, or a single `.exe` whose name contains `portable` | Extracted into the user's own folder (`%LOCALAPPDATA%\Programs\RepoShelf Apps\<id>`), Start menu shortcut, entry in *Settings → Apps*. No administrator rights, no Windows prompt. |
| `msix` | `.msix`, `.msixbundle`, `.appx`, `.appxbundle` | Windows' own package manager, for the current user. No Windows prompt. Windows refuses packages whose certificate it does not trust. |
| `msi` | `.msi` | Windows Installer without its wizard. Per-machine packages need the Windows administrator prompt (UAC); the app says so before installing. |
| `exe` | other `.exe` files (installers) | Known installer types (Inno Setup, NSIS, WiX Burn) silently; unknown ones with their own wizard. Installers that need administrator rights show the Windows prompt; the app says so before installing. |

Names containing `linux`, `mac`, `macos`, `osx`, `darwin`, `android`, `ios`, `freebsd`, or ending in `.apk`, `.dmg`,
`.pkg`, `.deb`, `.rpm`, `.appimage`, `.tar.gz`, `.7z`, `.sig`, `.asc`, `.sha256`, `.sha512`, `.md5`, `.txt`,
`.json`, `.yml` are never candidates. The processor architecture is taken from the name (`x64`/`amd64`/`win64`/
`x86_64`, `arm64`/`aarch64`, `x86`/`win32`/`i386`/`i686`/`ia32`); the client prefers the computer's own architecture,
then a compatible one (x64 on ARM64, x86 on x64), then files without an architecture in the name.

### Allowed form of `assetFilter`

The same restricted syntax as in the Android catalog. The filter runs on the user's computer against file names chosen
by the repository owner, so only patterns with a predictably bounded running time are accepted. The client additionally
matches with a timeout.

- printable ASCII only, at most 200 characters;
- allowed: literals, `.`, character classes (`[a-z0-9.]`, not nested), `\d` `\w` `\s`, escaped punctuation (`\.`), `^`
  `$`, alternation (`a|b`), groups (`(...)`, `(?:...)`), lookahead (`(?=...)`, `(?!...)`);
- repetition (`*`, `+`, `?`) **only on a single character or character class**, never on a group; no lazy (`*?`),
  possessive (`*+`) or counted (`{2,5}`) repetition, backreferences, lookbehind, named groups or flags (`(?i)`);
- cost limit: 8 points for every `*` and `+`, 1 point for every `?` and `|`, 8 more points if the pattern does not start
  with `^` (or has a top-level `|`); the total must be at most 22.

Matching is case-sensitive and searches the file name (anchor the pattern with `^` and `$` to match the whole name).

### Safe text

`name`, `summary` values, `keywords`, `signers[].cn` and `signers[].o` must not contain any code point of the Unicode
general categories Cc (control), Cf (format: zero-width, bidirectional controls, soft hyphen …), Cs (unpaired
surrogate), Co (private use), Cn (unassigned), Zl and Zp (line and paragraph separators), and must not start or end with
white space. The check is per code point, so emoji and other supplementary-plane characters are allowed. (This is the
same rule as in the Android catalog.)

## Icons

`icons/<id>.png` is optional. Rules: a PNG file (checked by signature and IHDR), square, 48–512 pixels, at most 64 KiB,
belonging to an existing entry; nothing else may be in the folder. `build_catalog.py` adds `iconSha256` to the entry and
copies the file to `dist/v1/icons/<id>.png`. The client downloads `icons/<id>.png` next to `catalog.json` and only shows
it if its SHA-256 matches. Use the app's own icon.

## Compatibility and versioning

- **Backward-compatible extension** (a new optional field): `schemaVersion` stays the same; older clients ignore unknown
  fields.
- **Incompatible change:** a new major version (`schemaVersion: 2`) on a **new path** (`dist/v2/catalog.json`). During
  the transition `dist/v1/` keeps being updated.
- A client that receives a newer `schemaVersion` than it supports keeps its last valid catalog and tells the user to
  update the app.
- Clients skip invalid entries one by one. If more than 20% of the entries are invalid, the whole catalog is rejected and
  the previous one stays in use. Entries with an unknown provider are not invalid: they are skipped and not counted.
- **The validator must never be more permissive than the client.** Anything the client would reject must also be rejected
  by the tools here; both rule sets change together.

## Signature

Next to `dist/v1/catalog.json` there is a detached signature, `dist/v1/catalog.json.sig`. It covers the **exact bytes**
of the catalog file (`.gitattributes` fixes LF line endings; the `.sig` file is treated as binary).

```json
{"format": 1, "signatures": [{"keyId": "catalog-win-2026a", "algorithm": "ecdsa-p256-sha256", "value": "<base64 DER>"}]}
```

- Algorithm: ECDSA P-256 / SHA-256, DER-encoded signature, base64. Clients skip signatures with an unknown `algorithm`.
- Several signatures are allowed (key rotation; clients read at most 8, and the file may be at most 16 KiB). A client
  accepts the catalog if at least one signature made with a public key compiled into the app (`keyId` → key) is valid.
  If the signature is missing or invalid, the previous valid catalog stays in use.
- Public keys: `keys/<keyId>.pub` (PEM, SubjectPublicKeyInfo; P-256 only). The private key never enters the repository.
- Signing: `python tools/sign_catalog.py --key <keyId>=<path to the private key outside the repository>` (an encrypted
  key's passphrase with `--passin env:<NAME>`); checking: `python tools/validate_catalog.py --require-signature`.
- **The signing key** is `catalog-win-2026a` (P-256, since 2026-12-21). It is not the Android catalog key.
