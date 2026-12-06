"""PLAN3 §2 (slice D): camera PIN change (1102 then 1101), its fallback and the restart with a pending key, the PIN
latch on the setup routes, and a latch stopping the clip loop at once.

The robot below holds a PIN behind the real guard (INTERNAL origin), so R17 (1101 needs a "pin" ticket over exactly
these params) is part of every test. Fixtures are built by code; the PINs are placeholders.
"""
import hashlib
import json
from types import SimpleNamespace

import pytest
from test_cloud_api import run

from mova_local import camera, onboard, web
from mova_local.broker import RobotOffline
from mova_local.config import Config
from mova_local.guard import INTERNAL, Denied, Guard
from mova_local.store import Store

OLD, NEW = "2468", "1357"  # placeholders
INGRESS = "172.30.32.2"


def h(pin):
    return hashlib.sha256(pin.encode()).hexdigest()


class Bot:
    """1102 answers {code, fail} (camera.md: 1 wrong, 2 ok, 3 locked after 5 failures); 1101 changes the PIN when
    oldcode matches. lose: "before" = 1101 times out unapplied, "after" = applied, then times out. down: every call
    after the first n raises RobotOffline."""

    def __init__(self, store, pin, lose=None, down=None, odd_old=False):
        self.guard, self.pin, self.lose, self.down, self.odd_old = Guard(store), pin, lose, down, odd_old
        self.fail, self.sent = 0, []

    async def call(self, method, params, timeout=None):
        out = self.guard.check(method, params, INTERNAL)
        if self.down is not None and len(self.sent) >= self.down:
            raise RobotOffline()
        self.sent.append(out)
        item = out["in"][0]
        body = json.loads(item["value"])
        if item["piid"] == 1102:
            if self.odd_old:
                return {"code": 0}
            if self.fail >= 5:
                code = 3
            elif body["oldcode"] == h(self.pin):
                code = 2
            else:
                self.fail += 1
                code = 3 if self.fail >= 5 else 1
            return {"code": 0, "out": [{"piid": 1102, "value": json.dumps({"code": code, "fail": self.fail})}]}
        assert item["piid"] == 1101
        if self.lose == "before":
            raise TimeoutError
        if body["oldcode"] == h(self.pin):
            self.pin = {h(OLD): OLD, h(NEW): NEW}[body["newcode"]]
        if self.lose == "after":
            raise TimeoutError
        return {"code": 0, "out": [{"piid": 1101, "value": 1}]}

    def ops(self):
        """(piid, PIN name) per call: which PIN each verify carried, without the hash."""
        names = {h(OLD): "old", h(NEW): "new"}
        out = []
        for p in self.sent:
            body = json.loads(p["in"][0]["value"])
            out.append((p["in"][0]["piid"], names.get(body.get("oldcode"), "?")))
        return out


def cam_with(tmp_path, robot_pin=OLD, pin=OLD, setup=None, **kw):
    store = Store(tmp_path)
    store.write_atomic("setup.json", json.dumps(setup if setup is not None else {"camera_pin": pin}).encode())
    bot = Bot(store, robot_pin, **kw)
    return bot, camera.Camera(bot, store, pin)


def setup_json(cam):
    return json.loads((cam.store.root / "setup.json").read_bytes())


# ---- the change flow ------------------------------------------------------------------------------------------

def test_change_verifies_old_sends_1101_with_a_ticket_and_commits(tmp_path):
    bot, cam = cam_with(tmp_path)
    assert run(cam.change_pin(NEW)) == "changed"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new")]
    verify_old, change, _ = (json.loads(p["in"][0]["value"]) for p in bot.sent)
    assert set(verify_old) == {"oldcode", "session"}  # PLAN3 §2 step 3: no lazymode
    assert change == {"oldcode": h(OLD), "newcode": h(NEW), "session": verify_old["session"]}
    assert bot.pin == NEW and cam.pin == NEW and cam.pin_state is None
    assert setup_json(cam) == {"camera_pin": NEW}  # pending dropped in the same write
    assert bot.guard._tickets == {}  # consumed by the 1101


def test_1101_without_a_ticket_is_denied_by_the_guard(tmp_path):
    bot, cam = cam_with(tmp_path)
    value = json.dumps({"oldcode": h(OLD), "newcode": h(NEW), "session": "s"}, separators=(",", ":"))
    with pytest.raises(Denied):
        run(bot.call("action", {"siid": 10001, "aiid": 4, "in": [{"piid": 1101, "value": value}]}))


@pytest.mark.parametrize("robot_pin, code", [(NEW, 1), ("9999", 1)])
def test_old_pin_not_accepted_latches_and_sends_no_change(tmp_path, robot_pin, code):
    bot, cam = cam_with(tmp_path, robot_pin=robot_pin)
    with pytest.raises(camera.PinLocked):
        run(cam.change_pin(NEW))
    assert bot.ops() == [(1102, "old")] and cam.pin_state == {"code": code, "fail": 1}
    assert setup_json(cam) == {"camera_pin": OLD}


def test_unknown_reply_to_the_old_check_aborts_before_1101(tmp_path):
    bot, cam = cam_with(tmp_path, odd_old=True)
    with pytest.raises(camera.ClipFailed):
        run(cam.change_pin(NEW))
    assert bot.ops() == [(1102, "old")] and cam.pin_state is None
    assert setup_json(cam) == {"camera_pin": OLD} and bot.guard._tickets == {}


def test_lost_reply_after_the_robot_changed_commits_the_new_pin(tmp_path):
    bot, cam = cam_with(tmp_path, lose="after")
    assert run(cam.change_pin(NEW)) == "changed"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new")] and cam.pin == NEW
    assert setup_json(cam) == {"camera_pin": NEW}


def test_lost_change_falls_back_to_the_old_pin(tmp_path):
    bot, cam = cam_with(tmp_path, lose="before")
    assert run(cam.change_pin(NEW)) == "unchanged"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new"), (1102, "old")]
    assert bot.fail == 1 and cam.pin == OLD and cam.pin_state is None  # one failed try, no latch
    assert setup_json(cam) == {"camera_pin": OLD}


def test_neither_pin_accepted_latches_after_two_tries(tmp_path):
    bot, cam = cam_with(tmp_path, lose="before")
    real = bot.call

    async def call(method, params, timeout=None):
        result = await real(method, params, timeout)
        if len(bot.sent) == 1:
            bot.pin = "9999"  # the robot's PIN changes behind our back right after the old check
        return result
    bot.call = call
    assert run(cam.change_pin(NEW)) == "latched"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new"), (1102, "old")] and bot.fail == 2
    assert cam.pin_state == {"code": 1, "fail": 2} and setup_json(cam) == {"camera_pin": OLD}
    with pytest.raises(camera.PinLocked):  # video off: no more tries
        run(cam.unlock("s"))
    assert len(bot.sent) == 4


def test_new_pin_answering_locked_stops_at_once(tmp_path):
    bot, cam = cam_with(tmp_path, lose="before")
    bot.fail = 4  # one more failure locks the camera
    assert run(cam.change_pin(NEW)) == "latched"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new")]  # code 3: the old PIN is not tried
    assert cam.pin_state == {"code": 3, "fail": 5}


def test_new_pin_wrong_with_one_try_left_stops_at_once(tmp_path):
    bot, cam = cam_with(tmp_path, lose="before")
    bot.fail = 3  # the new PIN's wrong answer is the 4th failure: the old PIN is not tried (one try left)
    assert run(cam.change_pin(NEW)) == "latched"
    assert bot.ops() == [(1102, "old"), (1101, "old"), (1102, "new")]
    assert cam.pin_state == {"code": 1, "fail": 4}
    cam.pin = "8642"  # a hard latch outlives a PIN change
    assert cam.pin_state == {"code": 1, "fail": 4}


def test_change_denied_by_the_guard_sends_no_fallback(tmp_path, monkeypatch):
    bot, cam = cam_with(tmp_path)
    monkeypatch.setattr(bot.guard, "issue_edit", lambda kind, digest, name=None: None)  # no ticket issued
    with pytest.raises(Denied):
        run(cam.change_pin(NEW))
    assert bot.ops() == [(1102, "old")] and setup_json(cam) == {"camera_pin": OLD} and cam.pin == OLD


def test_no_answer_keeps_the_pending_key_and_the_next_verify_settles_it(tmp_path):
    bot, cam = cam_with(tmp_path, lose="after", down=2)  # 1101 applied, then the robot drops off
    with pytest.raises(RobotOffline):
        run(cam.change_pin(NEW))
    assert setup_json(cam) == {"camera_pin": OLD, "camera_pin_pending": NEW} and cam.pin_state is None
    bot.down = None
    assert run(cam.unlock("s")) == 2  # settles first: the new PIN once
    assert bot.ops()[-1] == (1102, "new") and cam.pin == NEW and setup_json(cam) == {"camera_pin": NEW}


# ---- restart with a pending key (PLAN3 §2 step 7) -------------------------------------------------------------

@pytest.mark.parametrize("robot_pin, outcome, ops, pin", [
    (NEW, 2, [(1102, "new")], NEW),
    (OLD, 2, [(1102, "new"), (1102, "old")], OLD),
])
def test_restart_with_pending_settles_before_the_first_verify(tmp_path, robot_pin, outcome, ops, pin):
    bot, cam = cam_with(tmp_path, robot_pin=robot_pin, setup={"camera_pin": OLD, "camera_pin_pending": NEW})
    assert run(cam.unlock("s")) == outcome
    assert bot.ops() == ops and cam.pin == pin and setup_json(cam) == {"camera_pin": pin}
    run(cam.unlock("s"))  # settled once: from now on a plain verify
    assert len(bot.sent) == len(ops) + 1


def test_restart_with_pending_and_neither_pin_latches_once(tmp_path):
    bot, cam = cam_with(tmp_path, robot_pin="9999", setup={"camera_pin": OLD, "camera_pin_pending": NEW})
    with pytest.raises(camera.PinLocked):
        run(cam.unlock("s"))
    assert bot.ops() == [(1102, "new"), (1102, "old")] and setup_json(cam) == {"camera_pin": OLD}
    again = camera.Camera(bot, cam.store, OLD)  # another restart: the latch holds, nothing is sent
    with pytest.raises(camera.PinLocked):
        run(again.unlock("s"))
    assert len(bot.sent) == 2


def test_latch_is_checked_before_a_pending_key(tmp_path):
    bot, cam = cam_with(tmp_path, robot_pin=NEW, setup={"camera_pin": OLD, "camera_pin_pending": NEW})
    cam._set_latch(1, 1)
    with pytest.raises(camera.PinLocked):
        run(cam.unlock("s"))
    assert bot.sent == []


# ---- refusals before anything is sent -------------------------------------------------------------------------

def test_change_refused_while_the_camera_is_in_use_or_too_soon(tmp_path):
    bot, cam = cam_with(tmp_path)
    cam.viewers = 1
    with pytest.raises(camera.Busy):
        run(cam.change_pin(NEW))
    cam.viewers = 0
    assert run(cam.change_pin(NEW)) == "changed"
    with pytest.raises(camera.Busy):  # one change per 10 min
        run(cam.change_pin(OLD))
    cam._last_change -= camera.PIN_CHANGE_PERIOD
    assert run(cam.change_pin(OLD)) == "changed" and len(bot.sent) == 6


@pytest.mark.parametrize("new", ["12345", "12a4", "", None, OLD])
def test_change_refuses_a_bad_or_unchanged_pin(tmp_path, new):
    bot, cam = cam_with(tmp_path)
    with pytest.raises(ValueError):
        run(cam.change_pin(new))
    assert bot.sent == []


def test_change_refused_while_latched_or_pending(tmp_path):
    bot, cam = cam_with(tmp_path)
    cam._set_latch(1, 1)
    with pytest.raises(camera.PinLocked):
        run(cam.change_pin(NEW))
    cam.clear_pin_latch()
    cam.store.write_atomic("setup.json", json.dumps({"camera_pin": OLD, "camera_pin_pending": NEW}).encode())
    with pytest.raises(camera.Busy):
        run(cam.change_pin(NEW))
    assert bot.sent == []


def test_viewer_and_clips_refused_during_a_change(tmp_path):
    bot, cam = cam_with(tmp_path)
    cam._changing = True
    with pytest.raises(camera.Busy):
        cam.start()
    with pytest.raises(camera.Busy):
        run(cam.open_viewer())
    with pytest.raises(camera.ClipFailed):
        run(cam.unlock("s"))
    assert bot.sent == [] and cam.viewers == 0


def test_no_pin_or_hash_in_logs_or_errors(tmp_path, caplog):
    caplog.set_level("DEBUG")
    bot, cam = cam_with(tmp_path, lose="before")
    bot.fail = 4
    run(cam.change_pin(NEW))
    with pytest.raises(camera.PinLocked) as e:
        run(cam.unlock("s"))
    text = "\n".join(caplog.messages) + str(e.value) + (cam.store.root / camera.PIN_LATCH).read_text()
    for secret in (OLD, NEW, h(OLD), h(NEW)):
        assert secret not in text


# ---- the clip loop stops at once on a latch -------------------------------------------------------------------

def test_latch_inside_a_clip_stops_the_loop_at_once(tmp_path):
    bot, cam = cam_with(tmp_path)

    async def call(method, params, timeout=None):
        bot.sent.append(params)
        if params["in"][0]["piid"] == 1102:  # the loop's verify passes, the clip's own verify answers wrong
            n = sum(1 for p in bot.sent if p["in"][0]["piid"] == 1102)
            value = {"code": 2 if n == 1 else 1, "fail": n - 1}
            return {"code": 0, "out": [{"piid": 1102, "value": json.dumps(value)}]}
        return {"code": 0}
    bot.call = call
    cam.hit()
    run(cam._loop())
    assert [p["in"][0]["piid"] for p in bot.sent] == [1102, 1102]  # no clip start, no second round
    assert "in a row" not in cam.error and cam.pin_state == {"code": 1, "fail": 1}


# ---- setup routes (onboard) -----------------------------------------------------------------------------------

def routes(tmp_path, options=None, robot_pin=OLD, setup=None):
    bot, cam = cam_with(tmp_path, robot_pin=robot_pin, setup=setup)
    ob = onboard.Onboard(cam.store, options or Config(camera_pin_change=True), camera=cam)
    return bot, cam, ob


async def hit(ob, method, path, body=None):
    handler, cls = ob.routes[(method, path)]
    assert cls == "ingress"
    return await handler(None, SimpleNamespace(method=method, target=path, query={}, peer=INGRESS, headers={}), body)


CHANGE = "/api/setup/camera/pin"
CLEAR = "/api/setup/camera/pin_latch/clear"
GOOD = {"new_pin": NEW, "new_pin_again": NEW, "stored_in_password_manager": True}


def test_routes_are_ingress_and_do_not_clash(tmp_path):
    bot, cam, ob = routes(tmp_path)
    assert {("POST", CHANGE), ("POST", CLEAR)} <= set(ob.routes)
    web._provider_routes(SimpleNamespace(providers=[ob]))


def test_change_route_commits_and_status_shows_no_secret(tmp_path):
    async def go():
        bot, cam, ob = routes(tmp_path)
        status, body, _ = await hit(ob, "POST", CHANGE, dict(GOOD))
        assert status == 200 and body == {"ok": True, "outcome": "changed"}
        status, body, _ = await hit(ob, "GET", "/api/setup/status")
        assert body["camera"] == {"wired": True, "pin_state": None, "pin_pending": False, "pin_change": True,
                                  "pin_change_blocked": None, "pin_remove": False,
                                  "pin_remove_blocked": "the add-on option camera_pin_remove is off",
                                  "pin_set_blocked": "the add-on option camera_pin_remove is off",
                                  "no_pin": None, "armed": None, "reset_mode": None}
        text = json.dumps(body)
        assert all(s not in text for s in (OLD, NEW, h(OLD), h(NEW)))
        assert cam.pin == NEW and setup_json(cam)["camera_pin"] == NEW
    run(go())


@pytest.mark.parametrize("options, status, word", [
    (Config(), 403, "camera_pin_change"),
    (Config(camera_pin_change=True, camera_pin=OLD), 409, "options"),
])
def test_change_route_gated_by_the_options(tmp_path, options, status, word):
    async def go():
        bot, cam, ob = routes(tmp_path, options)
        got, body, _ = await hit(ob, "POST", CHANGE, dict(GOOD))
        assert got == status and word in body["error"] and bot.sent == []
        _, st, _ = await hit(ob, "GET", "/api/setup/status")
        assert st["camera"]["pin_change_blocked"]
    run(go())


@pytest.mark.parametrize("body", [
    {**GOOD, "new_pin_again": "1358"}, {**GOOD, "new_pin": "13579", "new_pin_again": "13579"},
    {**GOOD, "stored_in_password_manager": False}, {**GOOD, "stored_in_password_manager": 1},
    {"new_pin": NEW, "new_pin_again": NEW}, {**GOOD, "old_pin": OLD}, {**GOOD, "new_pin": 1357},
    {**GOOD, "new_pin": OLD, "new_pin_again": OLD},
])
def test_change_route_refuses_bad_bodies_without_echo(tmp_path, body):
    async def go():
        bot, cam, ob = routes(tmp_path)
        status, out, _ = await hit(ob, "POST", CHANGE, body)
        assert status == 400 and out["ok"] is False and bot.sent == []
        assert all(s not in json.dumps(out) for s in (OLD, NEW, "1358", "13579"))
    run(go())


@pytest.mark.parametrize("setup", [{}, {"camera_pin": "8642"}])
def test_change_route_needs_the_running_pin_in_setup_json(tmp_path, setup):
    async def go():
        bot, cam, ob = routes(tmp_path, setup=setup)
        status, out, _ = await hit(ob, "POST", CHANGE, dict(GOOD))
        assert status == 409 and "setup" in out["error"] and bot.sent == []
    run(go())


@pytest.mark.parametrize("robot_pin, lose, status, outcome", [
    (OLD, "before", 502, "unchanged"), (NEW, None, 409, None),
])
def test_change_route_reports_fallback_and_latch(tmp_path, robot_pin, lose, status, outcome):
    async def go():
        bot, cam, ob = routes(tmp_path, robot_pin=robot_pin)
        bot.lose = lose
        got, body, _ = await hit(ob, "POST", CHANGE, dict(GOOD))
        assert got == status and body["ok"] is False
        assert body.get("outcome") == outcome
    run(go())


def test_clear_route_clears_the_latch(tmp_path):
    async def go():
        bot, cam, ob = routes(tmp_path)
        cam._set_latch(1, 2)
        _, st, _ = await hit(ob, "GET", "/api/setup/status")
        assert st["camera"]["pin_state"] == {"code": 1, "fail": 2}
        assert (await hit(ob, "POST", CLEAR, {"x": 1}))[0] == 400
        status, body, _ = await hit(ob, "POST", CLEAR, {})
        assert status == 200 and body["ok"] is True and cam.pin_state is None
        assert not (cam.store.root / camera.PIN_LATCH).exists()
    run(go())


def test_routes_without_a_camera(tmp_path):
    async def go():
        ob = onboard.Onboard(Store(tmp_path), Config(camera_pin_change=True))
        assert (await hit(ob, "POST", CHANGE, dict(GOOD)))[0] == 404
        assert (await hit(ob, "POST", CLEAR, {}))[0] == 404
        _, st, _ = await hit(ob, "GET", "/api/setup/status")
        assert st["camera"]["wired"] is False
    run(go())
