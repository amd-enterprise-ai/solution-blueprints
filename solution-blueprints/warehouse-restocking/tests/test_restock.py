# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import socket
import threading
import time

import numpy as np
import pytest
from restock.config import SimConfig, load_config
from restock.motion import tool_down
from restock.orchestration import OrderRejected, RequestError, plan_restock
from restock.orchestration.orchestrator import Request
from restock.server import SimServer
from restock.sim import SimRuntime


@pytest.fixture(scope="module")
def rt():
    runtime = SimRuntime(SimConfig())
    yield runtime
    runtime.close()


def grid_config() -> SimConfig:
    """Flat 3 x 4 trays (12 fruits per shelf): fast physics for the order-flow tests."""
    from restock.config import grid_stations

    cfg = SimConfig()
    cfg.scene.stations = grid_stations()
    return cfg


def wait_for(rt, events, rid, timeout=200):
    return rt.run_until(
        lambda: any(e.get("request_id") == rid and e["type"] in ("completed", "failed") for e in events), timeout
    )


def test_plan_interleaves_and_ends_with_release():
    steps = plan_restock(Request("r", {"orange": 2, "apple": 1, "pear": 1}), station_items=["apple", "orange"])
    names = [s.skill for s in steps]
    assert names[0] == "wait_for_box" and names[-1] == "release_box"
    picks = [s.args["item_type"] for s in steps if s.skill == "pick"]
    assert picks == ["orange", "apple", "orange"]  # pear belongs to the other station


def test_unit_in_work_keeps_its_stock_until_its_pick_claims_a_fruit():
    req = Request("r", {"apple": 1}, will_ship={"apple": 1}, status="running", in_progress={0: "apple"})
    assert req.outstanding() == {"apple": 1}  # waiting for a crate check or a plan: no fruit claimed yet
    assert req.outstanding(claimed={0}) == {}  # the claimed fruit is out of World.available


def test_turn_on_the_spot_rotates_the_tool(rt):
    from restock.motion.planner import _rot_angle, plan_smooth

    robot = rt.world.stations[0].robot
    q0 = np.asarray(rt.world.stations[0].home_q, float)
    start = robot.fk(q0)
    turned = start.mat @ np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])  # 90 degrees about tool z
    traj = plan_smooth(robot, q0, [(start.pos, turned)], 0.3)
    end = robot.fk(traj.q[-1])
    assert _rot_angle(end.mat, turned) < 0.01 and np.linalg.norm(end.pos - start.pos) < 0.002
    assert traj.duration > 0.5  # the turn takes time, not one tick


def test_ik_reaches_every_fruit_and_the_box(rt):
    """Every fruit in every crate has a wall-clear grasp that the arm can reach (grasp and above it)."""
    from restock.skills.manipulation import grasp_frame, wall_clearance

    w = rt.world
    yaws = np.radians(np.arange(-75, 91, 15))
    for s in w.stations:
        for t in s.items:
            for n in w.items_in_tray(t):
                ok = False
                for y in yaws:
                    if wall_clearance(w, n, y) < 0:
                        continue
                    R, up = grasp_frame(w, n, y)
                    p = w.item_pos(n)
                    errs = [s.robot.solve_ik(p + up * dz, R, s.home_q)[1] for dz in (-0.004, 0.14)]
                    ok = ok or max(errs) < 1e-3
                assert ok, n
        for dx in (-0.08, 0.08):
            for dy in (-0.12, 0.12):
                _, err = s.robot.solve_ik(np.array([0.58 + dx, s.y + dy, 0.2]), tool_down(), s.home_q)
                assert err < 1e-3


@pytest.mark.parametrize("items", [{"potato": 1}, {"apple": -1}, {"apple": 1.5}, {}, {"apple": 0}, {"apple": 99}, "x"])
def test_bad_orders_rejected(rt, items):
    with pytest.raises(RequestError):
        rt.orch.submit(items)


def test_order_end_to_end():
    events = []
    rt = SimRuntime(SimConfig(), on_event=events.append)
    rt.orch.submit({"orange": 2, "apple": 1}, request_id="T-1")
    assert wait_for(rt, events, "T-1")
    types = [e["type"] for e in events if e.get("request_id") == "T-1"]
    assert types[0] == "accepted" and types[-1] == "completed"
    assert types.count("item_packed") == 3
    done = next(e for e in events if e["type"] == "completed")
    assert done["status"] == "complete" and "shortage" not in done
    assert done["contents"] == {"orange": 2, "apple": 1}
    assert done["stock"]["orange"]["on_shelf"] == 34 and done["stock"]["apple"]["on_shelf"] == 35
    assert done["stock"]["kiwi"]["on_shelf"] == 36  # station 2 was not visited
    # delivered items leave the scene: hidden, no collisions, not on the floor
    w = rt.world
    assert len(w.removed) == 3 and not w.lost_items()
    for n in w.removed:
        assert all(w.model.geom_contype[g] == 0 for g in w._item_geoms[n])
    # a supplier delivery (refill) puts items back into the crates
    assert w.refill() == {"orange": 2, "apple": 1}
    assert rt.run_until(lambda: False, 2.0) is False
    assert w.stock()["orange"]["on_shelf"] == 36 and not w.removed and not w.lost_items()


def test_last_station_holds_the_box_until_its_qa_is_done():
    import concurrent.futures

    events, calls = [], []
    rt = SimRuntime(grid_config(), on_event=events.append)
    qa: concurrent.futures.Future = concurrent.futures.Future()

    def inspect(box, request_id, packed):
        calls.append((request_id, packed))
        return qa

    for ctx in rt.contexts:
        ctx.inspect_box = inspect
    rt.orch.submit({"apple": 1}, request_id="QA-1")
    assert rt.run_until(lambda: bool(calls), 200)
    assert rt.run_until(lambda: False, 2.0) is False
    assert not any(e["type"] in ("box_released", "dispatched") for e in events)  # still at the station
    qa.set_result(None)
    assert wait_for(rt, events, "QA-1")
    assert calls == [("QA-1", {"apple": 1})]
    rt.close()


def test_two_stations_pack_one_box_and_work_in_parallel():
    events = []
    rt = SimRuntime(SimConfig(), on_event=events.append)
    rt.orch.submit({"apple": 1, "pear": 1}, request_id="X-1")  # both stations
    rt.orch.submit({"orange": 1}, request_id="X-2")  # station 1 only
    rt.orch.submit({"kiwi": 1}, request_id="X-3")  # station 2 only
    assert rt.run_until(lambda: sum(e["type"] == "completed" for e in events) == 3, 400)
    done = {e["request_id"]: e for e in events if e["type"] == "completed"}
    assert done["X-1"]["contents"] == {"apple": 1, "pear": 1} and done["X-1"]["status"] == "complete"
    assert done["X-2"]["contents"] == {"orange": 1} and done["X-3"]["contents"] == {"kiwi": 1}
    arrivals = [(e["request_id"], e["station"]) for e in events if e["type"] == "box_arrived"]
    assert ("X-1", "station_1") in arrivals and ("X-1", "station_2") in arrivals
    assert ("X-2", "station_2") not in arrivals and ("X-3", "station_1") not in arrivals  # boxes skip other stations
    # a box is dispatched once, after its last station (box QA photographs it then)
    dispatched = [e for e in events if e["type"] == "dispatched" and e["request_id"] == "X-1"]
    assert len(dispatched) == 1 and dispatched[0]["packed"] == {"apple": 1, "pear": 1}
    # both arms were busy at the same time at least once (X-2 at station 1 while X-1 at station 2)
    t = {
        (e["request_id"], e["station"], e["type"]): e["sim_time"]
        for e in events
        if e["type"] in ("box_arrived", "box_released")
    }
    s1 = (t[("X-2", "station_1", "box_arrived")], t[("X-2", "station_1", "box_released")])
    s2 = (t[("X-1", "station_2", "box_arrived")], t[("X-1", "station_2", "box_released")])
    assert max(s1[0], s2[0]) < min(s1[1], s2[1])


def test_partial_shipment_and_rejection():
    events = []
    rt = SimRuntime(SimConfig(), on_event=events.append)
    w = rt.world
    for n in w.handles.item_bodies["apple"][2:]:
        w._remove(n)  # 2 apples left on the shelf
    a = rt.orch.submit({"apple": 1}, request_id="P-1")
    b = rt.orch.submit({"apple": 3, "orange": 1}, request_id="P-2")  # only 1 apple left for it
    assert a.shortage == {} and b.will_ship == {"apple": 1, "orange": 1} and b.shortage == {"apple": 2}
    with pytest.raises(OrderRejected) as e:
        rt.orch.submit({"apple": 1}, request_id="P-3")  # nothing left: rejected, no box
    assert e.value.payload["reason"] == "out_of_stock"
    with pytest.raises(OrderRejected):
        rt.orch.submit({"apple": 1, "orange": 1}, request_id="P-4", allow_partial=False)
    assert wait_for(rt, events, "P-2", timeout=300)
    done = [e for e in events if e["type"] == "completed"]
    assert [d["status"] for d in done] == ["complete", "partial"]
    assert done[1]["contents"] == {"apple": 1, "orange": 1} and done[1]["shortage"] == {"apple": 2}
    assert w.stock()["apple"]["on_shelf"] == 0


def test_item_missing_during_picking_ships_partial():
    events = []
    rt = SimRuntime(SimConfig(), on_event=events.append)
    w = rt.world
    for n in w.handles.item_bodies["apple"][2:]:
        w._remove(n)
    rt.orch.submit({"apple": 2}, request_id="M-1")
    assert rt.run_until(lambda: any(e["type"] == "item_packed" for e in events), 60)
    # wait until the robot has chosen (planned) the second apple; it disappears before the gripper reaches it
    assert rt.run_until(lambda: bool(w.reserved), 60)
    target = next(iter(w.reserved))
    w._remove(target)
    assert wait_for(rt, events, "M-1")
    assert any(e["type"] == "item_short" for e in events)
    done = next(e for e in events if e["type"] == "completed")
    assert done["status"] == "partial" and done["contents"] == {"apple": 1} and done["shortage"] == {"apple": 1}


@pytest.mark.parametrize("name", ["default.toml", "demo.toml"])
def test_shipped_configs_load_and_build(name):
    from pathlib import Path

    cfg = load_config(Path(__file__).resolve().parents[1] / "configs" / name)
    rt = SimRuntime(cfg)
    assert [s.name for s in rt.world.stations] == ["station_1", "station_2"]
    assert rt.world.station_of == {"apple": 0, "orange": 0, "kiwi": 1, "pear": 1}


def test_config_override(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(
        'port = 6001\n[scene.conveyor]\nspeed = 0.3\n[[scene.items]]\nname="apple"\nradius=0.03\nmass=0.1\nrgba=[1,0,0,1]\n'
    )
    cfg = load_config(p)
    assert cfg.port == 6001 and cfg.scene.conveyor.speed == 0.3 and cfg.scene.items[0].radius == 0.03


def test_start_state_from_the_seed(tmp_path):
    from restock.world import World

    def on_shelf(start, seed, fill=None):
        cfg = SimConfig()
        cfg.scene.start, cfg.scene.seed = start, seed
        if fill is not None:
            cfg.scene.stations[0].trays[0].fill = fill
        w = World(cfg)
        return w, {t: v["on_shelf"] for t, v in w.stock().items()}

    w, full = on_shelf("full", None)
    assert w.seed is None and set(full.values()) == {36} and not w.removed
    w1, a = on_shelf("random", 5)
    w2, b = on_shelf("random", 5)
    assert a == b and w1.removed == w2.removed  # the same seed, the same start
    assert on_shelf("random", 6)[1] != a
    apples = list(w1.handles.item_bodies["apple"])
    gone = sorted(n for n in w1.removed if n in apples)
    assert gone and gone != sorted(apples[len(apples) - len(gone) :])  # gaps anywhere, not the last rows
    _, low = on_shelf("low", 5)
    assert all(2 <= n <= 11 for n in low.values())
    _, fixed = on_shelf("low", 5, fill=20)  # a tray's own fill wins
    assert fixed["apple"] == 20
    assert on_shelf("full", -1)[0].seed >= 0  # -1 draws a seed and keeps it for the log
    p = tmp_path / "c.toml"
    p.write_text('[scene]\nstart = "low"\nseed = 3\n')
    assert (load_config(p).scene.start, load_config(p).scene.seed) == ("low", 3)
    with pytest.raises(ValueError, match="scene.start"):
        on_shelf("half", None)


def test_bruised_fruit_and_refill():
    from restock.world import World

    def bruised(w):
        return {t: sum(w.item_type[n] == t for n in w.bruised) for t in w.items}

    w = World(SimConfig())
    counts = bruised(w)
    assert counts == bruised(World(SimConfig()))  # the same seed, the same fruit
    assert 4 <= sum(counts.values()) <= 24 and len(set(counts.values())) > 1  # 3 per crate on average, by chance
    typ = max(counts, key=lambda t: counts[t])
    bad = {n for n in w.bruised if w.item_type[n] == typ}
    w.rejected |= bad
    assert len(w.available(typ)) == 36 - len(bad) and w.stock()[typ]["rejected"] == len(bad)
    assert w.refill(typ) == {typ: len(bad)}  # the delivery takes the bruised fruit away and fills up
    assert not w.rejected and w.stock()[typ]["available"] == 36
    assert all(w.bruise_visible(n) for n in w.bruised if n not in w.removed)  # the patches face the cameras
    import mujoco

    upside_down = sorted(n for n in w.items_in_tray("apple") if n not in w.bruised)[0]
    q = w.item_qadr[upside_down]
    w.data.qpos[q + 3 : q + 7] = [0, 1, 0, 0]
    mujoco.mj_forward(w.model, w.data)
    w.set_bruised(upside_down, True)
    mujoco.mj_forward(w.model, w.data)
    assert w.bruise_visible(upside_down)  # the patches go on the side that faces up as the fruit lies
    cfg = SimConfig()
    cfg.scene.bruised_per_crate = 0
    assert not World(cfg).bruised


def test_crate_check_keeps_bruised_fruit_out_of_the_box():
    import concurrent.futures

    from restock.skills.manipulation import _none_left

    cfg = SimConfig()
    cfg.scene.bruised_per_crate = 30  # 6 good apples left
    events = []
    rt = SimRuntime(cfg, on_event=events.append)
    calls = []

    def inspect(typ):  # a perfect vision check
        calls.append(typ)
        fut: concurrent.futures.Future = concurrent.futures.Future()
        fut.set_result({n for n in rt.world.bruised if rt.world.item_type[n] == typ})
        return fut

    for ctx in rt.contexts:
        ctx.inspect_crate = inspect
    rt.orch.submit({"apple": 2}, request_id="Q-1")
    assert wait_for(rt, events, "Q-1", timeout=300)
    done = next(e for e in events if e["type"] == "completed")
    assert done["contents"] == {"apple": 2}
    w = rt.world
    shipped = {n for n in w.removed if w.item_type[n] == "apple"}
    assert len(shipped) == 2 and not shipped & w.bruised
    assert calls == ["apple"]  # the second pick reused the check
    w.rejected |= {n for n in w.items_in_tray("apple")}
    assert _none_left(w, "apple") == "no good apple left: the rest is bruised"
    rt.close()


def test_pick_config_is_per_station(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(
        '[[scene.stations]]\nname = "s1"\ny = -1.0\n'
        'trays = [{ item = "apple", center = [0.10, -0.55], layout = "pile" }]\n'
        'robot = { kind = "ur5e_2f85", pick = { mode = "planned", predict_k = 6 } }\n'
        '[[scene.stations]]\nname = "s2"\ny = 1.0\n'
        'trays = [{ item = "kiwi", center = [0.10, -0.55], layout = "pile" }]\n'
    )
    s1, s2 = load_config(p).scene.stations
    assert (s1.robot.pick.mode, s1.robot.pick.predict_k) == ("planned", 6)
    assert (s2.robot.pick.mode, s2.robot.pick.predict_k) == ("geometric", 4)  # untouched: the defaults


def test_planner_threads_follow_the_container_cpu_limit(monkeypatch):
    from pathlib import Path

    from restock.planning import Planners, available_cpus

    real = Path.read_text
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, *a, **k: "200000 100000\n" if str(self) == "/sys/fs/cgroup/cpu.max" else real(self),
    )
    assert available_cpus() == 2
    planners = Planners()
    assert planners.workers == 2  # at least 2, even with only 2 CPUs (one is kept for the physics)
    planners.shutdown()


def test_socket_protocol():
    rt = SimRuntime(SimConfig())
    srv = SimServer(rt, "127.0.0.1", 0)
    srv.start_network()
    th = threading.Thread(target=srv.serve_forever, kwargs={"realtime": False}, daemon=True)
    th.start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.port), timeout=60)
        f = s.makefile("rwb")

        def send(m):
            f.write((json.dumps(m) + "\n").encode())
            f.flush()

        def read():
            return json.loads(f.readline())

        assert read()["type"] == "hello"
        send({"cmd": "ping"})
        assert read()["type"] == "pong"
        f.write(b"not json\n")
        f.flush()
        assert read()["type"] == "error"
        send({"cmd": "restock", "items": {"potato": 1}})
        assert read()["type"] == "error"
        send({"cmd": "restock", "request_id": "S-1", "items": {"orange": 1}})
        seen, t0 = [], time.time()
        while time.time() - t0 < 60:
            m = read()
            seen.append(m["type"])
            if m["type"] == "completed":
                assert m["request_id"] == "S-1" and m["contents"] == {"orange": 1}
                break
        assert "ack" in seen and "item_packed" in seen and "dispatched" in seen and seen[-1] == "completed"
        send({"cmd": "status"})
        st = read()
        while st.get("event"):
            st = read()
        assert st["type"] == "status" and st["stock"]["orange"]["shipped_total"] == 1
        send({"cmd": "restock", "request_id": "S-2", "items": {"orange": 13}})
        rep = read()
        while rep.get("event"):
            rep = read()
        assert rep["type"] == "error"  # more than one box
        send({"cmd": "refill", "item": "orange", "count": 1})
        rep = read()
        while rep.get("event"):
            rep = read()
        assert rep["type"] == "ack" and rep["moved"] == {"orange": 1}
    finally:
        srv.stop.set()
        th.join(5)


def test_overlay_panel_tracks_orders():
    from restock.sim.overlay import OverlayRenderer, OverlayState

    st = OverlayState(["apple", "orange"])
    st.on_command({"cmd": "restock", "request_id": "PO-1", "items": {"orange": 2}}, 0.0)
    st.on_event({"type": "accepted", "request_id": "PO-1", "items": {"orange": 2}, "sim_time": 0.1})
    st.on_event({"type": "started", "request_id": "PO-1", "sim_time": 0.1})
    st.on_event({"type": "item_packed", "request_id": "PO-1", "item": "orange", "packed": {"orange": 1}, "sim_time": 9})
    assert st.current().packed == {"orange": 1} and "1 of 2" in st.caption
    st.on_event(
        {
            "type": "completed",
            "request_id": "PO-1",
            "status": "complete",
            "contents": {"orange": 2},
            "sim_time": 20,
            "stock": {"orange": {"on_shelf": 10, "reserved": 0, "shipped_total": 2}},
        }
    )
    assert st.orders["PO-1"].stage == "completed" and st.current() is None
    st.on_event(
        {"type": "accepted", "request_id": "PO-2", "items": {"apple": 3}, "shortage": {"apple": 1}, "sim_time": 21}
    )
    st.on_event(
        {
            "type": "completed",
            "request_id": "PO-2",
            "status": "partial",
            "contents": {"apple": 2},
            "shortage": {"apple": 1},
            "sim_time": 40,
        }
    )
    assert st.orders["PO-2"].stage == "partial" and "missing 1 apple" in st.caption
    frame = OverlayRenderer().compose(np.zeros((1080, 1360, 3), np.uint8), st)
    assert frame.shape == (1080, 1920, 3)


def test_long_stream_caption_stays_in_the_frame():
    from PIL import Image
    from restock.sim.overlay import OverlayRenderer, OverlayState

    st = OverlayState(["apple"], stations=["s"])
    st.caption = "Supplier restocked the shelves: " + ", ".join(f"{n} apples" for n in range(10, 40))
    img = Image.new("RGB", (600, 200), (0, 0, 0))
    OverlayRenderer(width=560, height=1080).caption(img, st)
    cols = np.nonzero(np.asarray(img).max(axis=(0, 2)) > 0)[0]
    assert cols.max() < 600 - 20  # the caption box ends inside the frame, with a margin


def test_fruit_does_not_spin_in_the_gripper():
    """The pads have torsional friction: a held fruit keeps its orientation (was up to 180 deg)."""
    events = []
    rt = SimRuntime(SimConfig(), on_event=events.append)
    w, d = rt.world, rt.world.data
    start: dict[str, np.ndarray] = {}
    worst: dict[str, float] = {}

    def track(_rt):
        for s in w.stations:
            rt_tool = d.site_xmat[s.robot.site].reshape(3, 3)
            for n, bid in w.item_body.items():
                if n in w.removed or not s.robot.touching(bid) or s.robot.gripper_opening() < 0.05:
                    start.pop(n, None) if n in start and not s.robot.touching(bid) else None
                    continue
                rel = rt_tool.T @ d.xmat[bid].reshape(3, 3)
                start.setdefault(n, rel)
                ang = np.degrees(np.arccos(np.clip((np.trace(start[n].T @ rel) - 1) / 2, -1, 1)))
                worst[w.item_type[n]] = max(worst.get(w.item_type[n], 0.0), ang)

    rt.frame_hooks.append(track)
    rt.orch.submit({"apple": 1, "orange": 1, "kiwi": 1, "pear": 1}, request_id="S-1")
    assert wait_for(rt, events, "S-1", timeout=300)
    assert set(worst) == {"apple", "orange", "kiwi", "pear"}
    assert max(worst.values()) < 10, worst
