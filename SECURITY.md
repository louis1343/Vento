# Vento Security Architecture & Vulnerability Policy

## Core Security Guarantees

1. **Authenticated Encrypted Local Storage (`0700` / `0600`)**
   - Every persisted local file holding user preferences, saved cities, recently viewed history, cached weather, widget state, and optional API credentials is stored exclusively inside `~/.local/share/vento/` (`chmod 0700`) with strict `0600` file permissions, symlink-refusal (`O_NOFOLLOW` + `ensure_not_symlink`), and atomic write replacement.
   - **Zero plaintext user data on disk:** Vento does **not** write plaintext SQLite `.db` files (or `-wal`/`-shm` sidecars) or plaintext `widget-state.json` / `config.json` files.
   - All sensitive stores are authenticated and encrypted using **RFC 8439 ChaCha20-Poly1305 AEAD** (`vento_enc` envelope) with explicit domain-separated Additional Authenticated Data (`vento-store-v1:<purpose>:<alg>`):
     - `vento.store.enc` (`purpose="store"`): settings, saved cities, recent history, and weather cache.
     - `widget-state.enc` (`purpose="widget"`): widget snapshot watched by `vento-widget` and the GNOME Shell extension.
     - `credentials.enc` (`purpose="credentials"`): optional user-supplied `weather_api_key` encrypted under the Master Data Encryption Key (DEK).
   - Minimal startup diagnostics (`app-launch.log`, `0600`, symlink-refused) only record redacted GTK/startup error types and never log locations, coordinates, API keys, or passphrases.

2. **Dual Unlock Architecture (`OS Keyring` vs `Master Passphrase`) & Fail-Closed Invariant**
   - **Mode A — `keyring` (Default for Seamless Daily Use):** Generates a 32-byte random Master DEK (`secrets.token_bytes(32)`) and stores it in the FreeDesktop Secret Service / GNOME Keyring (`libsecret`, schema `io.vento.Credentials`). In headless environments without D-Bus Secret Service, `SecretVault` falls back to machine-bound ChaCha20-Poly1305 keywrap inside `vault_meta.json`.
   - **Mode B — `passphrase` (User-Configured Master Passphrase Lock):** Wraps the Master DEK using `scrypt(N=16384, r=8, p=1)` + ChaCha20-Poly1305 (`purpose="keywrap"`) inside `vault_meta.json` and **deletes the DEK from the OS Keyring**, uniformly locking `vento.store.enc`, `widget-state.enc`, and `credentials.enc` at rest. Headless/scripted unlock uses `--passphrase-fd <fd>` (never CLI argv).
   - **Fail-Closed Guarantee:** Whenever `vento.store.enc` already exists on disk and DEK lookup or unwrap fails (locked keyring, wrong passphrase, corrupted/missing `vault_meta.json`, or tampered lock mode), Vento fails closed (`CryptoIntegrityError` / locked gate) and **never** generates a new key or overwrites user data.

3. **Zero Cloud Accounts, Zero Remote Sync & Zero Telemetry**
   - Vento operates 100% locally with zero user accounts, zero analytics/telemetry, and zero third-party cloud sync infrastructure.
   - The GNOME Shell extension (`vento-widget@vento.app`) obtains decrypted widget payloads strictly in memory via asynchronous `Gio.Subprocess.new([bin, '--widget-payload'], ...)` with a `512 KiB` stdout cap, writing zero plaintext JSON files to disk.

4. **Safe Weather API Handling & Secret Redaction**
   - Default weather, air-quality, and geocoding queries use key-free public **Open-Meteo** HTTPS APIs (`api.open-meteo.com`, `air-quality-api.open-meteo.com`, `geocoding-api.open-meteo.com`).
   - Optional custom commercial HTTPS endpoints (`api_custom_base_url`) are validated via `validate_outbound_url()` (HTTPS-only, rejecting query strings, fragments, embedded `user:pass@` credentials, loopback, RFC1918 private networks, CGNAT, link-local/cloud metadata, and IPv4-mapped IPv6 addresses).
   - Optional user-supplied API keys live exclusively inside DEK-encrypted `credentials.enc`, are never returned in IPC state responses (`hasCustomApiKey` boolean only), and `redact_url_secrets()` masks `apikey=`, `token=`, `secret=`, `password=`, embedded credentials, and Bearer tokens in all outbound errors, IPC responses, and diagnostics.

5. **Geolocation Privacy Rounding (`~1.1 km` Grid)**
   - Geolocation is disabled until explicit user opt-in (`geo_consent` / `ip_geo_fallback`). Coordinates are strictly rounded to `2` decimal places (`~1.1 km` grid) before storage or outbound API requests.

6. **SSRF, TLS Downgrade & Loopback IPC / WebKit Hardening**
   - Outbound HTTP clients enforce TLS 1.2+ certificate verification, `1 MiB` bounded reads (`read_bounded_response`), and `SafeRedirectHandler` blocking `HTTPS -> HTTP` downgrade redirects and SSRF redirect targets.
   - `HardenedLoopbackServer` binds strictly to `127.0.0.1` and enforces exact `Host` validation (anti-DNS-rebinding), `HttpOnly; SameSite=Strict` `vento_session` cookies, `Origin` and `Sec-Fetch-Site: same-origin` checks, `X-Vento-CSRF` verification, `Content-Type: application/json`, and strict static asset containment (`UI_DIR`, `assets`, `assets/cities`).
   - Native GTK3 WebKit2 / GTK4 WebKit6 windows lock `NAVIGATION_ACTION` to the exact loopback origin and hand off `https://` links (`NEW_WINDOW_ACTION` / `create`) to `Gio.AppInfo.launch_default_for_uri`.

7. **Strict Content Security Policy & Injection Defense**
   - Web UI serves `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'` with zero inline `<script>`, zero inline `style=` attributes, zero external `https://` resources, and strictly static bundled CC0 SVGs.
   - Untrusted strings are normalized and stripped of HTML angle brackets and control characters (`sanitize_text`), DOM updates use `textContent` / `createElementNS` (zero `innerHTML` / `eval`), and `safe_json_loads()` blocks oversized payloads, deep recursion bombs, and `__proto__` / `constructor` / `prototype` keys.

---

## Threat Model & Penetration Test Matrix (`PT-01` – `PT-06`)

| Test ID | Attack Surface | Verification Coverage |
| :--- | :--- | :--- |
| **`PT-01`** | **XSS, DOM Injection, Prototype Pollution & CSP** | Sanitizer & weather normalizer XSS/ANSI stripping; `__proto__`/`constructor`/`prototype` JSON rejection; static scan of UI HTML/JS/CSS, city SVGs, and GNOME extension for unsafe sinks, inline scripts/styles, and external CSP sources |
| **`PT-02`** | **SSRF, Redirect Downgrade, Loopback CSRF & Redaction** | `validate_outbound_url` blocking `http://`, `file://`, `gopher://`, loopback, RFC1918, CGNAT, `169.254.169.254`, IPv4-mapped IPv6, query/fragment/creds; `SafeRedirectHandler` downgrade blocking; `HardenedLoopbackServer` Host/Origin/Cookie/CSRF checks; `redact_url_secrets()` on outbound errors & IPC |
| **`PT-03`** | **Path Traversal, Symlink Races, JSON Bombs & Schema Fuzzing** | Valid `/assets/cities/*.svg` `200` vs traversal (`/../`, `%2e%2e`, `assets/cities/../../`) rejection; symlink refusal across `data_dir` & `app-launch.log`; 2 MiB & 40-deep JSON bombs; schema/SQLi fuzzing |
| **`PT-04`** | **Encrypted Local Storage, Raw Disk Audit & Fail-Closed Lock** | Full raw-byte scan of every file in `data_dir` asserting zero plaintext city names/coords/settings/weather/API keys, `0700`/`0600` perms, zero `.db`/`.json` user stores; AEAD bit-flip & cross-purpose AAD substitution failure; wrong-passphrase & tampered `vault_meta.json` fail-closed data preservation; `lock_vault` DEK/API-key isolation |
| **`PT-05`** | **IPC, CLI & Extension Command Injection** | Shell metacharacter fuzzing on IPC actions; `--passphrase-fd` FD-only safety; static audit confirming zero `shell=True`, `os.system`, `os.popen`, `eval`, `exec`, or `spawn_command_line` |
| **`PT-06`** | **Cloud-Sync Removal & Rebranding Hygiene** | Static codebase, settings, and IPC audit confirming complete removal of deprecated cloud-sync modules/actions/flags and legacy app identifiers |

---

## Running Security Checks Locally

```bash
# Run unit & integration tests
make test

# Run 6-stage offensive pentest suite and regenerate SECURITY_PENTEST_REPORT.md
make pentest

# Run repository privacy, secret leak, artifact & branding hygiene audit
make privacy-audit

# Run all checks together
make all-checks
```

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories on this repository rather than opening a public issue with exploit details.
