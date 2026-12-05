"""A15.2.5: the official starting point shown when an automatic visa check could not read a page.

Order (all from reviewed data, never guessed): the destination's official application portal from `visa_hints.yaml`,
the first official government home page from `official_domains.yaml` (`by_country`), for Schengen members the European
Commission visa policy page from `visa_sources.yaml`, and last a web-search link labelled as not official. No
provider is ever returned. Pure: no network.
"""

from __future__ import annotations

from app.models.common import Link, LinkKind
from app.services.link_policy import OfficialDomains, load_official_domains, make_link, official_sites_by_role
from app.tools.deeplinks import web_search_url

# the page already listed in visa_sources.yaml (src.fr.ec_apply); never a guessed address
EC_VISA_POLICY = "https://home-affairs.ec.europa.eu/policies/schengen/visa-policy/applying-schengen-visa_en"


def start_link(dest: str, official: OfficialDomains | None = None, ec_url: str | None = None) -> Link | None:
    official = official or load_official_domains()
    d = dest.upper()
    portal = official.portals.get(d) or None
    if portal:
        ln = make_link(portal, "Official visa portal", LinkKind.OFFICIAL, official)
        if ln is not None:
            return ln
    sites = official_sites_by_role(d, official)
    if sites:
        ln = make_link(f"https://{sites[0]}/", f"Official site ({sites[0]})", LinkKind.OFFICIAL, official)
        if ln is not None:
            return ln
    if d in official.schengen_members:
        ln = make_link(ec_url or EC_VISA_POLICY, "European Commission: Schengen visa policy", LinkKind.OFFICIAL, official)
        if ln is not None:
            return ln
    from app.tools import entry_parse as ep

    name = ep.country_name(d)
    if not name:
        return None
    return make_link(web_search_url(f"{name} visa requirements"), "Web search, not an official site", LinkKind.SEARCH, official)
