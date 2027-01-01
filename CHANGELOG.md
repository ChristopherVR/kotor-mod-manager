# Changelog

## [0.33.0] - 2027-01-01

### Features

- Install the KOTOR 1 and KOTOR 2 builds for phones and tablets

### Bug Fixes

- Give the Yavin station hangar the right sky and door
- Keep the effects, outfits and Twi'lek necks you prefer
## [0.32.6] - 2026-12-31

### Bug Fixes

- Choose red or blue eyes for Darth Malak
## [0.32.5] - 2026-12-31

### Bug Fixes

- Choose Ajunta Pall's skin and whether he gets Sith eyes, instead of installing everything
## [0.32.4] - 2026-12-31

### Bug Fixes

- "New build" always starts with the build you are looking at ticked
## [0.32.3] - 2026-12-30

### Bug Fixes

- Ask which version you want whenever the build guide offers one, like Senni Vek's Ambush or Restoration (#165)
## [0.32.2] - 2026-12-29

### Bug Fixes

- Keep the right outfits and portraits for Jolee and other KOTOR 1 companions (#163)
## [0.32.1] - 2026-12-28

### Miscellaneous

- Bump the pip-minor-and-patch group with 4 updates (#160)
- Bump taiki-e/install-action from 2.91.3 to 2.91.8 (#159)
## [0.32.0] - 2026-12-28

### Features

- Choose whether the app asks before adding a mod twice

### Bug Fixes

- No more false alarms about mods you already have, and a damaged game file no longer freezes the install
## [0.31.0] - 2026-12-28

### Features

- Spot mods you already installed yourself, so they are not added twice

### Bug Fixes

- A mod no longer fails at random when the app starts for the first time
## [0.30.1] - 2026-12-28

### Bug Fixes

- Ask which version of a mod you want, and never install the same mod changes twice
## [0.30.0] - 2026-12-25

### Features

- Make your own build by combining the official ones and adding or removing mods

### Bug Fixes

- Removing or switching off a mod brings back the file it replaced, and builds install faster
## [0.29.2] - 2026-12-25

### Bug Fixes

- Remember the screen size you set for widescreen mods
- Install the right Republic soldier outfits and armor shine
## [0.29.1] - 2026-12-25

### Build & CI

- Remove malware lures from issue comments automatically
## [0.29.0] - 2026-12-24

### Features

- Keep your Nexus key and accounts private to this app
- Settings opens your Nexus account details instantly

### Bug Fixes

- Only ever send your Nexus key to Nexus Mods itself
- Stop reading Nexus Mods web pages to find a mod
- A busy Nexus no longer makes your saved key look wrong during setup
## [0.28.0] - 2026-12-24

### Features

- Choose which version of a mod to install, and fix black clothing, bump map errors and broken Twi'lek heads

### Build & CI

- Stop uploading new releases to Nexus Mods
## [0.27.4] - 2026-12-21

### Bug Fixes

- Keep your Nexus key and folder edits when settings load late (#146)
## [0.27.3] - 2026-12-21

### Bug Fixes

- Keep Windows and Linux downloads up to date on Nexus Mods (#141)
- Keep DeadlyStream downloads spaced out on busy PCs (#144)
- Catch Windows compatibility problems in GameFront download checks (#143)

### Miscellaneous

- Update the tools that run the desktop app (#142)
- Update the tools that draw icons and test the app (#145)
## [0.27.2] - 2026-12-18

### Bug Fixes

- Explain why a Nexus key was not accepted, and stop good keys failing on some PCs
## [0.27.1] - 2026-12-14

### Bug Fixes

- Keep GameFront download checks working on Windows (#137)

### Documentation

- See the refreshed mod manager in the app tour

### Miscellaneous

- Prevent missing tools from blocking release notes (#135)
- Update the tools that read and save app data (#136)
- Update the tools that display and test the app’s interface (#138)
- Update the tools that handle mod downloads and archives (#139)
## [0.27.0] - 2026-12-12

### Features

- Bring the Old Republic look to the app with clearer navigation and matching light and dark themes
## [0.26.12] - 2026-12-12

### Documentation

- Find downloads and explore the new KOTOR Mod Manager site
## [0.26.11] - 2026-12-08

### Documentation

- Remove obsolete install recommendation
## [0.26.10] - 2026-12-08

### Build & CI

- Fit Nexus release descriptions within the API limit
## [0.26.9] - 2026-12-08

### Bug Fixes

- **tauri:** Match the Windows bindings used by WebView2 (#131)
## [0.26.8] - 2026-12-08

### Bug Fixes

- Use Rust 1.94 for Tauri packaging
## [0.26.7] - 2026-12-07

### Miscellaneous

- Bump the cargo-minor-and-patch group
- Bump the npm-minor-and-patch group in /frontend with 9 updates
- Bump cryptography from 50.0.2 to 51.0.1
## [0.26.6] - 2026-12-07

### Documentation

- Update installation guidance

### Miscellaneous

- Bump taiki-e/install-action from 2.90.11 to 2.90.13 (#129)
- Bump the pip-minor-and-patch group with 7 updates (#132)
## [0.26.5] - 2026-12-01

### Miscellaneous

- Bump the npm-minor-and-patch group in /frontend with 6 updates (#123)
- Bump taiki-e/install-action from 2.90.3 to 2.90.6 (#124)
- Bump the pip-minor-and-patch group with 5 updates (#125)
- Bump the npm-minor-and-patch group in /frontend with 3 updates (#126)
- Bump taiki-e/install-action from 2.90.6 to 2.90.11 (#127)
- Bump the pip-minor-and-patch group with 4 updates (#128)
## [0.26.4] - 2026-11-16

### Miscellaneous

- Bump the npm-minor-and-patch group in /frontend with 5 updates (#120)
- Bump taiki-e/install-action from 2.90.2 to 2.90.3 (#121)
- Bump the pip-minor-and-patch group with 6 updates (#122)
## [0.26.3] - 2026-11-15

### Features

- Guide you through mods that need a manual install
- Check your KOTOR folder before installing anything
- Pause a download and pick up right where it left off
- Open account settings by clicking your profile
- Make the menu click sound closer to KOTOR's
- Delete a mod from your library in one click
- Show why a mod failed to install
- Add your own mod builds, not just the built-in ones
- Configure the mod build source site in Account settings
- Show which mods are already installed when you load a mod list
- Download up to 3 mods at the same time to save waiting
- Fix download restarts, show manual install readme, and overhaul the conflicts page
- Automatically handle most mods that previously needed manual install
- Read more install details from the build guide automatically
- Auto-apply compat patches and multi-run patcher options during install
- Automate all known mods so none require manual installation steps
- Automatically handle mod conflicts, ordering rules, and pre-install cleanup
- Follow the mod build guide's fine print automatically
- Download Nexus mods without leaving the app
- Clear conflicts and remove mods in bulk, and show what actually clashes
- Reset your game back to clean, and stop offering removals that cannot work
- Manage your downloaded mods, see where each comes from, and quieten the conflicts list
- Open your downloads folder from Settings
- Remember mod lists between visits, and flag mods you must fetch yourself
- Work out where each mod is downloaded from
- Add Linux build; automatically download mods from MEGA, Google Drive and GitHub; if an API key is configured, Nexus mods are downloaded automatically for Premium users, or semi-automatically for free users (requires a click for each mod)
- Add resumable downloads for most mod sources
- Auto-merge duplicate mod entries
- Flag mods that share a name (but differ in content) for user review
- Automatic widescreen patching, including DRM-free executable downloading
- Auto-remove duplicate textures after every install
- Cleaner, simpler look for the sidebar, settings and mod lists
- Ask which resolution before downloading all
- Warn before big Nexus installs and pause Nexus when its download limit is hit
- Warn before installing Nexus mods when no Nexus key is set up
- Add a light mode
- Guide new players through a quick first-time setup
- Support linked downloads and cutscene installation choices
- Retain GameFront browser sessions for mod downloads
- Offer Windows and Linux downloads on Nexus Mods
- The Nexus Mods download no longer updates itself, it points you to the new version instead
- Simple Sign in and Sign out buttons for GameFront

### Bug Fixes

- Stop installs failing when antivirus briefly locks a file
- Keep the conflicts list from vanishing after you resolve one
- Make "Open download folder" actually open a folder
- Keep the conflicts badge in sync and make conflicts easier to understand
- App build error after adding library change detection
- Build error caused by TypeScript narrowing in library event handler
- Show friendly install method names in the mod library
- Remove encoding error in mod manager that blocked app startup
- Stop conflicts count from growing and remove duplicate mod names
- Add disable buttons to file-conflict cards in the Conflicts tab
- Stop the installer showing Finished with 0 mods done when something went wrong mid-run
- Stop the installer crashing when a mod includes a loose texture file
- Prevent path traversal in build-guide file deletion
- Stream HoloPatcher logs live and stop it immediately when you cancel
- Extract archives with very long paths and fix the pywinauto fallback crash
- Hide no-action conflicts, skip installed mods on Select All, and cache mod details to disk
- Mod download and compatibility issues
- Stop double installs, wrong-language patches, and reinstall crashes
- UI automation issues
- Install mods buried inside long or nested folders
- Clear duplicate textures that can crash the game
- Stop a mod's patch installing before the mod itself
- Stop the conflicts list crying wolf, and let you clear it in bulk
- Stop flagging a mod's own add-on as incompatible with it
- Show what each mod changes instead of an unexplained conflict warning
- Make bulk uninstall actually run, and show it working
- Show every mod in a build, not just the ones from DeadlyStream
- Stop a damaged settings file from breaking the app for good
- Keep a settings reset from picking up leftovers
- Build the mod patcher from source so releases stop failing
- Get pull request build checks actually running
- Repair mod downloads and make the app easier to navigate
- Use the app's own confirmation windows and plain-language messages when removing mods
- Stop texture packs installing their reference files, which caused repeated 'Invalid Bumpmap' pop-ups
- Show the right release notes and Linux downloads, and scan app releases
- Keep Linux builds working with updated app components
- Stop DeadlyStream sign-in saying it failed when it actually worked
- Make updates always launch the new version instead of the old one
- Stop the mod list jumping around while mods download
- Make the selected sidebar item fill its whole row
- Keep saved settings from clearing a newly entered Nexus key
- Find 7-Zip automatically and let players choose its location
- Keep download folder edits while settings finish loading
- Keep Nexus download names short enough to publish
- Stop the GameFront window freezing on a blank white screen
- Identify the app to Nexus Mods as its rules require
- Let Trask Without Tutorials install instead of failing every time
- Install only the Taris Reskin textures the guide asks for, in both KOTOR 1 builds

### Documentation

- Explain that the mod patcher is now built, not downloaded
- Keep assistant session links out of commit messages
- Keep assistant session links out of commit messages
- A cleaner, calmer website with smooth animations
- Update installation guidance

### Build & CI

- Run the full offline test suite on every build

### Testing

- Add coverage for download filtering and folder exclusion parsing
- Add a test that installs every mod in a build guide
- Fix the long path check failing on machines that allow long paths

### Miscellaneous

- Update the app's libraries and tools to their latest versions
- Merge dependency updates (23 Dependabot PRs)
- Update fastapi requirement from >=0.138.0 to >=0.138.1
- Update requests requirement from >=2.31.0 to >=2.34.2
- Bump actions/setup-python from 5 to 6
- Bump actions/upload-artifact from 4 to 7
- Bump softprops/action-gh-release from 2 to 3
- Bump the npm-minor-and-patch group across 1 directory with 7 updates
- Build guide accuracy, conflict clarity, and mod management
- Bump actions/setup-node from 6 to 7
- Bump actions/setup-python from 6 to 7
- Bump taiki-e/install-action from 2 to 2.85.5
- Bump the cargo-minor-and-patch group across 1 directory with 4 updates
- Bump the npm-minor-and-patch group across 1 directory with 11 updates
- Update pillow requirement from >=12.2.0 to >=12.3.0
- Update fastapi requirement from >=0.138.1 to >=0.141.1
- Update uvicorn requirement from >=0.49.0 to >=0.52.1
- Update cryptography requirement from >=49.0.0 to >=50.0.0
- Update rarfile requirement from >=4.2 to >=4.5
- Clear a security warning and a build warning after the dependency updates
- Bump the npm-minor-and-patch group in /frontend with 3 updates
- Update uvicorn requirement from >=0.52.1 to >=0.52.3
- Bump taiki-e/install-action from 2.85.5 to 2.85.13
- Fix pull request build checks failing to start
- Bump taiki-e/install-action from 2.85.13 to 2.86.5 (#61)
- Update lxml requirement from >=6.1.1 to >=6.1.2 (#62)
- Update uvicorn requirement from >=0.52.3 to >=0.52.4 (#60)
- Bump the npm-minor-and-patch group in /frontend with 3 updates (#63)
- Bump typescript from 6.0.3 to 7.0.2 in /frontend (#57)
- Bump taiki-e/install-action from 2.86.5 to 2.87.0 (#64)
- Bump the npm-minor-and-patch group in /frontend with 3 updates (#65)
- Update cryptography requirement from >=50.0.0 to >=50.0.1 (#66)
- Bump taiki-e/install-action from 2.87.0 to 2.87.5 (#70)
- Bump tauri-plugin-dialog (#67)
- Update lxml requirement from >=6.1.2 to >=6.1.3 (#68)
- Bump the npm-minor-and-patch group in /frontend with 5 updates (#69)
- Bump taiki-e/install-action from 2.87.5 to 2.87.11 (#71)
- Bump the npm-minor-and-patch group in /frontend with 6 updates (#72)
- Update uvicorn requirement from >=0.52.4 to >=0.53.0
- Bump taiki-e/install-action from 2.87.11 to 2.87.15
- Bump the npm-minor-and-patch group in /frontend with 2 updates
- Add GPL-3.0 license
- Bump the npm-minor-and-patch group in /frontend with 3 updates
- Bump taiki-e/install-action from 2.87.15 to 2.87.20
- Bump tauri
- Bump taiki-e/install-action from 2.87.20 to 2.87.22
- Update cryptography requirement from >=50.0.1 to >=50.0.2
- Update fastapi requirement from >=0.141.1 to >=0.142.2
- Update uvicorn requirement from >=0.53.0 to >=0.54.0
- Bump the cargo-minor-and-patch group
- Bump the npm-minor-and-patch group across 1 directory with 6 updates
- Update the Tauri app framework packages together so builds stop breaking
- Bump the pip-minor-and-patch group with 9 updates
- Bump taiki-e/install-action from 2.87.22 to 2.87.27
- Bump the cargo-minor-and-patch group
- Bump the npm-minor-and-patch group in /frontend with 7 updates
- Keep release downloads building with updated tools
- Keep mod downloads and installation tools up to date
- Keep the app interface components up to date
- Keep mod page reading tools up to date
- Let a test copy of the app run next to the installed one
- Keep mod downloads and installation up to date
- Keep installer updates building reliably
- Keep installer image tools up to date
- Keep the installer interface up to date
- Keep Linux support up to date and compatible
- Bump the pip-minor-and-patch group with 6 updates (#111)
- Bump the cargo-minor-and-patch group (#110)
- Bump taiki-e/install-action from 2.87.31 to 2.88.1 (#108)
- Bump the npm-minor-and-patch group in /frontend with 4 updates (#109)
- Added AGENTS.md and cargo.lock sync
- Remove stray build cache files
- Bump taiki-e/install-action from 2.88.1 to 2.90.2 (#115)
- Bump the npm-minor-and-patch group in /frontend with 6 updates (#116)
- Bump the pip-minor-and-patch group with 6 updates (#117)
- Bump soupsieve from 3.0.4 to 4.0.1 (#118)
- Add easy forms for reporting problems and suggesting mods
## [0.8.0] - 2026-06-22

### Features

- Install each mod the way the build guide actually says
- Show each mod's install steps and what the app handles for you

### Testing

- Cover build-guide instruction parsing and selective install

### Miscellaneous

- Add build-guide audit and live-verification tooling
## [0.7.2] - 2026-06-21

### Documentation

- Show the app in action with fresh screenshots and demo clips

### Build & CI

- Keep the app's dependencies up to date automatically
- Tidy the Releases page each week, keeping the 5 newest downloads
## [0.7.1] - 2026-06-21

### Features

- **ui:** Library filters/thumbnails/context menus, log export, surface patcher errors

### Bug Fixes

- **security:** Avoid building a command string from a path in reveal_path
## [0.7.0] - 2026-06-21

### Features

- Simpler install screen and a peek button for your Nexus key
- Optional KOTOR menu click sound (off by default)
## [0.6.1] - 2026-06-21

### Build & CI

- Run the offline test suite before building

### Testing

- E2e download/install suite + fixes it surfaced
## [0.6.0] - 2026-06-21

### Features

- Nexus Mods API integration for accurate mod links
## [0.5.0] - 2026-06-21

### Features

- Cleaner screenshots, real Nexus links, folder import, mod selection
- **ui:** Conflict resolution actions, folder drag-drop, mod toggles

### Bug Fixes

- **scraper:** Keep only the real screenshot gallery
## [0.4.0] - 2026-06-21

### Features

- What's New panel and localization (en/es/de)

### Bug Fixes

- Image proxy, reliable external links, custom patcher, scraper names
- **ui:** Clickable build mods, screenshot lightbox, links, patcher, sidebar
- **ui:** Render inline bold in What's New; refresh screenshots
## [0.3.0] - 2026-06-21

### Features

- One-click self-update (download + swap + relaunch)
## [0.2.0] - 2026-06-21

### Features

- Game profiles, mod details, and explained conflicts
- **ui:** Sectioned settings, profile switcher, and mod detail panel

### Bug Fixes

- **changelog:** Render one bullet per line in cliff.toml template
## [0.1.1] - 2026-06-21

### Bug Fixes

- **ci:** Harden release version handling against shell injection
## [0.1.0] - 2026-06-21

### Features

- Auto-bundle HoloPatcher and add versioned release pipeline
- Replace Tkinter UI with Tauri + React + shadcn over a Python backend
- **library:** Mod manager with enable/disable, conflicts, and import
- **ui:** Claude-desktop-style shell with mod-manager views
- **backend:** Add /api/logout and document the mod manager
- Single self-contained exe, GitHub update check, declared conflicts
- **ui:** Deep-link views via URL hash

### Bug Fixes

- **scraper:** Thread slug through DeadlyStream download URLs
- **ci:** Always cut the first release on a tagless repo
- **ci:** Use git-cliff --tag instead of --bump for the changelog

### Refactor

- Move dev scripts to scripts/ and remove the legacy Tkinter UI

### Documentation

- Add GitHub Pages usage site with screenshots

### Miscellaneous

- Update Cargo.lock after dropping tauri-plugin-shell

