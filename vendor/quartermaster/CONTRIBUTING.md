# Contributing

This page is for developers working on Quartermaster. Start with [docs/architecture.md](docs/architecture.md) for
how the code is put together.

## Set up

Quartermaster runs on Python 3.11 (Debian 12) and 3.13 (Debian 13, the CardputerZero). CI tests both, each with the
library versions that Debian ships, because Pillow versions draw text slightly differently. Use one virtual
environment per set:

```sh
python3.13 -m venv .venv-13
.venv-13/bin/pip install pillow==11.1.0 numpy==2.2.4 pyserial pyyaml pytest pyflakes

python3.11 -m venv .venv-11
.venv-11/bin/pip install pillow==9.4.0 numpy==1.24.2 pyserial pyyaml pytest pyflakes
```

PyYAML is needed: without it the workflow tests are skipped silently.

## Run the tests

```sh
.venv-13/bin/python -m pyflakes quartermaster tests tools
.venv-13/bin/python -m pytest -q tests
.venv-11/bin/python -m pytest -q tests
```

No test touches a radio, a GPS, the kernel or the network: `tests/conftest.py` replaces each of them for every test,
and every web address points at a closed local port. A test that needs one of them gets a fake from `tests/fakes.py`
or an injected clock, launcher or reader.

The tests that check the AppStore package need the store's own install path policy and a built package. CI loads
both; to run them locally:

```sh
mkdir -p tests/vendor
curl -fsSL -o tests/vendor/install_path_policy.py \
  https://raw.githubusercontent.com/CardputerZero/packages/5d55615e69cda109bdf20ea4a8e69c528bc19374/.github/scripts/install_path_policy.py
QUARTERMASTER_STORE_DEB=$(.venv-13/bin/python tools/build_deb.py --out build) .venv-13/bin/python -m pytest -q tests
```

## Screens

Every screen is rendered by the tests and compared with the committed pictures in `docs/screens`. After a change to
the UI, redraw them and look at the difference before committing:

```sh
.venv-13/bin/python tools/render_screens.py --out docs/screens --scale 2 # CardputerZero guide
.venv-13/bin/python tools/render_screens.py --out docs/screens --diy    # both DIY HATs
.venv-13/bin/python tools/render_screens.py --out screenshots           # native 320 x 170 store images
```

## Run it on a computer

`python3 -m quartermaster --probe` lists the Wi-Fi adapters and GPS receivers it finds, then exits. The full app needs
the CardputerZero's framebuffer or a Waveshare HAT, so on a computer use the rendered screens above.

## Build the packages

```sh
python3 tools/build_deb.py --out build                  # quartermaster_<version>_all.deb, for the CardputerZero
python3 tools/build_deb.py --target pi --out build      # quartermaster-pi_<version>_all.deb, for a DIY Pi
```

The DIY SD card images are built from the Pi package by `tools/build_image.sh` in the `pi-images` workflow. The node
firmware in `firmware/quartermaster-node` is built with ESP-IDF 5.5 by its `build.sh`, and the resulting images are
copied into `quartermaster/assets/node`.

## Versions and releases

See [the release workflow](docs/releasing.md) for source validation, store submissions, resuming an
interrupted release, and the single distribution-status command.

A version lives in three places that change together: `quartermaster/__init__.py`, `app-builder.json` and the
heading of its section in `CHANGELOG.md`. The README and the guides name it too, and a test fails until they agree.
Update the documented release versions in `tests/release_versions.py` when promoting a stable release, including
the DIY version used by the guide's download examples.

`release.yml` builds and publishes the CardputerZero package for a `v<version>` tag. For `pi-v<version>`,
`release-pi.yml` publishes the DIY package and `pi-images.yml` publishes the images. The AppStore listing is
updated from the CardputerZero release with `czdev publish`.

Push an `r36max-v<version>` tag to start `release-r36max.yml`, or run **R36MAX ROCKNIX release** from the branch
containing the intended version and enter `r36max-v<version>` in the `tag` input. The tag must match the app version
in `app-builder.json`. The workflow builds and smoke-tests the ARM64 port, then publishes `quartermaster-r36max.zip`
and `SHA256SUMS` on the R36MAX release. GitHub's **Latest** release identifies the CardputerZero build.

## Code conventions

- **Standard library first.** The app depends only on Pillow, pyserial and what Debian ships. numpy is used only for
  alert tones. A new dependency needs a strong reason, because the CardputerZero has about 80 MB of free memory.
- **Workers never die.** A loop in a thread catches `Exception`, calls `faults.note("<what it was doing>")` and
  carries on. A thread that dies would leave the screen saying REC while nothing is logged.
- **Inject what touches the world.** Clocks, process launchers, file roots and readers are constructor arguments, so
  a test can drive them.
- **Distrust the air.** Anything heard from a radio can hold any bytes. Names go through `names.one_line` before they
  reach a log or the screen, and numbers parsed from tool output are range-checked.
- **One mode owns the radios.** Take them with `ownership.claim` before scanning and give them back with
  `ownership.release` (`quartermaster.system.ownership`).
- **Colors come from the theme.** Screens draw with the named colors of `ui.gfx`, so all four themes recolor them.
- **Words for both devices.** A message that names a key has a DIY Pi version too: the module's `PI_WORDS` table, or
  a `diy` flag fed from `app.square`. `tests/test_pi_words.py` walks every screen on both HATs to check it.
- **Imports name their module.** Every import is absolute (`from quartermaster.radio import wifi`), and a package
  imports only from the layers below it, as [docs/architecture.md](docs/architecture.md#code-map) shows.
- **Docstrings say why.** Every module starts with a docstring that says what it is for. Comments are kept for what
  the code cannot say itself, such as a hardware quirk or a site's limit.
- **American spelling**, in code and in the docs.

Every user-facing change gets a line in `CHANGELOG.md` and, where it changes how the app is used, an update to the
[user guide](docs/guide/README.md) and the [DIY guide](docs/diy.md).
