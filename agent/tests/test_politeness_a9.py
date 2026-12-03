"""A9.1: a per-trip TTL override on the circuit breaker."""

from app.services.politeness import CircuitBreaker


def test_breaker_trip_ttl_override():
    now = [0.0]
    b = CircuitBreaker(900, clock=lambda: now[0])
    b.trip("a.example", "x")
    b.trip("b.example", "y", ttl_s=120)
    now[0] = 119
    assert b.is_open("a.example") and b.is_open("b.example")
    now[0] = 121
    assert b.is_open("a.example") and not b.is_open("b.example")
    now[0] = 901
    assert not b.is_open("a.example")
