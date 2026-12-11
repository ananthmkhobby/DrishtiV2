"""The town: cross streets, places and the ways between them. One definition drives the 3D street, the jobs and the directions."""
import json
import math

from app.jobs import templates
from app.services import friends_cast, town


def test_every_place_is_on_a_real_street_inside_the_town_and_names_are_unique():
    assert len({p.id for p in town.PLACES}) == len(town.PLACES) and len({p.name for p in town.PLACES}) == len(town.PLACES)
    for p in town.PLACES:
        assert p.street in town.CROSS_BY_ID and p.side in ("west", "east")
        assert town.NORTH_END + 8 < p.z < town.SOUTH_END - 4 and abs(p.z) > town.LANE_HALF_WIDTH + 8  # off the lane, clear of the corners
    assert len({(p.street, p.side, p.z) for p in town.PLACES}) == len(town.PLACES)  # no two buildings on the same spot


def test_cross_streets_do_not_run_through_a_friends_place_or_a_street_gantry():
    gantries = [friends_cast.STREETS[1][1], friends_cast.STREETS[2][1]]
    gantry_x = [town.world_x(g - 0.5) for g in gantries]
    for c in town.CROSS_STREETS:
        for f in friends_cast.CAST:
            assert abs(c.x - town.world_x(f.x)) >= 6.0, (c.name, f.name)  # the friend's stall is about 5 wide and the road 7
        for g in gantry_x:
            assert abs(c.x - g) >= 5.0, (c.name, g)
    xs = sorted(c.x for c in town.CROSS_STREETS)
    assert all(b - a >= 10 for a, b in zip(xs, xs[1:])) and 0 < xs[0] and xs[-1] < town.world_x(friends_cast.STREET_X_MAX)


def test_every_kind_of_job_has_somewhere_to_start_and_somewhere_to_go():
    for t in templates.TEMPLATES:
        assert [p for p in town.PLACES if p.kind in t.pickup_kinds], t.key
        assert any(k == "friend" or [p for p in town.PLACES if p.kind == k] for k in t.drop_kinds), t.key
        assert t.items and t.topics


def test_a_route_stays_on_the_streets_and_starts_and_ends_at_the_doors():
    ids = [p.id for p in town.PLACES] + ["friend:kavya", "friend:pooja"]
    for a in ids:
        for b in ids:
            if a == b:
                continue
            pts = town.route(a, b)
            assert pts[0] == town.door(a) and pts[-1] == town.door(b)
            assert all(abs(x1 - x0) + abs(z1 - z0) > 0.01 for (x0, z0), (x1, z1) in zip(pts, pts[1:]))  # no zero-length steps
            for (x0, z0), (x1, z1) in zip(pts, pts[1:]):
                assert x0 == x1 or z0 == z1 or "friend:" in a + b, (a, b, pts)  # a straight run along a street, except the last step to a friend's door


def test_a_route_to_another_street_goes_out_to_the_lane_and_along_it():
    pts = town.route("ganesh-sweets", "hari-home")  # the same street, north to south: straight through the junction
    assert [p[0] for p in pts] == [town.CROSS_BY_ID["temple"].x] * 2
    pts = town.route("ganesh-sweets", "kiran-home")
    assert pts[1] == (town.CROSS_BY_ID["temple"].x, 0.0) and pts[2] == (town.CROSS_BY_ID["playground"].x, 0.0) and len(pts) == 4


def test_the_corner_where_something_can_happen_is_on_the_way():
    mid = town.midway("ganesh-sweets", "kiran-home")
    assert mid["z"] == 0.0 and "Temple Street" in mid["name"] and mid["x"] == town.CROSS_BY_ID["temple"].x
    same = town.midway("temple-flowers", "ganesh-sweets")  # two shops on the same side of one street
    assert same["x"] == town.CROSS_BY_ID["temple"].x and town.door("temple-flowers")[1] < same["z"] < town.door("ganesh-sweets")[1] or same["z"] < 0


def test_the_town_payload_is_plain_data_that_never_changes():
    p = town.payload()
    assert json.loads(json.dumps(p)) == p and town.payload() is p
    assert [s["id"] for s in p["streets"]] == [c.id for c in town.CROSS_STREETS] and len(p["places"]) == len(town.PLACES)
    assert all(set(pl) >= {"id", "name", "kind", "emoji", "street", "street_name", "x", "z", "side"} for pl in p["places"])


def test_a_friends_place_can_be_a_door_too():
    x, z = town.door("friend:kavya")
    assert math.isclose(x, town.world_x(friends_cast.BY_ID["kavya"].x)) and abs(z) < town.LANE_HALF_WIDTH
    assert town.view("friend:kavya")["kind"] == "friend" and "Kavya" in town.view("friend:kavya")["name"]


def test_a_footbridge_joins_two_streets_over_the_lake_and_clears_every_building():
    p = town.payload()
    assert len(p["bridges"]) == 1
    b = p["bridges"][0]
    xs = {s["x"] for s in p["streets"]}
    assert b["x0"] in xs and b["x1"] in xs and b["x0"] < b["x1"]  # it starts and ends on a cross street
    assert p["bounds"]["north"] < b["z"] - b["half"] and b["z"] + b["half"] < -57  # on the water, north of the viaduct's platforms (z -50 to -47)
    for pl in p["places"]:  # a building is 5 deep along its street, so none may stand on the deck
        assert abs(pl["z"] - b["z"]) > 8
