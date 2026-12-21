"""Private settings. Only the entry points call this, so tests never pick up a real key.

Ordinary settings come from .env. The API key belongs in the OS credential store (Windows Credential
Manager, macOS Keychain, Linux Secret Service) so it is never in the project folder.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / ".env"
KEY = "ANTHROPIC_API_KEY"
SERVICE = "Thryve prototype"

log = logging.getLogger("thryve")


def load_settings(file: Path = FILE) -> None:
    """The terminal wins over the file, and both win over the credential store."""
    for name, value in read_file(file).items():
        os.environ.setdefault(name, value)
    if not os.environ.get(KEY) and (key := stored_key()):
        os.environ[KEY] = key


def read_file(file: Path = FILE) -> dict[str, str]:
    if not file.exists():
        return {}
    found = {}
    for line in file.read_text(encoding="utf-8-sig").splitlines():
        name, has_value, value = line.strip().partition("=")
        if has_value and not name.startswith("#") and value.strip():
            found[name.strip()] = value.strip().strip("\"'")
    return found


def _vault():
    try:
        import keyring  # optional, installed together with the Claude package
        return keyring
    except ImportError:
        return None


def stored_key() -> str | None:
    """None when there is no key or no credential store. A locked store must not stop the app."""
    try:
        vault = _vault()
        return vault.get_password(SERVICE, KEY) if vault else None
    except Exception as exc:
        log.warning("The credential store could not be read: %s", type(exc).__name__)
        return None


def store_key(key: str) -> None:
    vault = _vault()
    if vault is None:
        raise RuntimeError("The keyring package is missing. Run run.ps1 once, or: pip install -r requirements-ai.txt")
    vault.set_password(SERVICE, KEY, key)
    if stored_key() != key:
        raise RuntimeError("The credential store did not keep the key")


def forget_key() -> bool:
    if not stored_key():
        return False
    _vault().delete_password(SERVICE, KEY)
    return True


def move_key_from_file(file: Path = FILE) -> bool:
    """Puts a key written in .env into the credential store. The line is removed only once the key can be read back."""
    key = read_file(file).get(KEY)
    if not key:
        return False
    store_key(key)
    lines = file.read_text(encoding="utf-8-sig").splitlines()
    kept = [line for line in lines if line.strip().partition("=")[0] != KEY]
    file.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return True


def demo_mode() -> bool:
    """On for this prototype: invented people, sign-in without a password, scenarios and reset."""
    return os.getenv("THRYVE_DEMO_MODE", "on").strip().lower() != "off"
