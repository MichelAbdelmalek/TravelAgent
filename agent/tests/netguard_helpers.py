"""Shared helper: make any socket connection or DNS lookup fail the test."""

from __future__ import annotations

import socket

import pytest


def block_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def _no(*a, **k):  # type: ignore[no-untyped-def]
        calls.append(str(a[:2]))
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", _no)
    monkeypatch.setattr(socket, "getaddrinfo", _no)
    return calls
