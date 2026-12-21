<!-- SPDX-FileCopyrightText: 2026 RepoShelf contributors -->
<!-- SPDX-License-Identifier: CC0-1.0 -->
## Add or change an app

- **Repository:** https://github.com/<owner>/<repo>
- **I am the developer:** yes / no (if no: how do you know the developer agrees?)
- **Release file type (`installType`) and an example release file name:**
- **Authenticode signer of the main file (`signers`: CN and O), if signed, and how you checked it:**
- **Signing certificate SHA-256 (`signingCertSha256`), if known, and its source:**

### Checklist

- [ ] I changed only `apps/<id>.json` (and, optionally, `icons/<id>.png`). Maintainers generate and sign `dist/`.
- [ ] `python tools/validate_catalog.py` passes locally.
- [ ] The repository is public and its GitHub Releases contain a Windows file (a portable `.zip`, `.msix`, `.msi` or
      installer `.exe`), not only source code.
- [ ] The `summary` is written for this catalog (not copied from the README, the website or another store).
- [ ] The icon, if any, is the app's own icon.
- [ ] The license is OSI- or FSF-approved.
- [ ] I agree that my contribution to the catalog data is released under CC0 1.0.

> Being listed in the catalog is not a security certification. Inclusion needs a maintainer's approval.
> See [docs/SUBMISSION.md](../docs/SUBMISSION.md).
