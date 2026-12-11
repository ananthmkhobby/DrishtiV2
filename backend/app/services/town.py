"""
The town: one definition that the server, the routes and the 3D street are all built from.

Neighbourhood Lane runs east-west (x grows to the east). Shops line its north side (z is negative) and houses its south side. Six cross
streets run north and south through it, each with shops and homes along both sides. Add a street or a place here and the street is
drawn, the places can be picked up from and delivered to, and the directions know the way. Nothing else needs to change.

Coordinates: "u" is the position along the lane in street units (0 to 280, the same units the friends use); world x = X0 + SCALE * u;
z is the distance across: the lane's own pavement and road are |z| <= 7, side streets continue to NORTH_END and SOUTH_END.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from app.services import friends_cast

X0, SCALE = 8.0, 1.05
NORTH_END, SOUTH_END = -66.0, 46.0  # how far the cross streets run
LANE_HALF_WIDTH = 7.0  # the lane is walkable for |z| <= this
CROSS_HALF_WIDTH = 3.2  # a cross street is walkable for |x - its centre| <= this
PLACE_OFFSET = 9.5  # a building's centre is this far east or west of its street's centre line


def world_x(u: float) -> float:
    return X0 + SCALE * u


@dataclass(frozen=True)
class CrossStreet:
    id: str
    name: str
    u: float  # where it crosses the lane, in street units

    @property
    def x(self) -> float:
        return world_x(self.u)


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    kind: str  # sweets | cafe | florist | pharmacy | grocery | dairy | home | ... (see KINDS)
    emoji: str
    street: str  # a CrossStreet id, or "lane" for the friends' places on the lane itself
    side: str  # "west" | "east" | "lane"
    z: float  # depth along its street: negative is north (the shops' side), positive is south


CROSS_STREETS: tuple[CrossStreet, ...] = (
    CrossStreet("temple", "Temple Street", 37),
    CrossStreet("mango", "Mango Lane", 78),
    CrossStreet("garden", "Garden Road", 94),
    CrossStreet("lakeview", "Lake View Road", 135),
    CrossStreet("library", "Library Road", 185),
    CrossStreet("playground", "Playground Road", 237),
)
CROSS_BY_ID = {c.id: c for c in CROSS_STREETS}


@dataclass(frozen=True)
class Bridge:
    """A footbridge across the lake that joins two cross streets near their north ends. People can walk it and a cycle or an auto may cross slowly."""
    id: str
    name: str
    kn: str  # the name in Kannada, for the board (needs a native reader's check)
    start: str  # a CrossStreet id
    end: str  # another CrossStreet id
    z: float  # the middle of the deck: negative is north
    half: float  # half the width of the deck


BRIDGES: tuple[Bridge, ...] = (Bridge("kere", "Lake Bridge", "ಕೆರೆ ಸೇತುವೆ", "lakeview", "library", -61.0, 2.0),)

PLACES: tuple[Place, ...] = (
    Place("ganesh-sweets", "Sri Ganesh Sweets", "sweets", "\U0001f36c", "temple", "west", -30),
    Place("temple-flowers", "Temple Flowers", "florist", "\U0001f33a", "temple", "east", -46),
    Place("rao-medicals", "Rao Medicals", "pharmacy", "\U0001f48a", "temple", "east", 20),
    Place("hari-home", "Hari's Home", "home", "\U0001f3e0", "temple", "west", 34),
    Place("mango-mart", "Mango Mart", "grocery", "\U0001f96d", "mango", "east", -28),
    Place("fresh-dairy", "Fresh Dairy", "dairy", "\U0001f95b", "mango", "west", -44),
    Place("anwar-tailors", "Anwar Tailors", "tailor", "\U0001f9f5", "mango", "west", 18),
    Place("meena-home", "Meena's Home", "home", "\U0001f3e1", "mango", "east", 32),
    Place("green-thumb", "Green Thumb Nursery", "nursery", "\U0001f331", "garden", "west", -30),
    Place("garden-cafe", "Garden Cafe", "cafe", "☕", "garden", "east", -46),
    Place("nair-clinic", "Dr. Nair's Clinic", "clinic", "\U0001fa7a", "garden", "west", 20),
    Place("sunita-home", "Sunita's Home", "home", "\U0001f3e0", "garden", "east", 34),
    Place("fish-corner", "Lakeside Fish Corner", "fish", "\U0001f41f", "lakeview", "east", -30),
    Place("boathouse-cafe", "Boat House Cafe", "cafe", "\U0001f35c", "lakeview", "west", -46),
    Place("ice-cream", "Ice Cream Parlour", "icecream", "\U0001f366", "lakeview", "east", 20),
    Place("joseph-home", "Joseph's Home", "home", "\U0001f3e1", "lakeview", "west", 34),
    Place("page-turner", "Page Turner Books", "books", "\U0001f4da", "library", "west", -30),
    Place("pen-paper", "Pen & Paper", "stationery", "✏️", "library", "east", -46),
    Place("town-library", "Town Library", "library", "\U0001f4d6", "library", "east", 20),
    Place("aisha-home", "Aisha's Home", "home", "\U0001f3e0", "library", "west", 34),
    Place("sports-corner", "Sports Corner", "sports", "\U0001f3cf", "playground", "east", -30),
    Place("juice-bar", "Juice Bar", "juice", "\U0001f9c3", "playground", "west", -46),
    Place("school-office", "School Office", "school", "\U0001f3eb", "playground", "west", 20),
    Place("kiran-home", "Kiran's Home", "home", "\U0001f3e1", "playground", "east", 34),
)
BY_ID = {p.id: p for p in PLACES}
KINDS = frozenset(p.kind for p in PLACES)


# ─── where things are in the world ──────────────────────────────────────────

def door(place_id: str) -> tuple[float, float]:
    """(x, z) of the spot a child stands on to use a place: the middle of its street, level with it. A friend's door is in front of them on the lane."""
    if place_id.startswith("friend:"):
        f = friends_cast.BY_ID[place_id.split(":", 1)[1]]
        return world_x(f.x), -4.6
    p = BY_ID[place_id]
    return CROSS_BY_ID[p.street].x, p.z


def view(place_id: str) -> dict:
    """What the browser needs to know about a place."""
    x, z = door(place_id)
    if place_id.startswith("friend:"):
        f = friends_cast.BY_ID[place_id.split(":", 1)[1]]
        return {"id": place_id, "name": f"{f.name}, {f.place.lower()}", "kind": "friend", "emoji": f.emoji, "street": "lane", "street_name": friends_cast.STREETS[friends_cast.street_index(f.x)][0], "x": x, "z": z}
    p = BY_ID[place_id]
    return {"id": p.id, "name": p.name, "kind": p.kind, "emoji": p.emoji, "street": p.street, "street_name": CROSS_BY_ID[p.street].name, "x": x, "z": z}


@lru_cache(maxsize=1)
def payload() -> dict:
    """The whole town, for the 3D street to build from: cross streets and the places along them. It never changes while the server runs, so it is built once."""
    return {
        "bounds": {"north": NORTH_END, "south": SOUTH_END, "lane_half_width": LANE_HALF_WIDTH, "cross_half_width": CROSS_HALF_WIDTH, "place_offset": PLACE_OFFSET},
        "streets": [{"id": c.id, "name": c.name, "x": round(c.x, 2)} for c in CROSS_STREETS],
        "places": [{**view(p.id), "side": p.side} for p in PLACES],
        "bridges": [{"id": b.id, "name": b.name, "kn": b.kn, "x0": round(CROSS_BY_ID[b.start].x, 2), "x1": round(CROSS_BY_ID[b.end].x, 2), "z": b.z, "half": b.half} for b in BRIDGES],
    }


# ─── the way from one place to another ──────────────────────────────────────

def route(a: str, b: str) -> list[tuple[float, float]]:
    """Waypoints from the door of a to the door of b: out to the lane, along it, and into the other street. Streets only: no cutting across buildings."""
    (ax, az), (bx, bz) = door(a), door(b)
    ca = None if a.startswith("friend:") else BY_ID[a].street
    cb = None if b.startswith("friend:") else BY_ID[b].street
    pts: list[tuple[float, float]] = [(ax, az)]
    if ca is not None and ca == cb:  # the same street: straight along it
        pts.append((bx, bz))
        return pts
    if ca is not None:
        pts.append((CROSS_BY_ID[ca].x, 0.0))
    if cb is not None:
        pts.append((CROSS_BY_ID[cb].x, 0.0))
    pts.append((bx, bz))
    out: list[tuple[float, float]] = []
    for p in pts:
        if not out or abs(out[-1][0] - p[0]) + abs(out[-1][1] - p[1]) > 0.01:
            out.append(p)
    return out


def midway(a: str, b: str) -> dict:
    """A point on the way from a to b where something can happen: the first street junction on the route, else the middle of the walk."""
    pts = route(a, b)
    for x, z in pts[1:-1]:
        if abs(z) < 0.01:  # a junction on the lane
            street = next((c for c in CROSS_STREETS if abs(c.x - x) < 0.01), None)
            if street is not None:
                return {"x": x, "z": 0.0, "name": f"the corner of {street.name}"}
    (x0, z0), (x1, z1) = pts[0], pts[-1]
    return {"x": round((x0 + x1) / 2, 2), "z": round((z0 + z1) / 2, 2), "name": "the street"}
