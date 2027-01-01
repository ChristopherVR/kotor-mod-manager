<p align="center">
  <a href="https://christophervr.github.io/kotor-mod-manager/">
    <img src="docs/images/readme.webp" alt="KOTOR Mod Manager" width="100%">
  </a>
</p>

<p align="center">
  <strong>Install community mod builds for Star Wars: Knights of the Old Republic I &amp; II.</strong><br>
  Choose a build and the app downloads, unpacks, and installs your picks in the recommended order.
</p>

<p align="center">
  <a href="https://github.com/ChristopherVR/kotor-mod-manager/releases/latest/download/KOTOR-Mod-Installer.exe"><strong>Download for Windows</strong></a>
  &nbsp; ✦ &nbsp;
  <a href="https://github.com/ChristopherVR/kotor-mod-manager/releases/latest/download/KOTOR-Mod-Installer-linux-x86_64"><strong>Download for Linux</strong></a>
</p>

<p align="center">
  <a href="https://christophervr.github.io/kotor-mod-manager/#screens">Tour the app</a> ·
  <a href="#get-started-in-4-steps">Get started</a> ·
  <a href="#frequently-asked">Get help</a> ·
  <a href="https://github.com/ChristopherVR/kotor-mod-manager/releases">Release notes</a>
</p>

## Get started in 4 steps

You’ll need a 64-bit PC, a copy of either game, and a [DeadlyStream](https://deadlystream.com/) account.
The app downloads mods from their original sources using your accounts.

1. **Open the download.** On Windows, run `KOTOR-Mod-Installer.exe`. On Linux,
   right-click `KOTOR-Mod-Installer-linux-x86_64`, open **Properties**, allow it
   to run as a program, then open it. That single file contains the app.
2. **Connect your game.** Follow the setup guide or open **Settings > Game Installs**
   to [add your game folder](docs/images/05-game-installs.png). Under **Account**,
   sign in to DeadlyStream. If the build uses [Nexus Mods](#mods-hosted-on-nexus-mods),
   add your personal API key there too.
3. **Choose your mods.** In **Builds**, pick a list for your game. Leave everything
   checked for the full build, or uncheck the extras you don’t want. The **Install**
   button shows how many mods you’ve selected.
4. **Start the install.** Click **Install** and watch the progress in **Activity log**.
   The app runs TSLPatcher for you. Some sites will ask you to click a download
   button or finish a manual step.

> [!TIP]
> Back up your game folder before a big install. You can switch loose files on
> and off, but some patches change shared game files permanently.

## See it in action

<a href="https://christophervr.github.io/kotor-mod-manager/#screens">
  <img src="docs/images/tour.gif" alt="A tour of builds, installed mods, conflicts, and settings" width="100%">
</a>

| What you want to do | Where to go |
| --- | --- |
| Install a community build or [make your own](#make-your-own-build) | [Builds](docs/images/01-builds.png) |
| Search, turn mods on or off, or import an archive or folder | [Installed mods](docs/images/library-search.gif) |
| See which mods change the same files or are incompatible | [Conflicts](docs/images/03-conflicts.png) |
| Follow an install or export a log for a bug report | [Activity log](docs/images/06-activity.png) |
| Change the language, choose a download folder, or check for updates | [Settings](docs/images/04-settings.png) |

## Make your own build

On **Builds**, choose **New build** and pick what to start from:

- One or more official builds for that game. Mods they share are only installed once.
- A guide page from the web, if you have a link to one.
- Nothing at all, and add every mod yourself.

You can then change it as much as you like:

- **Add mod** takes a link to a mod's page or download, or a file or folder on your
  computer. You choose which mod it installs after. When two mods change the same
  file, the one installed later wins.
- Right-click a mod to take it out of the build, or to open **Install choices**:
  which installer option to use, which files to leave out, and which old files to
  delete.
- The share button saves the build as a small file you can send to someone else.
  They open it from **New build**. It holds the list and your choices, not the mods
  themselves, so anything you added from your own computer has to be added again there.

The official builds never change when you edit your own.

## Play on a phone or tablet

**Builds** also has lists for KOTOR 1 and KOTOR 2 on Android, iPhone, and iPad. They
install on your computer first, in a folder of their own, so the game you play on your
computer stays as it is:

1. Make that folder and add it under **Settings > Game Installs**.
   - KOTOR 1: a separate copy of your game folder.
   - KOTOR 2: a new, empty folder called `mods_english`, inside a folder called `dlc`.
     If the app is set to German or Spanish, call it `mods_german` or `mods_spanish`.
2. Pick a **Mobile** build and install it into that folder. On iPhone and iPad,
   answer yes when the app asks to change the file names to lower case.
3. Move the finished files to your device. For KOTOR 2, that is the whole `dlc` folder.
   **Open build guide** explains how.

## Downloads and accounts

### Mods hosted on Nexus Mods

Open [your Nexus account](https://www.nexusmods.com/users/myaccount?tab=api),
find **Personal API Key**, then paste it under **Settings > Account** in the app.

- **Free accounts** need one click per mod. Choose **Mod manager download** on
  each Nexus page that opens.
- **Premium accounts** can download automatically.

### GameFront and other sites

Sign in under **Settings > Account > GameFront**. Tick **Stay logged in** to
keep your account connected between sessions. Click **Download** when the mod
page opens. The app saves the file in the right folder. If the window gets
stuck, close it to open the page in your regular browser and see where to save
the archive.

MEGA, Google Drive, GitHub, Dropbox, the NTCore 4GB Patch page, and direct
links download automatically. Patch links beside a mod’s name come with the
main download. Look for the manual badge on other sites.

For **Cutscenes Rescaled**, pick a resolution before downloading. KOTOR II
also gets the matching add-on pack. After extraction, choose your subtitles
and legal screens. You can also opt into the extra KOTOR II mod cutscenes.

## Frequently asked

### What if Nexus stops halfway through a build?

Nexus limits hourly and daily downloads. Wait a few hours or until the next
day, then click **Install** again. The app keeps the files you already downloaded.

### Archive extraction and 7-Zip

ZIP files work out of the box. If an installer such as `tslrcm2022.exe`
won’t unpack, install [7-Zip](https://www.7-zip.org/) and retry. The app
detects standard installations automatically.

For a portable or custom install, open **Settings > General > Archive extraction**.
Choose `7z.exe` on Windows or `7zz` or `7z` on Linux, then click **Save 7-Zip path**.
Clear that field to return to automatic detection.

### How mods are kept safe

When you disable a loose-file mod, the app moves its files into storage and
puts them back when you enable it. Mods marked **baked** use a patcher to
merge changes into shared files. The app records before and after snapshots,
but you can’t cleanly switch those changes off.

In **Conflicts**, overlapping loose files trigger a warning. Two patches
merging changes into the same file can be normal, so the app lists those for
information. Your library, disabled files, and backups live under
`~/.kotor_mod_installer/`.

### Where can I check the download or get help?

Each [release](https://github.com/ChristopherVR/kotor-mod-manager/releases/latest)
includes a `virus-scan.txt` report with ClamAV results and SHA-256 checksums
for both downloads. To [report a problem](https://github.com/ChristopherVR/kotor-mod-manager/issues/new/choose),
include your game, the build you chose, and the relevant entries from **Activity log**.

---

## For developers

Nexus Mods listing text and automated release upload setup are in
[`nexus/README.md`](nexus/README.md).

<details>
<summary>Architecture, running from source, and building the .exe</summary>

### Architecture

```
Tauri shell (Rust, single .exe)  --embeds + spawns-->  Python backend
  React + shadcn UI                    FastAPI: REST + WebSocket
       |  http/ws 127.0.0.1:8756              |
       +-------------------------------------+
                                   pipeline / scraper / detector /
                                   patcher_strategy / mod_manager
                                   (+ bundled HoloPatcher)
```

The backend exe is **embedded inside the main `.exe`** (`include_bytes!`),
extracted to a temp dir and launched on startup, then killed on exit. The whole
app ships as one self-contained file.

- `frontend/` - Tauri v2 app (React, Vite, Tailwind, shadcn/ui). `src-tauri/` is
  the Rust shell that embeds + spawns the backend and kills it on exit.
- `backend/server.py` - FastAPI wrapper exposing the pipeline + mod manager;
  streams live status/log/progress over a WebSocket.
- `installer/`, `scraper/`, `config.py` - Python backend logic. `scraper/hosts.py`
  downloads from MEGA, Google Drive, GitHub, Dropbox, NTCore and direct links; `scraper/nexus.py`
  handles Nexus and the `nxm://` handoff.
- `scripts/` - one-off dev/analysis scripts (not part of the app).

### Nexus downloads and `nxm://`

A free Nexus account cannot fetch a file from the API alone: Nexus needs a
short-lived key minted when the player presses "Mod manager download", delivered
as an `nxm://` link. The pipeline collects these ahead of the downloads: a click
queue (`_run_click_queue` in `installer/pipeline.py`) opens each Nexus mod's page
in build order as the previous click lands, and keeps the links until that mod's
download starts. A download whose link went stale asks again. Premium accounts
skip the queue. While the queue waits, the pipeline tells the UI to claim the scheme (`set_nxm_handler` in `src-tauri/src/main.rs`). The browser's
link starts a second launch of the app; `tauri-plugin-single-instance` forwards it
to the running one, which posts it to `/api/nexus/nxm`, and `NxmBroker`
(`scraper/nexus.py`) hands it to the waiting download. Links are matched on game
as well as mod and file id, and other games' links are refused.

Because `nxm://` is shared by every Nexus game and mod manager, the app holds it
only while waiting and restores the previous handler afterwards: on Linux via
`xdg-mime` (the previous handler is remembered in the temp folder), on Windows by
exporting and re-importing the `HKCU\Software\Classes\nxm` registry key with
`reg.exe`. A claim left over from a crash is undone on the next launch.

Downloads run side by side across sites with a limit per site (`_HOST_LIMITS` in
`installer/pipeline.py`); installs still run in build order.

### How a build becomes an install

Every build goes through the same steps, whether it is official, custom or an import:

1. `scraper/build_scraper.py` reads a guide into a list of mods. Ids come from the
   DeadlyStream file number or the mod's name (`installer/mod_ids.py`), never from the
   position on the page, so a new guide entry does not shift the others.
2. `installer/build_plan.py` turns a custom build's recipe (sources, added and removed
   mods, rules) into one list. It also reads and writes shared build files.
3. `installer/build_overrides.py` holds the extra install rules, keyed by build and mod
   id. The player's own rules are applied last and win.
4. `installer/pipeline.py` downloads, unpacks a few mods ahead and installs them in order.
5. `installer/mod_manager.py` records every file and what it replaced, so a mod can be
   switched off or removed and the right file comes back.

### The HoloPatcher shim ("dynamic patcher")

TSLPatcher has no command line, and there are many legacy builds. Rather than
patching each `TSLPatcher.exe`, the app uses **HoloPatcher**, a headless,
open-source reimplementation that reads the *identical* `tslpatchdata` /
`changes.ini` / `namespaces.ini` format. One HoloPatcher engine installs **any**
TSLPatcher mod with no GUI.

HoloPatcher is bundled inside the released exe automatically. The build compiles it
via `tools/setup_holopatcher.py`, from a pinned PyKotor commit, and embeds it.
Pinning keeps the shipped patcher reproducible: the script refuses to build if the
source it checks out is not the pinned commit, so bumping it is a deliberate edit
(`PYKOTOR_REF` / `PYKOTOR_COMMIT`). Building requires `git` on PATH. If you already
have a PyKotor checkout, point at it with `--source <dir>`; to use a patcher you
built elsewhere, pass the `.exe` or `.zip` as an argument. You can override the
bundled copy with the `KOTOR_HOLOPATCHER_EXE` environment variable or a
`tools/HoloPatcher/HoloPatcher.exe` next to the app.

### Run from source

Prerequisites: Python 3.12, Node 20+, Rust (stable).

```bash
# 1. Python backend
pip install -r requirements.txt
python tools/setup_holopatcher.py          # build the headless shim once
export KMI_API_TOKEN=dev                   # any value; the UI must send the same one
python -m backend.server --port 8756       # runs the API (leave running)

# 2. Frontend (in another terminal)
cd frontend
npm install
npm run tauri dev                          # spawns its own backend + opens the app
```

`npm run tauri dev` launches the Rust shell, which embeds + spawns the backend, so
for a pure dev loop you usually only need step 2. Run the backend manually (step 1)
when iterating on Python, or to use the UI in a plain browser at
`http://localhost:5173`: run `VITE_BACKEND_TOKEN=dev npm run dev`, with the same
value as `KMI_API_TOKEN`. The backend refuses requests without it. The Rust build embeds the backend exe at compile time, so
`frontend/src-tauri/binaries/kotor-backend.exe` must exist before building.

### Build the single .exe locally

```bash
# 1. Build the Python backend exe and stage it for embedding.
pip install pyinstaller
python tools/setup_holopatcher.py
pyinstaller backend.spec --noconfirm
mkdir -p frontend/src-tauri/binaries
cp dist/kotor-backend.exe frontend/src-tauri/binaries/kotor-backend.exe

# 2. Build the Tauri app - the backend is embedded into the single .exe.
cd frontend && npm install && npx tauri build
# -> frontend/src-tauri/target/release/kotor-mod-installer.exe   (one self-contained file)
```

### Build the Linux binary locally

```bash
scripts/build-linux.sh
# -> dist/KOTOR-Mod-Installer-linux-x86_64   (one self-contained file)
```

Requires Python 3.12 or older (via pyenv), Node 20, Rust, and the WebKitGTK 4.1
dev packages.

### Versioning & releases

Versioning is automatic and driven by [Conventional Commits](https://www.conventionalcommits.org):

- Every push to `main` runs `.github/workflows/release.yml`, which uses
  [git-cliff](https://git-cliff.org) (`cliff.toml`) to compute the next semver
  (`feat:` -> minor, `fix:`/other -> patch, `BREAKING CHANGE` -> major),
  regenerate `CHANGELOG.md`, bump `installer/_version.py`, tag it, and build +
  publish the GitHub Release.
- If a push contains no release-worthy commits, no version is cut.
- Pull requests and manual runs build a validation artifact via
  `.github/workflows/build.yml` (no release).
- Both paths share `.github/workflows/_build.yml`, so CI builds match released
  ones exactly. The release bump also syncs the version into `tauri.conf.json`,
  `frontend/package.json`, and `Cargo.toml`.
- Dependencies are kept current by Dependabot (`.github/dependabot.yml`), and old
  releases are pruned weekly by `.github/workflows/prune-releases.yml` (the 5 most
  recent are kept; tags are left in place).

</details>

---

## License / disclaimer

This tool automates downloading from your own authenticated DeadlyStream account
and running mod-supplied installers. It bundles no mod content. HoloPatcher and
TSLPatcher are third-party tools owned by their respective authors.
