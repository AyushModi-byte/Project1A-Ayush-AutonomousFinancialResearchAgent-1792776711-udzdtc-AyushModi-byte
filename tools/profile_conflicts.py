"""Where sources disagree about a company (T08): detection only, never resolution.

Two sources describing one fact in two ways is the normal case, and most differences are
presentation - "MICROSOFT CORP" and "Microsoft Corporation", "Chairman & Chief Executive Officer"
and "Chairman and Chief Executive Officer". Reporting those as conflicts would bury the real ones,
so every comparison first normalises what is *known* to be spelling, and flags only what survives.

The executive comparison works on **people and core roles**, not on title strings:

* A person is keyed by surname and first initial (``Timothy D. Cook`` = ``Tim Cook``, ``Katherine L.
  Adams`` = ``Kate Adams``): nicknames are the commonest legitimate difference between a filing and
  a data vendor, and surname-plus-initial separates people within one company's officer list.
* The core roles are CEO, CFO, COO, President and Chair. A **unit** CEO ("Chief Executive Officer,
  Microsoft Commercial Business") is not the company's CEO and holds no core role.
* Two sources conflict on a role only when *both* name a holder and the holders differ. A source
  that does not list the role says nothing about it (Apple's proxy lists four officers' biographies
  and no CEO), so silence is not disagreement.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Final

from tools.profile_models import Address, Conflict, ConflictValue, Executive, Origin

__all__ = [
    "address_conflict",
    "company_names_agree",
    "core_name_tokens",
    "executive_conflicts",
    "person_key",
    "roles_of",
    "same_exchange",
]

_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        "inc",
        "incorporated",
        "corp",
        "corporation",
        "co",
        "company",
        "ltd",
        "limited",
        "plc",
        "the",
        "llc",
    }
)
_NAME_SUFFIX: Final[frozenset[str]] = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md"})
CORE_ROLES: Final[tuple[str, ...]] = ("CEO", "CFO", "COO", "PRESIDENT", "CHAIR")
_HIGH: Final[frozenset[str]] = frozenset({"CEO", "CFO"})
_UNIT_TAIL = re.compile(r"^\s*(?:,|-|of|for|\()\s*(?!and\b|director\b|member\b|board\b)\w")


def _tokens(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", value.lower().replace("&", " and "))


def core_name_tokens(name: str) -> list[str]:
    """A company name's distinctive words: lower-cased, punctuation and corporate suffixes gone."""
    return [t for t in _tokens(name) if t not in _SUFFIXES]


def company_names_agree(a: str, b: str) -> bool:
    """True when two company names differ only in case, punctuation and corporate suffix."""
    return core_name_tokens(a) == core_name_tokens(b) and bool(core_name_tokens(a))


def same_exchange(a: str, b: str) -> bool:
    """True when two exchange labels name the same market (case and a trailing tier aside)."""
    first, second = _tokens(a), _tokens(b)
    return bool(first and second) and (first[0] == second[0])


# ================================================================================== people
_NICKNAMES: Final[dict[str, str]] = {
    "bob": "robert",
    "rob": "robert",
    "bobby": "robert",
    "bill": "william",
    "billy": "william",
    "will": "william",
    "dick": "richard",
    "rick": "richard",
    "rich": "richard",
    "jack": "john",
    "chuck": "charles",
    "ted": "edward",
    "ned": "edward",
    "peggy": "margaret",
    "betty": "elizabeth",
    "liz": "elizabeth",
    "beth": "elizabeth",
    "hank": "henry",
    "sandy": "alexander",
}


def person_key(name: str) -> tuple[str, str]:
    """``(surname, first initial)`` of a person's name, lower-cased, nicknames resolved.

    The initial is taken after mapping the common nicknames whose initial differs from the given
    name's (Bob/Robert, Bill/William ...); nicknames that keep the initial (Tim/Timothy,
    Kate/Katherine) need no help. The map is small and deliberately so: a wrong merge hides a real
    second person, a missed one raises a flag a reader can dismiss.
    """
    parts = [t for t in _tokens(name.replace("-", " ")) if t not in _NAME_SUFFIX]
    if len(parts) < 2:
        return (parts[0] if parts else "", "")
    first = _NICKNAMES.get(parts[0], parts[0])
    return (parts[-1], first[0])


def roles_of(title: str) -> frozenset[str]:
    """The core roles a title states for the *company* (see the module docstring)."""
    lowered = " ".join(title.lower().replace("&", " and ").split())
    roles: set[str] = set()
    for match in re.finditer(r"chief executive officer|\bceo\b", lowered):
        if not _UNIT_TAIL.match(lowered[match.end() :]):
            roles.add("CEO")
    if re.search(r"chief financial officer|\bcfo\b", lowered):
        roles.add("CFO")
    if re.search(r"chief operating officer|\bcoo\b", lowered):
        roles.add("COO")
    if re.search(r"(?<!vice )(?<!vice-)\bpresident\b", lowered):
        roles.add("PRESIDENT")
    if re.search(r"(?<!vice )(?<!vice-)\bchair(?:man|woman|person)?\b", lowered):
        roles.add("CHAIR")
    return frozenset(roles)


def _describe(person: Executive) -> str:
    return f"{person.name} - {person.title}"


def executive_conflicts(executives: Sequence[Executive]) -> list[Conflict]:
    """Core-role disagreements and officers one source lists and another omits."""
    by_source: dict[str, list[Executive]] = defaultdict(list)
    for person in executives:
        by_source[person.origin.source].append(person)
    conflicts = _role_conflicts(by_source)
    conflicts.extend(_membership_conflicts(by_source))
    return conflicts


def _holders(people: list[Executive], role: str) -> dict[tuple[str, str], Executive]:
    return {person_key(p.name): p for p in people if role in roles_of(p.title)}


def _role_conflicts(by_source: dict[str, list[Executive]]) -> list[Conflict]:
    conflicts: list[Conflict] = []
    sources = sorted(by_source)
    for role in CORE_ROLES:
        held = {s: _holders(by_source[s], role) for s in sources}
        named = [s for s in sources if held[s]]
        if len({frozenset(held[s]) for s in named}) <= 1:  # nobody, one source, or all agree
            continue
        values = tuple(
            ConflictValue(
                value="; ".join(_describe(p) for p in held[s].values()), origin=_origin(held[s])
            )
            for s in named
        )
        conflicts.append(
            Conflict(
                field=f"executive:{role}",
                kind="executive_role",
                severity="high" if role in _HIGH else "medium",
                values=values,
                explanation=(
                    f"Sources name different holders of the {role} role. The sources are dated "
                    "differently - compare their as_of - and the later one may reflect a change; "
                    "neither is preferred here."
                ),
            )
        )
    return conflicts


def _origin(people: dict[tuple[str, str], Executive]) -> Origin:
    return next(iter(people.values())).origin


def _membership_conflicts(by_source: dict[str, list[Executive]]) -> list[Conflict]:
    vendor = by_source.get("fmp", [])
    if not vendor:
        return []
    vendor_keys = {person_key(p.name) for p in vendor}
    conflicts: list[Conflict] = []
    for source in sorted(s for s in by_source if s != "fmp"):
        for person in by_source[source]:
            if person_key(person.name) in vendor_keys:
                continue
            conflicts.append(
                Conflict(
                    field=f"executive:{person.name}",
                    kind="executive_membership",
                    severity="low",
                    values=(
                        ConflictValue(value=_describe(person), origin=person.origin),
                        ConflictValue(
                            value=f"not among the {len(vendor)} people FMP lists",
                            origin=vendor[0].origin,
                        ),
                    ),
                    explanation=(
                        "An officer in the company's own filing is absent from the vendor list; "
                        "the vendor list may be stale or incomplete."
                    ),
                )
            )
    return conflicts


# ================================================================================= address
def _norm(value: str | None) -> str:
    return " ".join(_tokens(value or ""))


def address_conflict(sec: Address, fmp: Address) -> bool:
    """True when two addresses place the company in different cities or states."""
    if sec.city and fmp.city and _norm(sec.city) != _norm(fmp.city):
        return True
    return bool(sec.state and fmp.state and _norm(sec.state) != _norm(fmp.state))
