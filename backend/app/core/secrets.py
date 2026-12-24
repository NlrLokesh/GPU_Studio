"""Credential manager supporting Windows Credential Manager (keyring) with .env/env fallback."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

DEFAULT_SERVICE_NAME = "gpu-studio-control-plane"

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "token",
    "secret",
    "key",
    "password",
    "authorization",
    "credential",
    "api_key",
)


def _load_keyring_module() -> Any | None:
    try:
        import keyring

        return keyring
    except Exception:
        return None


class SecretStore:
    """Reads/writes provider credentials via OS keyring with safe environment fallback."""

    def __init__(
        self,
        service_name: str = DEFAULT_SERVICE_NAME,
        *,
        use_keyring: bool = True,
        env_overrides: Mapping[str, str] | None = None,
    ) -> None:
        self.service_name = service_name
        self.use_keyring = use_keyring
        self._env_overrides: dict[str, str] | None = (
            dict(env_overrides) if env_overrides is not None else None
        )
        self._memory_secrets: dict[str, str] = {}
        self._deleted_keys: set[str] = set()

    def _read_keyring(self, name: str) -> str | None:
        if not self.use_keyring:
            return None
        kr = _load_keyring_module()
        if kr is None:
            return None
        try:
            value = kr.get_password(self.service_name, name)
            return value if value else None
        except Exception:
            return None

    def _read_env(self, name: str) -> str | None:
        if self._env_overrides is not None:
            val = self._env_overrides.get(name)
            return val if val else None
        val = os.environ.get(name)
        return val if val else None

    def get_secret(self, name: str) -> str | None:
        """Retrieve secret from OS Credential Manager, session memory, or env/.env."""
        if name in self._deleted_keys:
            return None
        val = self._read_keyring(name)
        if val is not None:
            return val
        mem_val = self._memory_secrets.get(name)
        if mem_val:
            return mem_val
        return self._read_env(name)

    def has_secret(self, name: str) -> bool:
        return self.get_secret(name) is not None

    def set_secret(self, name: str, value: str) -> bool:
        """Store secret in OS Credential Manager (with in-memory session fallback)."""
        self._deleted_keys.discard(name)
        self._memory_secrets[name] = value
        if self._env_overrides is not None:
            self._env_overrides[name] = value
        if not self.use_keyring:
            return False
        kr = _load_keyring_module()
        if kr is None:
            return False
        try:
            kr.set_password(self.service_name, name, value)
            return True
        except Exception:
            return False

    def delete_secret(self, name: str) -> bool:
        """Remove secret from OS Credential Manager and session memory."""
        self._memory_secrets.pop(name, None)
        if self._env_overrides is not None:
            self._env_overrides.pop(name, None)
        self._deleted_keys.add(name)
        if not self.use_keyring:
            return False
        kr = _load_keyring_module()
        if kr is None:
            return False
        try:
            kr.delete_password(self.service_name, name)
            return True
        except Exception:
            return False

    @staticmethod
    def redact_sensitive(data: Mapping[str, Any]) -> dict[str, Any]:
        """Recursively redact values whose keys look like credentials or auth headers."""
        redacted: dict[str, Any] = {}
        for k, v in data.items():
            lower_k = str(k).lower()
            if any(tok in lower_k for tok in _SENSITIVE_KEY_TOKENS):
                redacted[k] = "[REDACTED]"
            elif isinstance(v, Mapping):
                redacted[k] = SecretStore.redact_sensitive(v)
            elif isinstance(v, list):
                redacted[k] = [
                    SecretStore.redact_sensitive(item) if isinstance(item, Mapping) else item
                    for item in v
                ]
            elif isinstance(v, tuple):
                redacted[k] = tuple(
                    SecretStore.redact_sensitive(item) if isinstance(item, Mapping) else item
                    for item in v
                )
            else:
                redacted[k] = v
        return redacted
