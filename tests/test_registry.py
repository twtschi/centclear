"""Tests for the open adapter registry."""
from __future__ import annotations

import pytest

from centclear.registry import get_exporter, get_parser, list_exporters, list_parsers, register_exporter, register_parser


def test_register_and_lookup_adapters() -> None:
    register_parser("custom_csv", lambda src: src)
    register_exporter("custom_out", lambda res: res)

    assert "custom_csv" in list_parsers()
    assert "custom_out" in list_exporters()
    assert get_parser("custom_csv")("ok") == "ok"
    assert get_exporter("custom_out")(123) == 123

    with pytest.raises(KeyError):
        get_parser("nonexistent_adapter")
