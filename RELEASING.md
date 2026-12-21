# Releasing a new version

You never build anything on your PC. GitHub Actions builds, tests and publishes every release. Installed copies of PoeGoat find the new release by themselves.

## Normal flow: a pull request, then merge

1. On a branch, make the changes, run `python scripts/bump_version.py patch` (or `minor`/`major`), and add a `## vX.Y.Z` section to the top of `CHANGELOG.md`. That section becomes the release notes.
2. Open a pull request. **Actions → ci** runs the full Windows build on it.
3. Review the changelog and the changes, then **merge**.
4. That's the release. Because the merge changed `__version__` on `main`, **Actions → release** creates the `vX.Y.Z` tag on the merged commit and publishes it about 10 minutes later. A merge that doesn't change the version never releases, and a version that's already released is skipped.

## Or: push a tag by hand

```
python scripts/bump_version.py patch      # or: minor | major | 1.2.3
git commit -am "Release v0.3.1"
git tag v0.3.1
git push origin main v0.3.1
```

Then:

1. **Wait about 10 minutes.** Watch **Actions → release** on GitHub. That workflow:
   1. checks that the tag matches `__version__`;
   2. runs all tests;
   3. builds `PoeGoat.exe` (PyInstaller, onedir) and self-tests it;
   4. builds `PoeGoat-Setup-X.Y.Z.exe` (Inno Setup);
   5. installs it silently, self-tests it and uninstalls it again;
   6. writes `SHA256SUMS.txt`;
   7. publishes the GitHub Release with both files.
2. **Users update automatically.** Everyone's PoeGoat checks for updates when it starts (at most every 6 hours), shows **Update to vX.Y.Z**, and updates itself on one click.

That's all. `bump_version.py` prints the exact commands for the new number.

## Where the version lives

There is exactly one place: `__version__` in `app/tradefinder_app/__init__.py`. Everything else reads it from there:
- PyInstaller stamps it into `PoeGoat.exe`.
- The installer (`installer/poegoat.iss`) reads it back from the exe. The workflow also passes it explicitly.
- `release.yml` refuses a tag that doesn't match it.
- The updater compares it with the latest release's tag.

Use plain `X.Y.Z` versions and `vX.Y.Z` tags. The updater only accepts installers named `PoeGoat-Setup-X.Y.Z.exe` that match the tag.

## If something goes wrong

| Problem | Fix |
|---|---|
| The release job failed at "Tag must match `__version__`" | You tagged without bumping, or bumped to a different number. Delete the tag (`git tag -d vX.Y.Z && git push origin :refs/tags/vX.Y.Z`), run `bump_version.py`, commit, then tag and push again. |
| The release job failed later (a test, the build) | Fix the problem on `main`. Then delete the tag as above and tag the fixed commit again. No Release is created until every step passes. |
| A bad version went out | Publish a fixed **higher** version. The updater never moves to a lower version, so a bad release is fixed by releasing the next number. You can also delete the bad Release; the API then reports the previous release as "latest". |
| You want to test before tagging | Every push to `main` and every PR runs **Actions → ci**. It runs the same full Windows build, including the installer and an install/uninstall test. Download the installer from that run's **Artifacts**. |

## First-time setup (once)

1. Create the GitHub repository **`scoogii/poegoat`**, public, and empty: no README, license or .gitignore, because this repo already has them.
2. Push:
   ```
   git remote add origin https://github.com/scoogii/poegoat.git
   git push -u origin main
   ```
3. On GitHub, check **Settings → Actions → General**:
   - Actions are allowed.
   - *Workflow permissions* is set to **Read repository contents** (the default). `release.yml` asks for `contents: write` itself, so you don't need to change this.
4. Optional, recommended:
   - Turn on 2FA (or a passkey) for your GitHub account.
   - Turn on **Settings → Code security → Private vulnerability reporting**.
5. Publish the first release:
   ```
   git tag v0.3.0
   git push origin v0.3.0
   ```
   After about 10 minutes, `https://github.com/scoogii/poegoat/releases/latest` has the installer. Send that link to your friends.

There are no secrets or signing keys to set up. If you ever rename or move the repository, change `GITHUB_REPO` in `app/tradefinder_app/__init__.py` and release a new version. Already installed copies keep using the old name until they have updated once, and GitHub redirects renamed repositories.
