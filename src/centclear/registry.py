"""Open adapter registry for custom channel parsers and report exporters."""
from __future__ import annotations

from importlib import metadata
from typing import Callable, Any

_PARSERS: dict[str, Callable[..., Any]] = {}
_EXPORTERS: dict[str, Callable[..., Any]] = {}


def register_parser(name: str, fn: Callable[..., Any]) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("Parser name must not be empty")
    _PARSERS[key] = fn


def register_exporter(name: str, fn: Callable[..., Any]) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("Exporter name must not be empty")
    _EXPORTERS[key] = fn


def get_parser(name: str) -> Callable[..., Any]:
    key = name.strip().lower()
    if key not in _PARSERS:
        discover_entry_points()
    if key not in _PARSERS:
        raise KeyError(f"Unknown parser adapter: {name!r}")
    return _PARSERS[key]


def get_exporter(name: str) -> Callable[..., Any]:
    key = name.strip().lower()
    if key not in _EXPORTERS:
        discover_entry_points()
    if key not in _EXPORTERS:
        raise KeyError(f"Unknown exporter adapter: {name!r}")
    return _EXPORTERS[key]


def list_parsers() -> list[str]:
    discover_entry_points()
    return sorted(_PARSERS.keys())


def list_exporters() -> list[str]:
    discover_entry_points()
    return sorted(_EXPORTERS.keys())


def discover_entry_points() -> None:
    """Load standard Python entry_points under centclear.parsers and centclear.exporters."""
    eps = metadata.entry_points()
    for ep in eps.select(group="centclear.parsers"):
        if ep.name.lower() not in _PARSERS:
            _PARSERS[ep.name.lower()] = ep.load()
    for ep in eps.select(group="centclear.exporters"):
        if ep.name.lower() not in _EXPORTERS:
            _EXPORTERS[ep.name.lower()] = ep.load()
