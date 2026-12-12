#!/usr/bin/env python3
"""Repository privacy, secret leakage, artifact, and branding hygiene audit for Vento.

Audits:
1. All tracked/staged git files (or working-tree repository files before initial commit).
2. Full git commit history (commit messages, changed filenames, and added diff lines) when `.git` exists.

Checks for:
- Personal usernames/paths (e.g., `/home/<user>/`, `/Users/<user>/`, personal vault paths)
- Personal homelab domains and private RFC1918 LAN IPs (allowing `127.0.0.1` loopback and explicit SSRF test vectors)
- Hardcoded email addresses (allowing GNOME extension UUID `vento-widget@vento.app` and standard example domains)
- API keys, tokens, and private key PEM blocks (`AIza...`, `sk-...`, `ghp_...`, `BEGIN .* PRIVATE KEY`, etc.)
- Forbidden encrypted store and runtime artifacts (`*.enc`, `*.db*`, `vault_meta.json`, `widget-state.*`,
  `credentials.enc*`, `app-launch.log`, `.runtime-rev`, `*.lock`, `.env`)
- Leftover legacy branding or removed sync-provider references

Exits 0 when clean and 1 with actionable findings when any violation is detected.
"""

from __future__ import annotations

import argparse
import fnmatch
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".venv",
        "venv",
        "node_modules",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)

# Construct legacy/removed identifiers without embedding literal matches in this script.
_LEGACY_AURA = "aura"
_LEGACY_WEATHER = "weather"
_LEGACY_NEXT = "next"
_LEGACY_CLOUD = "cloud"
_LEGACY_WEB = "web"
_LEGACY_DAV = "dav"
_LEGACY_NC = "nc"
_VAULT_PART_1 = "Second"
_VAULT_PART_2 = "Brain"
_DOMAIN_DUCK = "duck" + "dns"
_DOMAIN_FRITZ = "fritz"

FORBIDDEN_ARTIFACT_EXACT = frozenset(
    {
        "vault_meta.json",
        "app-launch.log",
        ".runtime-rev",
        ".env",
    }
)

FORBIDDEN_ARTIFACT_GLOBS = (
    "*.enc",
    "*.enc.json",
    "credentials.enc*",
    "*.db",
    "*.db-*",
    "*.sqlite",
    "*.sqlite*",
    "widget-state.*",
    "*.lock",
    "*.key",
    ".env.*",
)

ALLOWED_ENV_TEMPLATES = frozenset({".env.example", ".env.template", ".env.sample"})

CONTENT_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "Hardcoded Linux home path",
        re.compile(r"/home/(?!<user>|your[-_]user\b)[A-Za-z0-9._-]+(?:/|\b)"),
    ),
    (
        "Hardcoded macOS home path",
        re.compile(r"/Users/(?!<user>|your[-_]user\b)[A-Za-z0-9._-]+(?:/|\b)"),
    ),
    (
        "Hardcoded Windows user path",
        re.compile(r"C:\\{1,2}Users\\{1,2}(?!<user>)[A-Za-z0-9._-]+", re.IGNORECASE),
    ),
    (
        "Personal Obsidian Vault reference",
        re.compile(rf"{_VAULT_PART_1}_{_VAULT_PART_2}", re.IGNORECASE),
    ),
    (
        "Personal DuckDNS domain",
        re.compile(rf"{_DOMAIN_DUCK}\.org", re.IGNORECASE),
    ),
    (
        "Personal FritzBox domain",
        re.compile(rf"{_DOMAIN_FRITZ}\.box", re.IGNORECASE),
    ),
    (
        "Personal local homelab domain",
        re.compile(r"\b(?:home\.arpa|myfritz\.net)\b", re.IGNORECASE),
    ),
    (
        "Google API key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    ),
    (
        "Secret API key (sk-*)",
        re.compile(r"\bsk-(?:(?:proj|live|test|ant)-)?[A-Za-z0-9]{16,}\b|\bsk-[A-Za-z0-9_-]{24,}\b"),
    ),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    (
        "GitLab token",
        re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "AWS access key ID",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "Slack token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
    ),
    (
        "Private key PEM block",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
    (
        "Legacy app branding",
        re.compile(
            rf"(?:{_LEGACY_AURA}[-_]?{_LEGACY_WEATHER}|{_LEGACY_AURA}://|{_LEGACY_AURA}\.db"
            rf"|{_LEGACY_AURA}-widget|{_LEGACY_AURA}_session|{_LEGACY_AURA}_e2ee)",
            re.IGNORECASE,
        ),
    ),
    (
        "Removed sync-provider reference",
        re.compile(
            rf"(?:{_LEGACY_NEXT}{_LEGACY_CLOUD}|{_LEGACY_WEB}{_LEGACY_DAV}"
            rf"|{_LEGACY_NC}_sync|remote\.php/{_LEGACY_DAV})",
            re.IGNORECASE,
        ),
    ),
]

_RFC1918_RE = re.compile(r"\b((?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3})\b")
_FRITZ_SUBNET_RE = re.compile(r"\b192\.168\.178\.\d{1,3}\b")
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

ALLOWED_EXACT_EMAILS = frozenset(
    {
        "vento-widget@vento.app",
    }
)
ALLOWED_EMAIL_DOMAIN_SUFFIXES = (
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
)
_SSRF_CONTEXT_KEYWORDS = (
    "ssrf",
    "rfc1918",
    "private",
    "blocked",
    "reject",
    "disallow",
    "validate_outbound_url",
    "_check_ip_allowed",
)


def _is_ssrf_test_file(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    return (
        norm.startswith("tests/")
        or norm == "scripts/run_pentest.py"
        or norm.startswith("SECURITY")
    )


def check_forbidden_artifact(rel_path: str) -> str | None:
    name = Path(rel_path).name
    if name in ALLOWED_ENV_TEMPLATES:
        return None
    if name in FORBIDDEN_ARTIFACT_EXACT:
        return f"forbidden runtime/secret artifact '{name}'"
    for pattern in FORBIDDEN_ARTIFACT_GLOBS:
        if fnmatch.fnmatch(name, pattern):
            return f"forbidden runtime/secret artifact matching '{pattern}'"
    return None


def _is_allowed_email(email: str) -> bool:
    lowered = email.lower()
    if lowered in ALLOWED_EXACT_EMAILS:
        return True
    _, _, domain = lowered.partition("@")
    return any(domain == suffix or domain.endswith(f".{suffix}") for suffix in ALLOWED_EMAIL_DOMAIN_SUFFIXES)


def scan_text_lines(rel_path: str, text: str) -> list[str]:
    findings: list[str] = []
    lines = text.splitlines()
    ssrf_file = _is_ssrf_test_file(rel_path)

    for idx, line in enumerate(lines, start=1):
        for label, pat in CONTENT_RULES:
            m = pat.search(line)
            if m:
                findings.append(f"{rel_path}:{idx}: matched {label} ({m.group(0)!r})")

        # Hardcoded email addresses (excluding GNOME extension UUID & standard example domains)
        for m in _EMAIL_RE.finditer(line):
            email = m.group(1)
            if not _is_allowed_email(email):
                findings.append(f"{rel_path}:{idx}: matched Hardcoded email address ({email!r})")

        # Private RFC1918 LAN IPs (127.0.0.1 loopback is never matched by _RFC1918_RE)
        if _FRITZ_SUBNET_RE.search(line):
            m = _FRITZ_SUBNET_RE.search(line)
            if m:
                findings.append(f"{rel_path}:{idx}: matched Private FritzBox LAN IP ({m.group(0)!r})")
                continue

        for m in _RFC1918_RE.finditer(line):
            ip_str = m.group(1)
            try:
                ip_obj = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if not ip_obj.is_private or ip_obj.is_loopback:
                continue
            if ssrf_file:
                lo = max(0, idx - 4)
                hi = min(len(lines), idx + 3)
                window = "\n".join(lines[lo:hi]).lower()
                if any(kw in window for kw in _SSRF_CONTEXT_KEYWORDS):
                    continue
            findings.append(f"{rel_path}:{idx}: matched Private RFC1918 LAN IP ({ip_str!r})")

    return findings


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        check=False,
    )


def _discover_files(repo_root: Path) -> tuple[list[Path], bool]:
    """Returns `(files_to_scan, has_git_history)`."""
    git_dir = repo_root / ".git"
    has_git = git_dir.exists()
    has_head = False

    if has_git:
        head_proc = _run_git(repo_root, "rev-parse", "--verify", "HEAD")
        has_head = head_proc.returncode == 0

        ls_proc = _run_git(repo_root, "ls-files", "-z")
        if ls_proc.returncode == 0:
            raw_entries = [p for p in ls_proc.stdout.split(b"\x00") if p]
            if raw_entries:
                files = [repo_root / p.decode("utf-8", errors="surrogateescape") for p in raw_entries]
                return files, has_head

    files: list[Path] = []
    for path in repo_root.rglob("*"):
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return sorted(files), has_head


def _audit_git_history(repo_root: Path, self_rel: str | None) -> tuple[list[str], int]:
    findings: list[str] = []
    rev_proc = _run_git(repo_root, "rev-list", "--all")
    if rev_proc.returncode != 0:
        return findings, 0

    commits = [line.decode("utf-8", errors="replace").strip() for line in rev_proc.stdout.splitlines() if line.strip()]
    for oid in commits:
        short_oid = oid[:10]

        # 1. Check file paths touched in this commit for forbidden artifacts
        names_proc = _run_git(repo_root, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", oid)
        if names_proc.returncode == 0:
            for raw_name in names_proc.stdout.splitlines():
                rel = raw_name.decode("utf-8", errors="replace").strip()
                if not rel:
                    continue
                art_err = check_forbidden_artifact(rel)
                if art_err:
                    findings.append(f"git:{short_oid}:{rel}: {art_err}")

        # 2. Check commit message
        msg_proc = _run_git(repo_root, "log", "-1", "--format=%B", oid)
        if msg_proc.returncode == 0:
            msg_text = msg_proc.stdout.decode("utf-8", errors="replace")
            for f in scan_text_lines(f"git:{short_oid}:<commit-message>", msg_text):
                findings.append(f)

        # 3. Check added lines in commit diff
        diff_proc = _run_git(repo_root, "diff-tree", "--no-commit-id", "-p", "--root", "--no-ext-diff", oid)
        if diff_proc.returncode != 0:
            continue

        current_file = "<unknown>"
        added_lines_by_file: dict[str, list[str]] = {}
        for raw_line in diff_proc.stdout.splitlines():
            line = raw_line.decode("utf-8", errors="replace")
            if line.startswith("+++ b/"):
                current_file = line[6:]
                continue
            if line.startswith("+++ /dev/null"):
                current_file = "<deleted>"
                continue
            if line.startswith("+") and not line.startswith("+++"):
                if self_rel and current_file == self_rel:
                    continue
                if current_file == "<deleted>":
                    continue
                added_lines_by_file.setdefault(current_file, []).append(line[1:])

        for cfile, added in added_lines_by_file.items():
            for f in scan_text_lines(cfile, "\n".join(added)):
                findings.append(f"git:{short_oid}:{f}")

    return findings, len(commits)


def audit_repo(repo_root: Path, *, check_history: bool = True) -> tuple[int, list[str], int, int]:
    """Audits `repo_root` and returns `(exit_code, findings, files_scanned, commits_scanned)`."""
    repo_root = repo_root.resolve()
    self_path = Path(__file__).resolve()
    try:
        self_rel = self_path.relative_to(repo_root).as_posix()
    except ValueError:
        self_rel = None

    files, has_head = _discover_files(repo_root)
    findings: list[str] = []
    scanned = 0

    for path in files:
        if not path.exists() or not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()

        art_err = check_forbidden_artifact(rel)
        if art_err:
            findings.append(f"{rel}: {art_err}")

        if path.resolve() == self_path:
            continue

        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        scanned += 1
        findings.extend(scan_text_lines(rel, text))

    commits_scanned = 0
    if check_history and has_head:
        hist_findings, commits_scanned = _audit_git_history(repo_root, self_rel)
        findings.extend(hist_findings)

    return (1 if findings else 0), findings, scanned, commits_scanned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit Vento repository for privacy, secret, artifact, and branding leaks.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root directory to audit.")
    parser.add_argument("--skip-history", action="store_true", help="Skip git commit history inspection.")
    args = parser.parse_args(argv)

    code, findings, scanned, commits = audit_repo(args.root, check_history=not args.skip_history)
    if code != 0:
        print("[FAIL] Repository privacy & hygiene audit detected violations:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Repository privacy, secret, artifact, and branding audit clean "
        f"({scanned} files, {commits} git commits scanned)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
