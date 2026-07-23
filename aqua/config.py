"""YAML configuration handling for AQUA."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class ConfigError(RuntimeError):
    """Raised when the configuration is missing entries or is malformed."""


_MISSING = object()
_ABSENT = object()


class Config:
    """
    Thin wrapper around the parsed YAML providing dotted-key access,
    explicit error messages and path resolution.

    Relative paths found in the configuration are resolved against
    ``base_dir`` (the top-level ``base_dir`` key, or the current working
    directory if that key is absent).
    """

    def __init__(self, data: dict, base_dir: Path, prefix: str = ""):
        if not isinstance(data, dict):
            raise ConfigError(f"'{prefix or 'configuration'}' must be a mapping, got {type(data).__name__}")
        self._data = data
        self.base_dir = base_dir
        self.prefix = prefix

    @classmethod
    def from_file(cls, path: str | Path) -> "Config":
        """Load a configuration from a YAML file."""
        path = Path(path).expanduser()
        if not path.is_file():
            raise ConfigError(f"Configuration file not found: {path}")

        with open(path, "r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)

        if data is None:
            raise ConfigError(f"Configuration file is empty: {path}")

        base_dir = data.get("base_dir")
        base_dir = Path(base_dir).expanduser().resolve() if base_dir else Path.cwd()

        return cls(data, base_dir)

    def _qualify(self, key: str) -> str:
        return f"{self.prefix}.{key}" if self.prefix else key

    def get(self, key: str, default: Any = _MISSING) -> Any:
        """Look up a (possibly dotted) key, falling back to ``default``."""
        node: Any = self._data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                if default is _MISSING:
                    raise ConfigError(f"Missing required configuration key: '{self._qualify(key)}'")
                return default
            node = node[part]
        return node

    def section(self, key: str, default: Any = _MISSING) -> "Config":
        """Return a sub-section as a :class:`Config`."""
        data = self.get(key, {} if default is _MISSING else default)
        return Config(data or {}, self.base_dir, self._qualify(key))

    def path(self, key: str, default: Any = _MISSING) -> Path:
        """Return a key as an absolute :class:`Path`."""
        value = self.get(key, default)
        if isinstance(value, Path):
            return value if value.is_absolute() else (self.base_dir / value).resolve()
        if not isinstance(value, str):
            raise ConfigError(f"'{self._qualify(key)}' must be a path, got {type(value).__name__}")
        candidate = Path(value).expanduser()
        return candidate if candidate.is_absolute() else (self.base_dir / candidate).resolve()

    def int_or_none(self, key: str, default: Any = None) -> int | None:
        """Return an integer key, allowing ``null`` to mean 'no limit'."""
        value = self.get(key, default)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"'{self._qualify(key)}' must be an integer or null, got {value!r}") from exc

    def keys(self) -> list[str]:
        """Return the keys of this section, in file order."""
        return list(self._data)

    def as_dict(self) -> dict:
        """Return the underlying dictionary."""
        return self._data

    def __contains__(self, key: str) -> bool:
        # A distinct sentinel: passing _MISSING would ask get() to raise.
        return self.get(key, _ABSENT) is not _ABSENT

    def __repr__(self) -> str:
        return f"Config({self.prefix or 'root'}, keys={self.keys()})"
