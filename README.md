<!-- SPDX-FileCopyrightText: 2026 RepoShelf contributors -->
<!-- SPDX-License-Identifier: CC-BY-4.0 -->

# RepoShelf Windows catalog

A small, signed, searchable catalog of open-source Windows apps published as GitHub Releases, used by the
[RepoShelf Windows](https://github.com/X1wer/reposhelf-windows) app store. Each entry contains an app's name, its GitHub repository, a one-sentence summary written
for this catalog, keywords, a category and – optionally – data that helps choose and verify the right release file
(the permanent repository ID, an asset filter, the install type, the main program of a portable package, the expected
Authenticode signer or certificate fingerprints) and an icon. READMEs, release notes and the installable files
themselves RepoShelf Windows requests directly from the app's own repository. **This repository stores no installers
or app files.**

This catalog is separate from the Android RepoShelf catalog: it has its own repository, its own signing key and the
`"platform": "windows"` marker, so the Windows client never accepts an Android catalog, and the other way round.

*Magyarul:* a RepoShelf Windows alkalmazásbolt aláírt, kereshető katalógusa a GitHub Releases-ben közzétett, nyílt
forráskódú Windows-alkalmazásokról. Egy bejegyzés a nevet, a GitHub-repót, egy saját, egymondatos leírást,
kulcsszavakat, kategóriát és opcionális ellenőrző adatokat (például a várt Authenticode-aláírót) tartalmaz; telepítő-
vagy programfájlt a repó nem tárol.

> **Signing key:** `catalog-win-2026a` (`keys/catalog-win-2026a.pub`, ECDSA P-256, since 2026-12-21; not the Android
> catalog key). The maintainer signs each new `dist` locally with `tools/sign_catalog.py`; the private key is an
> encrypted file kept outside this repository.

**Being listed in the catalog is not a security certification.** Inclusion is a technical and formal review, not a
security audit. The apps are made by independent developers.

## Contents

| Path | Contents |
|---|---|
| `apps/<id>.json` | one file per app – this is what contributors edit |
| `icons/<id>.png` | optional icons of the entries |
| `categories.json` | the fixed category IDs |
| `dist/v1/catalog.json`, `dist/v1/catalog.json.sig` | the built catalog and its detached ECDSA P-256 signature – what the app downloads |
| `dist/v1/icons/` | copies of the icons referenced by the built catalog |
| `keys/` | public keys of the catalog signing keys |
| `schema/` | JSON Schema descriptions (documentation) |
| `tools/` | build, validation and signing tools (Python 3.10+, standard library only, OpenSSL for signatures) and their tests |
| `docs/SCHEMA.md` | the catalog format, compatibility rules and signature |
| `docs/SUBMISSION.md` | how to submit an app, what a good Windows entry is, automatic checks, human review, repository settings |

## Submitting an app

Read [docs/SUBMISSION.md](docs/SUBMISSION.md), add `apps/<id>.json` (and optionally `icons/<id>.png`) in a pull
request, and run the validation locally:

```powershell
python -X utf8 -I tools/validate_catalog.py
```

```powershell
python -X utf8 -I -m unittest discover -s tools
```

`-X utf8 -I` matters on Windows (UTF-8 output, isolated mode); elsewhere `python3 tools/validate_catalog.py` is enough.
The signature tests need `openssl` on the `PATH` (for example the one in Git for Windows' Git Bash); without it they
are skipped. Do not change `dist/`: maintainers build and sign it.

## Maintainer commands

```powershell
python -X utf8 -I tools/build_catalog.py --serial <previous serial + 1>
```

```powershell
$env:RSW_KEY_PASS = Read-Host -MaskInput "Catalog key passphrase"
python -X utf8 -I tools/sign_catalog.py --key catalog-win-2026a=<path to the private key outside the repository> --passin env:RSW_KEY_PASS
Remove-Item Env:RSW_KEY_PASS
```

```powershell
python -X utf8 -I tools/validate_catalog.py --require-signature
```

`--passin` takes an OpenSSL passphrase source: `env:<NAME>` or `file:<path outside the repository>`; the tool never
prints the passphrase and refuses `pass:<passphrase>` on the command line. (`Read-Host -MaskInput` needs PowerShell 7;
without `--passin`, OpenSSL asks for the passphrase itself.) If `openssl` is not on the `PATH` (for example in
PowerShell), give it to `sign_catalog.py` and `validate_catalog.py` with
`--openssl "C:\Program Files\Git\mingw64\bin\openssl.exe"`.

The serial may grow by at most 1000 at a time. The catalog must be rebuilt and re-signed before `expiresAt` (90 days
by default), or clients stop accepting updates and say that the catalog may be out of date.

## License

| What | License |
|---|---|
| Catalog data: `apps/`, `categories.json`, `dist/v1/catalog.json` and `.sig`, `schema/`, `keys/` | [CC0 1.0](LICENSES/CC0-1.0.txt) – public domain dedication |
| Tools and CI: `tools/`, `.github/` | [Apache License 2.0](LICENSES/Apache-2.0.txt) |
| Documentation: `README.md`, `docs/` | [CC BY 4.0](LICENSES/CC-BY-4.0.txt) |
| App icons: `icons/`, `dist/v1/icons/` | the apps' own icons, owned by their respective owners; included only to identify the apps |

See [LICENSE](LICENSE). Contributions to the catalog data are accepted under CC0 1.0. Names of apps are used only to
identify them and belong to their owners. "GitHub" is a trademark of GitHub, Inc., and "Windows" a trademark of
Microsoft Corporation; this project is not affiliated with either.

Security problems with a catalog entry or the tools: please report them privately through the repository's "Report a
vulnerability" feature (enabled when the repository is published).
