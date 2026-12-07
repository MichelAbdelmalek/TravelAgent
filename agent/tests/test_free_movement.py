"""EU/EEA/Swiss free movement rule inside Schengen."""

from __future__ import annotations

import pycountry
import pytest

from app.services.free_movement import free_movement, free_movement_nationals


@pytest.mark.parametrize("pair", [("FR", "DE"), ("DE", "FR"), ("CY", "ES"), ("IE", "IT"), ("NO", "DE"), ("IS", "FR"),
                                  ("LI", "AT"), ("CH", "IT"), ("BG", "NL")])
def test_eu_eea_swiss_nationals_to_a_schengen_destination(pair: tuple[str, str]) -> None:
    assert free_movement(*pair) is True


@pytest.mark.parametrize("pair", [("GB", "DE"), ("AD", "FR"), ("MC", "FR"), ("SM", "IT"), ("VA", "IT"), ("EG", "DE"),
                                  ("US", "FR"), ("TR", "DE")])
def test_not_covered(pair: tuple[str, str]) -> None:
    assert free_movement(*pair) is False


@pytest.mark.parametrize("pair", [("FR", "IE"), ("FR", "CY"), ("FR", "GB"), ("DE", "TR")])
def test_destination_must_be_schengen(pair: tuple[str, str]) -> None:
    assert free_movement(*pair) is False


def test_input_is_normalised() -> None:
    assert free_movement(" fr ", "de") is True
    assert free_movement("", "DE") is False
    assert free_movement("FR", "") is False


def test_the_list_has_31_nationals_and_every_code_is_iso2() -> None:
    nats = free_movement_nationals()
    assert len(nats) == 31
    assert all(pycountry.countries.get(alpha_2=c) is not None for c in nats)
