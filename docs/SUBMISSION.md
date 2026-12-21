<!-- SPDX-FileCopyrightText: 2026 RepoShelf contributors -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# Submission guide

## What can be submitted?

An open-source Windows app that:

1. is in a **public GitHub repository**;
2. publishes a **Windows file** as a **GitHub Release** asset: a portable `.zip` (or a single `.exe` whose name contains
   `portable`), an `.msix` / `.msixbundle` / `.appx` / `.appxbundle` package, an `.msi`, or an installer `.exe`. Source
   code alone is not enough;
3. uses an **OSI- or FSF-approved license**;
4. contains no known malicious behavior, its installer bundles no third-party offers or adware, and it asks for nothing
   (administrator rights, services, drivers) that its core function does not need.

Releases **signed with Authenticode** are strongly preferred: with `signers` or `signingCertSha256` in the entry, an
unsigned or differently signed file is never installed. Without them, the client records the signer seen at the first
installation ("trust on first use") and enforces it for later updates.

**Being listed in the catalog is not a security certification.** Inclusion is a technical and formal review, not a full
security audit.

By submitting, you agree that your contribution to the catalog data is dedicated to the public domain under
[CC0 1.0](../LICENSES/CC0-1.0.txt).

## How?

1. Fork the repository and create a new file: `apps/<id>.json` (format: [SCHEMA.md](SCHEMA.md); see the next section).
2. Optionally add an icon: `icons/<id>.png` (see [Icons](#icons)).
3. Run locally (on Windows with `python -X utf8 -I …`):
   - `python tools/validate_catalog.py`
   - `python -m unittest discover -s tools`
4. Open a pull request using the template. In the description include the repository link, whether you are the app's
   developer, the release file type, and – if the files are signed – the signer and how you checked it.
5. Do **not** change `dist/`: maintainers generate and sign it.

## What makes a good Windows entry?

```json
{
  "id": "notepad-plus-plus",
  "name": "Notepad++",
  "source": { "provider": "github", "repository": "notepad-plus-plus/notepad-plus-plus", "repositoryId": 33014811 },
  "summary": { "en": "A fast, free editor for text files and source code.", "hu": "Gyors, ingyenes szerkesztő szöveges fájlokhoz és forráskódhoz." },
  "keywords": ["text editor", "code editor", "szövegszerkesztő"],
  "category": "productivity",
  "assetFilter": "^npp\\.[0-9.]+\\.portable\\.(?:x64|arm64)\\.zip$",
  "installType": "portable",
  "executable": "notepad++.exe",
  "signers": [ { "cn": "NOTEPAD++", "o": "NOTEPAD++" } ]
}
```

- **`id`** – lower-case and stable: it is also the app's folder on the user's computer
  (`%LOCALAPPDATA%\Programs\RepoShelf Apps\<id>`) and can never change after publication. Usually the repository name
  in lower case.
- **`name`** – the app's own name as it presents itself; it becomes the Start menu shortcut name.
- **`summary`** – one sentence that **you write for this catalog** (never copied from the README, the website or another
  store), shown under the install button. Give at least `en`; `hu` is welcome. At most 200 characters per language.
- **`keywords`** – what people would type to find the app, in English and Hungarian. No duplicates (case is ignored).
- **`source.repositoryId`** – strongly recommended: `https://api.github.com/repos/<owner>/<repo>` → `id` (or
  `gh api repos/<owner>/<repo> --jq .id`). It protects users if the repository is deleted and recreated by someone else.
- **`installType`**, **`assetFilter`**, **`executable`** – make the choice of the release file unambiguous (below).
- **`signers`** or **`signingCertSha256`** – the expected signature of the main file (below).

### Choosing `installType`

| `installType` | Choose it when … | What the user sees |
|---|---|---|
| `portable` | the release has a portable `.zip` (or a single `*portable*.exe`). **The best choice when available.** | Installed into the user's own folder; no administrator rights, no Windows prompt; Start menu shortcut and an entry in *Settings → Apps*. |
| `msix` | the app is published as an MSIX / AppX package signed with a certificate Windows trusts. | Installed by Windows for the current user, no prompt. Windows refuses packages whose certificate it does not trust. |
| `msi` | the release offers an `.msi`. | Installed without the wizard; per-machine packages need the administrator prompt (UAC). |
| `exe` | the only Windows file is an installer `.exe`. | Inno Setup, NSIS and WiX Burn installers run silently, others with their own wizard; an installer that needs administrator rights shows the Windows prompt. |

Set `installType` whenever a release contains more than one kind of Windows file, so that the choice does not depend on
the client's default order (portable → msix → msi → exe). `executable` is only allowed with `portable` (or without
`installType`).

**`executable`** names the main program inside a portable package, as a relative path with `/` separators, after a
single common top-level folder is removed. For example, if every file of the `.zip` is inside `MyApp-1.2/`, the path of
`MyApp-1.2/bin/MyApp.exe` is `bin/MyApp.exe`. Give it whenever the package contains more than one `.exe` (updaters,
helpers, uninstallers); without it the client picks the only `.exe` at the top level, or the one whose name matches the
app or repository name.

### Writing `assetFilter`

The filter selects the candidate release files by their **whole** file name (case-sensitive). It is a restricted regular
expression with a bounded running time ([SCHEMA.md](SCHEMA.md#allowed-form-of-assetfilter)): repetition only on a single
character or character class, no counted repetition, at most two `*` / `+` in a pattern anchored with `^`.

| Good | Rejected | Instead |
|---|---|---|
| `^npp\.[0-9.]+\.portable\.(?:x64\|arm64)\.zip$` | `^npp\.\d+\.\d+\.\d+\.portable\.zip$` (three `+`) | one character class: `[0-9.]+` |
| `^(?!.*debug).*\.msi$` | `^(app-?)+setup\.exe$` (repeated group) | `^app-?setup\.exe$` |
| `^(?:MyApp\|MyApp-portable)\.zip$` | `^MyApp(?:-portable)?\.zip$` (optional group) | the alternation on the left |

The filter does not have to choose the processor architecture: the client reads it from the name (`x64`, `arm64`,
`x86` …) and prefers the computer's own. Use the filter to exclude variants (debug builds, other editions, an
architecture you do not want to offer). Files for other platforms, checksums and signatures are never candidates.

### Finding the signer (`signers`)

Check the **main file**: for `portable` the program named by `executable` (extract the `.zip` first, for example with
`Expand-Archive`), otherwise the release file itself (`.msix`, `.msi` or installer `.exe`). In PowerShell:

```powershell
$sig = Get-AuthenticodeSignature -FilePath .\notepad++.exe
$sig.Status                                          # must be Valid
$sig.SignerCertificate.GetNameInfo('SimpleName', $false)   # the Common Name (cn)
$sig.SignerCertificate.SubjectName.Format($true)     # every field of the subject, one per line: CN=…, O=…, L=…, C=…
```

- `Status` must be `Valid` (the signature is intact and chains to a root Windows trusts). `NotSigned`: leave out
  `signers`. A self-signed or otherwise untrusted certificate: use `signingCertSha256` instead.
- Copy `CN` into `cn` and `O` into `o` **exactly** (case, punctuation, spaces). If Windows shows a value in quotes (for
  example `O="Example, Inc."`), the quotes are not part of the value. Leave out `o` if the subject has no `O=`.
- `signers` survives certificate renewal as long as the name stays the same. If the developer has used several names,
  list each one (at most 10); a file matching any of them is accepted.
- To check the signer of past releases too, repeat the check on an older release file.

The SHA-256 fingerprint of the signing certificate (`signingCertSha256`, lower-case hex) – it pins one certificate, so
it must be updated when the certificate is renewed:

```powershell
(Get-FileHash -Algorithm SHA256 -InputStream ([IO.MemoryStream]::new($sig.SignerCertificate.RawData))).Hash.ToLowerInvariant()
```

### Icons

`icons/<id>.png` is optional: a PNG, square, 48–512 pixels (256 × 256 is a good size), at most 64 KiB, named after an
existing entry's `id`; nothing else may be in the folder ([SCHEMA.md](SCHEMA.md#icons)). Use **the app's own icon**,
unmodified apart from resizing – for example the PNG or ICO in the app's repository. `build_catalog.py` records its
SHA-256 in the built catalog, so the signed catalog authenticates the image too.

## Automatic checks (GitHub Actions, on every pull request)

`.github/workflows/validate.yml` runs the tool tests and `tools/validate_catalog.py --require-signature`. It checks:

- JSON syntax (no repeated keys, no `NaN`), the schema, required fields and unknown fields (typos), and that
  `iconSha256` is not written by hand;
- that `id` is unique, matches the file name and is not a Windows reserved device name;
- the repository path format (`owner/name`; a full URL is not accepted) and that the repository is not already listed
  under another ID; the same `repositoryId` in two entries;
- `summary` languages and lengths; invisible, control or bidirectional characters and leading or trailing white space in
  names, summaries, keywords and signer names; duplicate keywords (ignoring case);
- `installType`, the `executable` path rules and that `executable` is only used with portable packages, the shape of
  `signers` and `signingCertSha256` and their duplicates;
- the allowed form of `assetFilter` (bounded running time);
- the icons (format, size, no stray files);
- that `dist/v1/catalog.json` is valid (`"platform": "windows"`, serial, times, 1–20,000 entries, at most 8 MiB),
  the deterministic output of `build_catalog.py`, matches `dist/v1/icons/`, and is **signed** (also on pull requests: a
  submission does not change `dist`, so the existing signature stays valid);
- the public keys in `keys/` (only proper P-256 keys), listing which keys are trusted and which one verified the
  signature.

The action is pinned to a commit SHA, the workflow has read-only permissions, uses no secrets, and runs on
`pull_request` (not `pull_request_target`).

**What a green check does NOT prove:** a pull request runs the validator and workflow of its own version. If a pull
request changes anything outside `apps/` and `icons/` (`tools/`, `schema/`, `keys/`, `dist/`, `.github/`,
`categories.json`), the automatic result alone means nothing – see the reviewer's duties. It also does not check that
the repository exists, what its releases contain, or how they are signed.

## Human review

A passing automatic check is not enough. A maintainer (CODEOWNERS) checks by hand that:

1. the repository exists and is public, and `repositoryId` matches the ID reported by GitHub
   (`https://api.github.com/repos/<owner>/<repo>` → `id`);
2. recent releases contain the Windows file the entry selects: `assetFilter` and `installType` pick the intended file
   (and only intended ones), and `executable` exists in the portable package;
3. the main file of a recent release is signed as the entry says (`Get-AuthenticodeSignature`, see above): `Status` is
   `Valid` and `signers` / `signingCertSha256` match; the file is scanned for malware (for example with Microsoft
   Defender);
4. the license and the conditions above are met; the `summary` is original; the name, summary and keywords do not
   imitate another app (including look-alike spellings, for example Cyrillic letters); an icon is the app's own;
5. **the pull request touches only `apps/` (and `icons/`).** If it changes anything else:
   - `tools/`, `.github/`, `schema/`, `categories.json`: line-by-line review; a green validation is no evidence here,
     because the pull request ran its own validator;
   - `keys/`: a pull request adding or changing a public key is **never** merged (only maintainers decide which keys are
     trusted; the validation output lists the keys it trusts);
   - `dist/`: contributors may not change it; such a pull request is rejected (only maintainers build `dist`);
6. changing the `source` of an existing entry (another repository under the same `id`), or its `signers` /
   `signingCertSha256`, needs a separate justification – for a new signer, a confirmation by the developer.

After approval a maintainer merges the pull request, then rebuilds and signs the catalog:

```powershell
python -X utf8 -I tools/build_catalog.py --serial <the current serial + 1>
```

```powershell
python -X utf8 -I tools/sign_catalog.py --key catalog-win-2026a=<private key outside the repository> --passin env:RSW_KEY_PASS
```

```powershell
python -X utf8 -I tools/validate_catalog.py --require-signature
```

`sign_catalog.py` only signs a valid `dist` built from the current `apps/`, only with a key whose public part is
`keys/<keyId>.pub`, and verifies the result. The private key is an encrypted PKCS#8 file; its passphrase comes from an
environment variable (`env:<NAME>`) or a file outside the repository (`file:<path>`) and is never printed.

## Repository settings at publication (owner's duties)

These are configured in GitHub's settings; the repository content cannot enforce them:

1. **Protect `main`** (branch protection or ruleset): merge only through pull requests; at least one approval; "Require
   review from Code Owners"; "Dismiss stale approvals"; the `Catalog validation` check required; no force pushes or
   branch deletion; rules apply to administrators too (with a single maintainer this also blocks their own pull
   requests: a second maintainer is needed, or the administrator exception must be a conscious, documented choice).
2. **Actions:** the default `GITHUB_TOKEN` is read-only; workflows from outside contributors run only after approval; only
   GitHub's own actions and explicitly listed actions pinned to full commit SHAs are allowed; pull requests from forks get
   no secrets and no write access.
3. **Account:** two-factor authentication (preferably a hardware key) on the owner account; secret scanning and push
   protection enabled.
4. **The repository and default branch names must not change:** clients have the URL of `dist/v1/catalog.json` compiled
   in.
5. **Signing workflow (if the key ever becomes a GitHub Actions secret):** the key and its passphrase are *environment
   secrets* in a protected environment (required reviewer, `main` only); the workflow runs only on `workflow_dispatch` or
   a `push` to `main`, never on pull requests; the job itself builds `dist` from `apps/`, runs the full validation, signs
   with `--passin env:<NAME>`, verifies, and commits only the `dist` files; the key goes to a temporary file (`umask 077`)
   deleted by an `if: always()` step, without `set -x` or printing a secret; the serial is the previous one + 1; a
   `concurrency` group prevents parallel runs. *(This workflow does not exist: the maintainer signs locally.)*
6. **Key backup and rotation:** keep an offline backup of the encrypted private key and of its passphrase, separately.
   During a key change, sign with both keys (several `--key` options; `--passin` once for all keys or once per key) until
   a client release that knows the new key is widespread.
7. **Expiry:** after every change to `apps/` or `icons/`, and at the latest before `expiresAt`, rebuild `dist` with the
   next serial, sign it locally and validate it with `--require-signature`.

## What is not accepted?

- Summaries, descriptions or other text copied from the app's README or website, or from other stores and package
  catalogs (the catalog data is CC0-1.0, and the summary must be written for this catalog).
- Names, summaries or keywords imitating another app; icons that are not the app's own.
- Apps whose installers bundle third-party offers or adware, or releases that only contain source code.

## Removal

An entry can be removed if the repository disappears, the releases no longer contain a Windows file, the signer changes
without confirmation from the developer, or a security problem comes up. To request a removal, open an issue (or, for a
security problem, use the repository's private vulnerability reporting).
