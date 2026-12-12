# Vento

**Atmospheric Liquid Glass Desktop Weather App, Interactive 3D Globe & Freely Adjustable HomeScreen Widget for Linux** — built for fast, private daily use on Fedora Workstation (GNOME Wayland/X11, KDE, XFCE) with **authenticated encrypted local storage**, **zero telemetry**, **zero cloud accounts**, and **key-free Open-Meteo weather data**.

---

## 1. Overview

- **Standalone Native Liquid Glass Desktop App (`vento`)**
  - Runs as a native Linux desktop window (`GTK4 + WebKitGTK 6.0` or `GTK3 + WebKit2GTK`) with dynamic full-bleed sky photography (`Clear Day`, `Clear Night`, `Rain`, `Snow`, `Storm`), a slim frosted-glass navigation rail, and strict `Content-Security-Policy: default-src 'none'`.
- **Refractive Liquid Glass HomeScreen Widget (`vento-widget`)**
  - `450 × 200 px` base card (`2.25:1` aspect ratio) rendered with dual-stage Gaussian frosted live wallpaper refraction, Snell's-law bevel magnification, and Fresnel specular rims via Cairo + Pango.
  - Displays the **active city name** directly inside the card header, lets you drag anywhere to move, drag the bottom-right corner (or `Ctrl + Scroll Wheel`) to scale uniformly from `0.65×` to `2.2×`, and click `MON–SUN` to preview forecast days — **automatically resetting back to Today after 5 minutes**.
- **Native GNOME Shell Extension (`vento-widget@vento.app`)**
  - Renders the same active-city card and `MON–SUN` strip natively inside GNOME Shell (`45–50`), reading decrypted widget payloads strictly in memory via `vento --widget-payload` with persistent 5-minute day-reset state.
- **Corner World Map, Interactive 3D Globe & City Side-Facts**
  - Both the Dashboard **Corner World Map** and the full **Interactive 3D Globe** view render bundled local coastlines and international borders (`world_geo.js`) with smooth cursor-anchored wheel zoom, drag inertia, double-click zoom (`1.0×`–`4.5×`), and progressive city pin reveal across **54+ global cities** (Tier 1 `>= 1.0×`, Tier 2 `>= 1.55×`, Tier 3 `>= 2.3×`).
  - Clicking any city pin switches the active forecast location and opens the **City Side-Facts** panel showing a bundled CC0 landmark illustration, its source attribution directly beneath the picture, city name, country & continent, and area/population.
- **Streamlined Toolbar & Clickable Search**
  - Minimalist header bar with a live city search input and clickable search icon (submits active query or opens quick Tier-1 city suggestions when empty), `°C / °F` switcher, and Settings shortcut.
- **Redesigned Liquid Glass Settings & Direct API Verification**
  - Dedicated 4-card Settings view (**Units & Display**, **Weather Data & Live API**, **Local Security & Encrypted Vault**, **Widget & Behavior**) with direct clickable verification links to [Open-Meteo](https://open-meteo.com/) and the live Forecast & Air Quality API endpoints.
- **Live 24h Telemetry Charts**
  - Dedicated **Charts & 24h Telemetry** view renders three live SVG charts from hourly Open-Meteo data:
    1. Temperature, Feels-Like & Precipitation Probability
    2. 24h Wind Speed & Gusts (`km/h` or `mph`)
    3. 24h Humidity, UV Index & European Air Quality (`EAQI` / `PM2.5`)
  - Supports both mouse hover and keyboard (`ArrowLeft` / `ArrowRight`) hour scrubbing.
- **Simplified Saved & Last Viewed Locations**
  - Clean separation between **Saved Cities** (with `Pin to Widget` and `Remove` actions) and **Last Viewed Cities** (with one-click `Save` promotion and `Clear History`).
- **Encrypted Local Storage & Zero Plaintext on Disk**
  - All local settings, saved cities, recently viewed history, cached forecasts, widget state, and optional API keys are persisted inside `~/.local/share/vento/` (`0700` directory, `0600` files, symlink-refused atomic writes) using **RFC 8439 ChaCha20-Poly1305 AEAD** (`vento.store.enc`, `widget-state.enc`, `credentials.enc`) — **zero plaintext SQLite `.db` or `.json` user data files on disk**.
  - **2-Decimal Geolocation Privacy**: Optional `GeoClue2` / IP geolocation is disabled until explicit opt-in and always rounds coordinates to `2` decimal places (`~1.1 km` grid) before any API request.

---

## 2. Download & Prerequisites

### Clone or Download

```bash
git clone <your-vento-repo-url> vento
cd vento
```

### Runtime Requirements

- **Python `3.10+`**: Core backend, cryptography (`ChaCha20-Poly1305` + `scrypt`), unit/integration tests, pentest harness, and privacy audit run using the **Python 3.10+ standard library only** (`dependencies = []`).
- **Optional Python Acceleration**: `python3-cryptography` (or `pip install cryptography`) enables optional `AES-256-GCM` support alongside the portable `ChaCha20-Poly1305` default.

### Fedora Workstation Dependencies (Most Pre-Installed)

```bash
sudo dnf install python3-gobject gtk3 webkit2gtk4.1 python3-cairo python3-pillow libsecret
```

*(For GTK4 / WebKitGTK 6.0 on newer Fedora releases, `gtk4` and `webkitgtk6.0` are supported automatically when present.)*

### Ubuntu / Debian / Arch Equivalents

- **Ubuntu / Debian**:
  ```bash
  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 gir1.2-secret-1 python3-pil libsecret-tools
  ```
- **Arch Linux**:
  ```bash
  sudo pacman -S python-gobject python-cairo python-pillow gtk3 webkit2gtk-4.1 libsecret
  ```

---

## 3. Installation

### Option A: 1-Command User-Space Installer (No Root Required)

```bash
./install.sh
# or: make install
```

This installs cleanly in your user home directory:
- Python package → `~/.local/lib/vento/`
- CLI executables → `~/.local/bin/vento` and `~/.local/bin/vento-widget`
- Desktop entry & icon → `~/.local/share/applications/io.vento.App.desktop` (plus `~/Desktop` shortcut if present)
- Autostart & systemd user units → `~/.config/autostart/vento-widget.desktop`, `~/.config/systemd/user/vento-widget.service`, and 20-minute `vento-refresh.timer`
- GNOME Shell extension → `~/.local/share/gnome-shell/extensions/vento-widget@vento.app/` (with compiled GSettings schema)

Make sure `~/.local/bin` is on your `PATH` (standard on Fedora Workstation).

### Option B: Run Directly from the Repository (Zero Install)

```bash
# Run the standalone Liquid Glass desktop app
PYTHONPATH=src python3 -m vento.app

# Run the HomeScreen desktop widget
PYTHONPATH=src python3 -m vento.desktop_widget
```

### Uninstall Cleanly

```bash
./uninstall.sh
# or: make uninstall
```

---

## 4. Daily Usage

### Launching & CLI Modes

```bash
# Open or focus the standalone Vento desktop app
vento
vento --focus

# Launch the Liquid Glass HomeScreen widget in the background
vento-widget &

# Refresh forecast cache & widget snapshot headlessly (used by systemd timer)
vento --refresh-widget

# Print current decrypted state JSON (or {"locked": true} when passphrase-locked)
vento --status-json

# Print decrypted widget snapshot to stdout without writing plaintext to disk
vento --widget-payload

# Unlock a passphrase-protected vault from a file descriptor (never pass secrets via argv)
vento --passphrase-fd 3 --status-json 3<<<"your-passphrase"

# Check version
vento --version
```

### Widget & GNOME Extension Controls

- **Move Widget**: Left-drag anywhere on the HomeScreen widget.
- **Scale Uniformly (`0.65×` – `2.2×`)**: Drag the bottom-right handle, hold `Ctrl + Scroll Wheel`, or right-click → *Resize Preset*.
- **Preview Forecast Days**: Click any `MON–SUN` pill to preview that day; Vento automatically resets back to **Today** after **5 minutes** (`300 s`).
- **Open Full App**: Click the main card body on the widget or extension.
- **Enable GNOME Shell Extension** (optional alternative or companion to `vento-widget`):
  ```bash
  gnome-extensions enable vento-widget@vento.app
  ```

### Keyboard & Accessibility Navigation

- **Navigation Rail**: `Tab` / `Shift+Tab` and `Enter`/`Space` switch cleanly across **Dashboard**, **24h Charts**, **3D Globe**, **Saved Locations**, and **Settings**.
- **24h Telemetry Chart Scrubbing**: Focus any chart in **24h Charts** and press `ArrowLeft` / `ArrowRight` to step hour-by-hour through live temperature, wind/gusts, humidity, UV, and EAQI telemetry.
- **High-Contrast Controls**: All interactive elements include ARIA labels, visible focus rings, and zero inline scripts/styles under strict CSP.

### Vault Unlock Modes (`OS Keyring` vs `Passphrase Lock`)

Configure in **Settings → Encrypted Local Storage & Vault Lock**:

1. **Auto-Unlock via OS Keyring (`keyring`, default)**:
   - Stores the 32-byte Master Data Encryption Key (DEK) in GNOME Keyring / `libsecret` (`io.vento.Credentials`), while `vault_meta.json` holds only non-sensitive lock metadata.
   - Best for seamless daily use: desktop login autostart, instant widget rendering, and the 20-minute `vento-refresh.timer` work with zero prompt friction.
2. **Master Passphrase Lock (`passphrase`)**:
   - Derives a wrapping key with `scrypt(N=16384, r=8, p=1)` and wraps the DEK inside `vault_meta.json`, **deleting the DEK from OS Keyring**.
   - Locks `vento.store.enc`, `widget-state.enc`, and `credentials.enc` uniformly at rest.
   - On startup, Vento presents the **Unlock Vento Vault** Liquid Glass gate before loading weather or settings; background refresh exits cleanly (`0`) without overwriting encrypted data.
   - **Fail-Closed Guarantee**: If an encrypted store exists and decryption fails (locked keyring, wrong passphrase, or tampered metadata), Vento refuses to overwrite your data.

### Weather API & Direct Verification Link

- **Default (Key-Free)**: Uses public [Open-Meteo](https://open-meteo.com/) HTTPS APIs (`api.open-meteo.com`, `air-quality-api.open-meteo.com`, `geocoding-api.open-meteo.com`) with zero API keys required.
- **Optional Custom Endpoint / Commercial API Key**: In **Settings → Weather API & Live Data Verification**, you may configure a custom HTTPS Open-Meteo endpoint and an optional API key (stored exclusively inside DEK-encrypted `credentials.enc` and redacted from all error messages and logs).
- **Direct API Verification Link**: **Settings** displays the live HTTPS Open-Meteo forecast URL for your active city (`2`-decimal coordinates, without embedding secret keys) so you can inspect raw weather data in your browser anytime.

---

## 5. Verification & Security Checks

Run the full test, offensive pentest, and privacy audit suite locally (requires Python `3.10+` stdlib only):

```bash
# Unit & integration tests
make test
# Equivalent:
# PYTHONPATH=src python3 -m unittest discover -s tests/unit -v
# PYTHONPATH=src python3 -m unittest discover -s tests/integration -v

# 6-stage offensive penetration test suite (PT-01 .. PT-06)
make pentest
# Equivalent:
# PYTHONPATH=src python3 scripts/run_pentest.py --report SECURITY_PENTEST_REPORT.md

# Repository privacy, secret leak, artifact & branding hygiene audit
make privacy-audit
# Equivalent:
# python3 scripts/audit_repo_privacy.py

# Run everything
make all-checks
```

See [SECURITY.md](SECURITY.md) for the full threat model and security controls.

---

## 6. Common Troubleshooting

### 1. Wayland vs X11 HomeScreen Widget Positioning
- **Symptom**: On GNOME Wayland, native Wayland windows cannot arbitrarily move or query global desktop coordinates or sample live wallpaper pixels underneath.
- **Why & Fix**: `vento-widget` explicitly launches with `GDK_BACKEND=x11` (via XWayland on Fedora Wayland) so you can drag, resize, and sample live background refraction anywhere on screen.
- If you run a pure Wayland session without XWayland (or prefer native Wayland shell integration), use the **GNOME Shell Extension** instead:
  ```bash
  gnome-extensions enable vento-widget@vento.app
  ```

### 2. OS Keyring (`libsecret`) Locked or Forgotten Vault Passphrase
- **Keyring locked at login**: Ensure your login keyring (`gnome-keyring-daemon`) unlocks automatically on login, or check whether the entry exists:
  ```bash
  secret-tool lookup service vento key master_dek
  ```
  *(Should print a base64 string when using `keyring` mode; returns nothing when `passphrase` mode is active.)*
- **Vault appears locked / refuses to overwrite**: Vento intentionally **fails closed** so corrupted metadata or a locked keyring never destroys `vento.store.enc`.
- **Forgotten master passphrase**: Because passphrase mode removes the DEK from the keyring and encrypts all stores with `scrypt + ChaCha20-Poly1305`, **forgotten passphrases cannot be recovered**. To reset Vento to a fresh vault:
  ```bash
  mkdir -p ~/vento-vault-backup
  mv ~/.local/share/vento/{vento.store.enc,widget-state.enc,credentials.enc,vault_meta.json} ~/vento-vault-backup/ 2>/dev/null || true
  ```
  Then relaunch `vento` to initialize a new vault.

### 3. Blank Window or WebKitGTK Hardware Acceleration Glitches
- **Symptom**: The `vento` window opens blank/black or flickers on certain NVIDIA, Mesa, or Wayland setups.
- **Fix**: Disable WebKit DMA-BUF rendering or GPU compositing when launching:
  ```bash
  WEBKIT_DISABLE_DMABUF_RENDERER=1 vento
  # If still blank on older GPUs:
  WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1 vento
  ```
- Check minimal startup diagnostics in `~/.local/share/vento/app-launch.log`.

### 4. GNOME Shell Extension Not Appearing or Not Updating
- **Verify installation & schema compilation**:
  ```bash
  glib-compile-schemas ~/.local/share/gnome-shell/extensions/vento-widget@vento.app/schemas/
  gnome-extensions enable vento-widget@vento.app
  gnome-extensions info vento-widget@vento.app
  ```
- **Reloading on Wayland**: GNOME Shell on Wayland does not support `Alt+F2` → `r`. After installing or updating the extension, **log out and log back in** so GNOME Shell loads the updated `extension.js`.
- **Inspect extension logs**:
  ```bash
  journalctl --user -xeu gnome-shell --since "10 minutes ago" | grep -i vento
  ```

### 5. Open-Meteo Offline or Rate-Limit Fallback
- **Symptom**: Temporary `429 Too Many Requests` or offline Wi-Fi shows cached or seed weather data.
- **Fix**: Vento automatically serves the encrypted local cache from `vento.store.enc` (or deterministic offline telemetry if no cache exists yet) without crashing. Once online, click the refresh button in the top bar, run `vento --refresh-widget`, or open **Settings → Direct API Verification Link** in your browser to confirm `api.open-meteo.com` is reachable.

### 6. Clean Complete Removal (App + Data + Keyring)
To remove binaries, desktop launchers, systemd timers, and extension files while keeping your encrypted data:
```bash
./uninstall.sh
```
To also wipe all encrypted local data and the OS Keyring master key:
```bash
rm -rf ~/.local/share/vento
secret-tool clear service vento key master_dek 2>/dev/null || true
```

---

## License

[MIT License](LICENSE)
