# Releasing EduAssess OSS (maintainer guide)

This is the maintainer checklist for cutting a release. Nothing here
publishes automatically; each step is done deliberately by the
maintainer. **Do not publish to PyPI until the maintainer decides the
project is ready for it** — GitHub releases are enough while the
project is alpha and has no live school users yet.

## 1. Prepare

1. Bump the version in all three places (keep them identical):
   `pyproject.toml`, `eduassess/__init__.py`,
   `eduassess_django/__init__.py`.
2. Add a dated section to `CHANGELOG.md` (Keep a Changelog format).
   State honest limits (mock/synthetic evaluation, no live users)
   rather than marketing claims.
3. Update the README "What's in vX.Y" section and honest-status line.

## 2. Verify locally

```bash
python3 -m unittest discover -s tests -v
python3 -m eduassess eval --report /tmp/eval-report.md
python3 -m eduassess demo
python3 -m compileall -q eduassess eduassess_django
```

With Django available (venv), also run the demo smoke:
migrate the demo project, `seed_demo` twice (idempotent), and check
`makemigrations --check --dry-run` reports no missing migrations.

Secret scan before pushing (no keys, tokens, or real student data):

```bash
grep -RInE 'sk-[A-Za-z0-9]|api[_-]?key\s*=\s*["'\''][^"'\'']+' \
  --exclude-dir=__pycache__ . || echo "no obvious secrets"
```

## 3. Build distribution artifacts (local verification only)

```bash
python3 -m pip install --upgrade build   # in a venv
python3 -m build                          # writes dist/ (gitignored)
python3 - <<'PY'
import tarfile, zipfile, glob
for path in sorted(glob.glob("dist/*")):
    print(path)
    names = (tarfile.open(path).getnames() if path.endswith(".tar.gz")
             else zipfile.ZipFile(path).namelist())
    for name in names:
        print(" ", name)
PY
```

Check the wheel contains `eduassess/`, `eduassess_django/` (including
templates and migrations), and that the sdist contains `README.md`,
`CHANGELOG.md`, `LICENSE`, `docs/`, `examples/`, and `tests/`.
**Never commit `dist/` or `build/`** — they are gitignored build
artifacts, not source.

Optionally verify a clean install from the wheel in a fresh venv:

```bash
python3 -m venv /tmp/eduassess-check
/tmp/eduassess-check/bin/pip install dist/eduassess_oss-*.whl
/tmp/eduassess-check/bin/eduassess eval
```

## 4. Tag and GitHub release

After the release commit is on `main` and verified there:

```bash
git tag -a vX.Y.Z -m "EduAssess OSS vX.Y.Z"
git push origin vX.Y.Z
```

Then create a GitHub release from the tag, pasting the CHANGELOG
section. Attach the locally built sdist/wheel only if you want
downloadable artifacts; say plainly in the notes what is
mock/synthetic and what has not been run against a real provider or
live school yet. Close or comment on the roadmap issues the release
addresses — factually, without claiming users or adoption that does
not exist.

## 5. PyPI (only when the maintainer decides)

Prerequisites: a PyPI account with 2FA, the `eduassess-oss` name
available/owned, and a decision that alpha software is ready for
public installation. Prefer Trusted Publishing (OIDC) from GitHub
Actions over long-lived API tokens; if a token is used, scope it to
this project and store it only in the CI secret store.

```bash
python3 -m pip install --upgrade twine
python3 -m twine check dist/*
# TestPyPI first:
python3 -m twine upload --repository testpypi dist/*
# then, after verifying the TestPyPI install:
python3 -m twine upload dist/*
```

Note: the CI workflow file (`.github/workflows/ci.yml`) must be
active on GitHub before any Actions-based publishing can work; if it
is not yet pushed/active, publish manually from a trusted machine or
wait. Never paste a PyPI token into chat, code, or an issue.
