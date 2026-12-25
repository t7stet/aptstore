# APT Store
 
[![Русский](https://img.shields.io/badge/README-%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-blue)](README-ru.md) [![License: WTFPL](https://img.shields.io/badge/License-WTFPL-brightgreen)](LICENSE)
 
**An app store that doesn't stay silent.**
 
APT Store is a GTK 4 / libadwaita app store for APT, Flatpak and Snap. Many graphical stores show a spinner and leave you guessing. APT Store shows you what it is doing: the command it runs, the live output, the progress and the error, if there is one.
 
![Store](screenshots/store.png)
 
## Features
 
### Logs first
- A separate log tab for every operation.
- A readable view with highlighted errors and warnings, or the raw output as is.
- Progress bar with download size and speed for APT, and step-by-step progress for Flatpak.
- Copy any log with one click.
- Optional interactive input, to answer questions from the package manager.
- Cancel a running operation, with SIGINT, SIGTERM or SIGKILL (snap changes are aborted through snapd).
 
![Logs](screenshots/logs.png)
 
### Three sources in one window
- APT, Flatpak and Snap, each of which can be turned off.
- Search, APT categories and an "Updates only" filter.
- Favorites: star any package to keep it at hand.
- Pagination with an adjustable page size (25–500).
- "Update all" for everything at once.
 
### Cart
- Collect packages, choose Install, Update or Remove for each, and apply them together.
- Drag and drop between sections.
- "Select all" and "Deselect all", with a warning for large selections.
- Size of each package, its dependencies and the total.
- Configurable opening and closing behavior.
 
![Cart](screenshots/cart.png)
 
### Safety
- Shows what will be installed and removed by APT before you confirm.
- Refuses to remove essential and required system packages.
- Warns when disk space is getting low and refuses when there is not enough.
- Opens local `.deb` files, with install, reinstall, update and downgrade, and checks that the file did not change before installing it.
- Root actions go through `pkexec`.
 
### Also
- English and Russian interface.
- System sounds and animations, both optional.
- Disk usage overview.
- One-click "Repair dpkg" and "Add Flathub".
 
![Settings](screenshots/settings.png)
 
## Requirements
 
- Python 3.11+
- GTK 4.10+ and libadwaita 1.4+
- `python-apt` and `pkexec`
- Optional: `flatpak`, `snapd`, `gnome-session-canberra` (sounds)
 
## Run
 
### Install the .deb package (recommended)
 
Download `aptstore.deb` from the [releases page](https://github.com/t7stet/aptstore/releases), then run this in the folder with the file:
 
```bash
sudo apt install ./aptstore.deb
```
 
APT installs the dependencies for you. After that, open **APT Store** from the app menu or run:
 
```bash
aptstore
```
 
The package adds a launcher with an icon and lets you open `.deb` files with APT Store.
 
To uninstall:
 
```bash
sudo apt remove aptstore
```
 
### Run from source
 
No installation needed. On Ubuntu 24.04 or newer:
 
```bash
sudo apt install git python3-gi python3-apt gir1.2-gtk-4.0 gir1.2-adw-1 pkexec procps adwaita-icon-theme
git clone https://github.com/t7stet/aptstore
cd aptstore/aptstore/usr/lib/aptstore/
python3 main.py
```
 
To open a local package:
 
```bash
python3 main.py path/to/package.deb
```
 
## Files
 
| Path | Purpose |
| --- | --- |
| `~/.config/aptstore.json` | Settings |
| `~/.config/aptstore-favorites.json` | Your favorites |
| `favorites.json` | Default favorites shipped with the app |
 
## Limitations
 
- Snap has no full catalog here: without a search, only installed snaps are listed.
- Flatpak and Snap sizes are estimates.
- With more than 300 packages in the cart, the total size is calculated only after you press Apply.
 
## A word of caution
 
This app installs and removes system packages. Read the confirmation dialogs, especially the list of packages to be removed.
 
## License
 
[WTFPL](LICENSE)
 
