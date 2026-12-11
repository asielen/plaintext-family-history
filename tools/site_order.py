"""The order `fha site` writes record pages in: the home person's closest
family first (TOOLING §12, "Closest family first").

Why it matters to the owner: on an archive that takes a long time to build,
the pages he is most likely to open first (his own, his parents', his
children's) are written in the first minutes, not hours in. The order never
changes a page; the finished folder is the same as one built in ID order.

Pure functions only: the builder (`site.py`) reads the family ties and the
names on each record out of the index and hands them in.
"""
from __future__ import annotations

from collections import deque
from typing import Iterable, Mapping

# A record tied to no one the home person is connected to goes last.
UNREACHED = float('inf')


def family_steps(home: str, neighbours: Mapping[str, Iterable[str]]) -> dict[str, int]:
    """How many family steps each person is from `home` (a parent, a child
    or a spouse is one step), by walking the ties outward. `neighbours[p]`
    names the people one step from `p`; a tie need not be listed from both
    ends. A person the walk never reaches is left out. With no `home` (empty
    or unknown), nobody is reached."""
    if not home:
        return {}
    both: dict[str, set[str]] = {}
    for person, others in neighbours.items():
        for other in others:
            if other == person:
                continue
            both.setdefault(person, set()).add(other)
            both.setdefault(other, set()).add(person)
    if home not in both:
        return {home: 0}
    steps = {home: 0}
    queue = deque([home])
    while queue:
        person = queue.popleft()
        for other in both.get(person, ()):
            if other not in steps:
                steps[other] = steps[person] + 1
                queue.append(other)
    return steps


def closest_first(ids: Iterable[str], steps: Mapping[str, int],
                  names: Mapping[str, Iterable[str]] | None = None) -> list[str]:
    """`ids` in the order to write their pages: by the fewest family steps
    to the home person, then by ID. A person's own steps decide their page;
    a source, place or event (`names` maps its ID to the people it names)
    takes the steps of the closest person it names. One tied to no one
    reached goes last, by ID. With no steps at all (no home person) this is
    plain ID order."""
    def distance(rid: str) -> float:
        people = (rid,) if names is None else names.get(rid, ())
        return min((steps[p] for p in people if p in steps), default=UNREACHED)

    return sorted(ids, key=lambda rid: (distance(rid), rid))
