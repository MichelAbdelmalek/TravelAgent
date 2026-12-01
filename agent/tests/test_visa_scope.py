"""Visa scope filter (A2.11.3c): drops wrong-country official pages, never adds trust."""

from __future__ import annotations

import logging

import pytest

from app.services.link_policy import classify, load_official_domains
from app.services.visa_scope import GENERIC, MATCH, OTHER_COUNTRY, filter_by_scope, scope_of

OFFICIAL = load_official_domains()


def sc(url: str, title: str = "", dest: str = "FR", res: str = "LB"):
    return scope_of(url, title, dest, res, official=OFFICIAL)


@pytest.mark.parametrize(
    "url",
    [
        "https://bj.ambafrance.org/spip.php?article1234",
        "https://et.ambafrance.org/Visas",
        "https://visa.vfsglobal.com/lbn/en/gbr/apply-visa",
    ],
)
def test_real_run_wrong_country_is_filtered(url):
    assert sc(url) is OTHER_COUNTRY


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://france-visas.gouv.fr/", GENERIC),
        ("https://visa.vfsglobal.com/lbn", MATCH),
        ("https://visa.vfsglobal.com/lbn/en/fra/apply-visa", MATCH),
        ("https://www.ambafrance.org/Applying-for-a-French-Visa", GENERIC),
        ("https://lb.ambafrance.org/Visas", MATCH),
        ("https://www.google.com/search?q=france+visa+lebanon", GENERIC),
    ],
)
def test_real_run_kept(url, expected):
    assert sc(url) is expected


def test_vfs_residence_must_match_and_dest_must_match():
    assert sc("https://visa.vfsglobal.com/are/en/fra/apply") is OTHER_COUNTRY  # wrong residence
    assert sc("https://visa.vfsglobal.com/lbn/fr/fra/") is MATCH
    assert sc("https://visa.vfsglobal.com/lbn/en/deu/") is OTHER_COUNTRY
    assert sc("https://visa.vfsglobal.com/lbn/en/") is MATCH  # no destination segment


def test_vfs_legacy_names():
    assert sc("https://www.vfsglobal.com/France/Lebanon/") is MATCH
    assert sc("https://www.vfsglobal.com/UnitedKingdom/Lebanon/") is OTHER_COUNTRY
    assert sc("https://www.vfsglobal.com/France/Egypt/") is OTHER_COUNTRY


def test_tls_host_and_path():
    assert sc("https://fr.tlscontact.com/lb/") is MATCH
    assert sc("https://visas-fr.tlscontact.com/visa/LB/LB2FR2/home") is MATCH
    assert sc("https://de.tlscontact.com/lb/") is OTHER_COUNTRY  # wrong destination
    assert sc("https://fr.tlscontact.com/eg/") is OTHER_COUNTRY  # wrong residence
    assert sc("https://visas-fr.tlscontact.com/") is GENERIC
    assert sc("https://www.tlscontact.com/") is GENERIC


def test_bls_hosts():
    assert sc("https://blsspainvisa.com/", dest="ES") is GENERIC  # destination only
    assert sc("https://blsspainvisa.com/lebanon/", dest="ES", res="LB") is MATCH
    assert sc("https://www.blsinternational.com/morocco/", dest="ES", res="LB") is OTHER_COUNTRY
    assert sc("https://blsportugalvisa.com/", dest="ES", res="LB") is OTHER_COUNTRY


def test_embassy_subdomain_shapes():
    assert sc("https://ambafrance.org/") is GENERIC
    assert sc("https://www.ambafrance.org/") is GENERIC
    assert sc("https://ambafrance-bj.org/") is OTHER_COUNTRY
    assert sc("https://ambafrance-lb.org/") is MATCH
    assert sc("https://uk.ambafrance.org/", res="GB") is MATCH  # 'uk' alias
    assert sc("https://us.ambafrance.org/") is OTHER_COUNTRY


def test_language_segment_is_not_a_country():
    assert sc("https://france-visas.gouv.fr/fr/web/france-visas/") is GENERIC
    assert sc("https://example.gouv.fr/en/visa", dest="FR") is GENERIC
    assert sc("https://www.diplomatie.gouv.fr/en/") is GENERIC


def test_cctld_rule_and_generic_exempt():
    assert sc("https://www.gov.uk/check-uk-visa") is OTHER_COUNTRY
    assert sc("https://visa.example.io/info") is GENERIC
    assert sc("https://portal.example.co/info") is GENERIC
    assert sc("https://www.example.gov.lb/visa", dest="FR", res="LB") is MATCH


def test_country_names_in_url_and_french_titles():
    assert sc("https://example.org/visa", "Visa pour le Bénin") is OTHER_COUNTRY
    assert sc("https://example.org/visa", "Visa pour le Royaume-Uni") is OTHER_COUNTRY
    assert sc("https://example.org/x/ethiopia-visa") is OTHER_COUNTRY
    assert sc("https://example.org/united-kingdom") is OTHER_COUNTRY
    assert sc("https://example.org/visa", "Visa pour la France depuis le Liban") is MATCH
    assert sc("https://example.org/visa", "France visa guide") is GENERIC
    assert sc("https://example.org/guinea-bissau") is OTHER_COUNTRY
    assert sc("https://example.org/nigeria-visa") is OTHER_COUNTRY


def test_residence_mention_wins_over_other_mentions():
    assert sc("https://example.org/visa", "Lebanon and Benin visa") is MATCH


def test_iso3_in_path_only_and_collision_words_ignored():
    assert sc("https://example.org/gbr/visa") is OTHER_COUNTRY
    assert sc("https://example.org/apply-and-pay/can") is GENERIC


def test_garbage_input_does_not_raise():
    assert sc("not a url") is GENERIC
    assert sc("https://[::1/") is GENERIC


def test_filter_grants_no_trust():
    # Scope never upgrades: an unknown-trust host stays unknown, and a government page that is MATCH is still
    # classified only by the allowlist.
    url = "https://lb.ambafrance.org/Visas"
    assert sc(url) is MATCH
    assert classify("https://evil.example/lb/", OFFICIAL).value == "UNKNOWN"
    assert sc("https://evil.example/lb/") is GENERIC  # scope says nothing about trust


def test_filter_by_scope_drops_and_sorts_match_first(caplog):
    items = [
        ("https://france-visas.gouv.fr/", "France-Visas"),
        ("https://bj.ambafrance.org/spip.php?x=1", "Ambassade de France au Bénin"),
        ("https://visa.vfsglobal.com/lbn/en/fra/apply-visa", "VFS"),
        ("https://visa.vfsglobal.com/lbn/en/gbr/apply-visa", "VFS UK"),
    ]
    with caplog.at_level(logging.INFO, logger="app.services.visa_scope"):
        out = filter_by_scope(items, "FR", "LB", url=lambda i: i[0], title=lambda i: i[1], official=OFFICIAL)
    assert [u for u, _ in out] == ["https://visa.vfsglobal.com/lbn/en/fra/apply-visa", "https://france-visas.gouv.fr/"]
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "kept=2 dropped=2" in text
    for secret in ("bj.", "gbr", "Bénin", "lbn", "france"):
        assert secret not in text


async def test_hybrid_visa_drops_wrong_country_results():
    from app.agents.trace import RunTrace
    from app.models.request import PlanRequest
    from app.orchestration import fallbacks, hybrid
    from tests.conftest import load_example

    class FakeWeb:
        async def search_results(self, query, site=None, max_results=4):
            return [
                {"url": "https://bj.ambafrance.org/spip.php?x=1", "title": "Benin"},
                {"url": "https://visa.vfsglobal.com/lbn/en/gbr/apply-visa", "title": "UK"},
                {"url": "https://france-visas.gouv.fr/", "title": "France-Visas"},
                {"url": "https://visa.vfsglobal.com/lbn/en/fra/apply-visa", "title": "VFS France"},
            ]

    req = PlanRequest.model_validate(load_example("plan-request.json"))
    req = req.model_copy(
        update={
            "destination": req.destination.model_copy(update={"country": "FR"}),
            "residence": req.residence.model_copy(update={"country": "LB"}),
        }
    )
    brief = fallbacks.deterministic_brief(req, OFFICIAL)
    section = await hybrid.build_visa_hybrid(FakeWeb(), req, brief, OFFICIAL, RunTrace())  # type: ignore[arg-type]
    urls = [s.url for s in section.sources]
    assert not any("bj.ambafrance" in u or "/gbr/" in u for u in urls)
    assert "https://france-visas.gouv.fr/" in urls


def test_schengen_members_are_all_strings_norway_is_not_yaml_false():
    import pathlib

    import yaml

    data = yaml.safe_load(pathlib.Path(__file__).resolve().parents[1].joinpath("app/data/visa_hints.yaml").read_text())
    members = data["schengen_members"]
    assert all(isinstance(m, str) for m in members)
    assert "NO" in members
