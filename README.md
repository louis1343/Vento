# Vento

Hey! I vibecoded **Vento**, a little weather app and desktop widget for Linux. I wanted something that actually looks nice on my desktop, doesn't track me, and doesn't need any cloud account or API key to work. So I built this over a few sessions and figured I'd share it here in case anyone else likes it.

![Vento Main Dashboard](assets/screenshots/dashboard_main.jpg)

## Desktop Widget

Vento comes with a glass desktop widget that sits right on your HomeScreen / Desktop and stays out of your way:

![Vento Desktop Widget](assets/screenshots/desktop_widget.jpg)

* Drag it anywhere on your screen to move it around.
* Resize and scale it freely by dragging the bottom right corner, holding `Ctrl` and scrolling your mouse wheel, or right clicking it to pick a preset size (from `0.65×` up to `2.2×`).
* Right click the widget anytime to lock its position and scale, switch your widget city, or force a refresh.
* Click any day (`MON` to `SUN`) along the bottom strip to preview that day's forecast. It automatically jumps back to Today after 5 minutes so you don't forget it's on another day.
* Click the card body to open the full Vento app.

## Cities & Weather Data

You can explore weather data across **54 built in cities** spanning all 6 continents directly on the interactive 3D globe and corner world map, or use the search bar to look up basically any city or town in the world. Clicking a city on the map or globe also pops up a small side card with a real photo of the country, country and continent info, area, population, and coordinates.

![Vento City Side Facts and Atmospheric Backdrop](assets/screenshots/dashboard_city_facts.jpg)

![Vento Interactive 3D Globe](assets/screenshots/globe_3d.jpg)

Here is the data Vento shows you:

* **Current weather & 7 day forecast:** Temperature (`°C` or `°F`), feels like temperature, daily highs and lows, condition summaries, and a 7 day forecast curve.
* **24 hour telemetry charts:** Interactive hourly graphs you can hover or scrub through with your arrow keys:
  * Temperature, feels like temperature, and precipitation chance (%) + rainfall in `mm`
  * Wind speed and wind gusts (`km/h` or `mph`)
  * Humidity (%), UV index, and European Air Quality Index (`EAQI`) plus `PM2.5`
* **Extra stats:** Surface air pressure (`hPa`), visibility (`km`), and air quality status (`Safe` to `Dangerous`).

![Vento 24 Hour Telemetry Charts](assets/screenshots/telemetry_charts.jpg)

## The Weather API

Vento uses the public **Open Meteo** HTTPS API (`open-meteo.com`) for forecasts, air quality, and city search.

The nice part about Open Meteo is that it is completely **free and key free** for personal use, so you do **not** need to sign up anywhere or generate an API key to use Vento. It just works out of the box.

If you happen to have a paid / commercial Open Meteo plan, you can optionally add your own custom HTTPS URL and API key inside **Settings & Privacy** in the app. That key is never stored in plain text; it gets encrypted locally in your vault.

Also, if you choose to enable location detection (off by default), Vento rounds your coordinates to 2 decimal places (about a 1.1 km area) before sending them to Open Meteo, so your exact location never leaves your machine.

## Encrypting Your Data with a Password

Everything Vento saves (your saved cities, recent history, settings, cached weather, and any optional API key) is already stored locally in `~/.local/share/vento/` using authenticated `ChaCha20 Poly1305` encryption, with zero cloud sync and no plain text database files on disk.

By default it unlocks automatically through your Linux system keyring, **or you can lock it with your own master password**:

1. Open Vento and click the **Settings** gear icon in the left rail (or top right).
2. Scroll to the **Local Security & Encrypted Vault** card.
3. Type a **New Master Passphrase** (at least 8 characters).
4. Click **Enable / Rotate Passphrase**.

From then on, Vento derives your encryption key from your passphrase using `scrypt`, and whenever the vault is locked (or when you click **Lock Vault Now**), the app asks for your password before showing your saved data, and the desktop widget cleanly switches to `"Vento · Locked"` until you unlock it. You can change your password or click **Revert to Keyring** anytime from the same card.

## Download & Installation

### 1. Download the repo

```bash
git clone https://github.com/louis1343/Vento.git vento
cd vento
```

### 2. Install system packages (if not already installed)

Vento runs on Python 3.10+ using only the standard library for the backend, plus GTK / WebKitGTK for the UI.

**Fedora:**
```bash
sudo dnf install python3-gobject gtk3 webkit2gtk4.1 python3-cairo python3-pillow libsecret
```

**Ubuntu / Debian:**
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-secret-1 python3-pil libsecret-tools
```

**Arch Linux:**
```bash
sudo pacman -S python-gobject python-cairo python-pillow gtk3 webkit2gtk-4.1 libsecret
```

### 3. Run the installer (no root needed)

```bash
./install.sh
```

This installs everything cleanly inside your home folder (`~/.local/lib/vento`, `~/.local/bin/vento`, `~/.local/bin/vento-widget`), adds a launcher to your app menu, and sets up autostart for the desktop widget.

If you just want to try it without installing:

```bash
PYTHONPATH=src python3 -m vento.app
PYTHONPATH=src python3 -m vento.desktop_widget
```

To remove everything cleanly later:

```bash
./uninstall.sh
```

## Daily Usage

* Launch the app from your app menu or run `vento` in a terminal.
* Launch or restart the desktop widget with `vento-widget &` (or `systemctl --user restart vento-widget.service`).
* Click the refresh icon in the left rail whenever you want fresh live data.

## Troubleshooting

* **Widget doesn't show up on Wayland:** The widget automatically runs via XWayland (`GDK_BACKEND=x11`) so it can sit freely anywhere on your desktop. Make sure XWayland is available on your session.
* **`vento` command not found:** Make sure `~/.local/bin` is in your `PATH`.
* **Forgot master passphrase:** Since everything is encrypted locally and there is no cloud recovery, you can reset the local vault by deleting `~/.local/share/vento/` and restarting the app.

## Bugs, Ideas & Contact

This is a personal vibecoded project, so there might still be a few quirks here and there! If you run into a bug, have a tip, or want to suggest a feature:

* Open an Issue or Pull Request right here on GitHub.
* Or reach out to me via my Reddit Post: [@Ambitious_Risk_217](https://www.reddit.com/r/linuxapps/comments/1ymjh1f/i_vibecoded_a_glass_weather_app_and_desktop/).
