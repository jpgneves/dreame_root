"""Provider seam (PHASE2 §E S0): how a feature adds HA entities, `vacuum.send_command` commands and HTTP routes
without editing the shared files. Existing entities do not use it.

A provider is any object with the six attributes below. Use duck typing, no base class. All handlers are
`async def`. Command and send_command handlers run in their own task; an exception is logged by type only (never
a value, E10) and the add-on goes on. Route handlers run inside their request (an exception there is a 500).

    class Example:
        name = "example"                              # optional, used in log lines
        poll = ((4, 27),)                             # (siid, piid) pairs to read
        commands = {"switch/child_lock": on_child_lock}
        send_commands = {"example_beep": on_beep}
        routes = {("GET", "/api/example/state"): (on_state_route, "ha")}

        def configs(self, ctx): ...                   # -> iterable of (component, suffix, config)
        def states(self, ctx): ...                    # -> {suffix: (state, attributes, available)}

A complete working example is `tests/test_seams.py::ChildLock`.

poll
    A tuple of (siid, piid) int pairs. They are read with robot.ENTITY at connect, after `dev_start`, and on every
    safety poll (60 s while busy, 300 s when docked), only while `discovery_set` is `all`. Pairs already read by
    CORE, EXTRA or ENTITY, or by another provider, are read once. The robot answers `code -1` for a property it
    lacks. Such a pair never reaches the cache, so the existence rule below needs no extra code.

configs(ctx) -> iterable of (component, suffix, config)
    Synchronous and cheap: the seam calls it every discovery tick (2 s) and republishes configs only when the
    result changes. It must not raise and must not do I/O.
    - component: "sensor", "binary_sensor", "switch", "select", "number", "text", "button" or "camera".
    - suffix: `[a-z0-9_]{1,64}`, not starting with `shadow_`, and unique across the whole add-on. The unique id
      is `mova_local_<DID>_<suffix>` with no component in it, so one suffix cannot be both a switch and a sensor.
      A suffix already used by a built-in entity or by an earlier provider is skipped, with one log line.
    - config: presentation keys only (`name`, `icon`, `unit_of_measurement`, `device_class`, `state_class`,
      `entity_category`, `enabled_by_default`, `options`, `min`, `max`, `step`, `mode`, `pattern`,
      `payload_on`, `payload_off`, ...). The seam writes ids, topics, device and availability itself. A config that
      contains `unique_id`, `default_entity_id`, `object_id`, `device`, `platform`, `~`, any key starting with
      `availability`, or any key containing `topic` is skipped, with one log line.
    - Existence rule (PHASE2 §A): return an entity only when the robot answered its property with a value
      (`ctx.value(siid, piid) is not None`).
    The seam adds, for `<base>` = `mova_local/<DID>`:
      unique_id            mova_local_<DID>_<suffix>     (shadow mode: mova_local_<DID>_shadow_<suffix>)
      default_entity_id    <component>.<P>_<suffix>      (shadow mode: <component>.<P>_shadow_<suffix>)
      availability         <base>/availability and <base>/avail/<suffix>, availability_mode "all"
      state_topic          <base>/<component>/<suffix>/state        (not for button; camera: `topic` =
                                                                     <base>/camera/<suffix>/image)
      json_attributes_topic <base>/<component>/<suffix>/attributes  (not for button)
      command_topic        <base>/<component>/<suffix>/set when "<component>/<suffix>" is in `commands`
                           (button: <base>/button/<suffix>/press with payload_press "press")
    Provider entities belong to the `all` set: published only with `discovery_set: all`, marked in shadow mode
    (E12), held back by the id interlock (E13). An entity that configs() stops returning is not deleted within
    the HA session (a provider that fails one tick must not drop its entities); E11 clears it at the next start.
    At a restart the cache is empty, so the E11 sweep waits for the robot's first full read when providers are
    registered. Without that wait, every restart would delete and re-create the provider entities.

states(ctx) -> {suffix: (state, attributes, available)}
    Synchronous, same rules as configs(). Only suffixes that configs() returned are published. Values are
    retained and sent only when they change.
    - state: str (sent as UTF-8; switch "ON"/"OFF" unless the config sets payload_on/off), bytes (camera image),
      or None (nothing is sent, so HA keeps the last value).
    - attributes: a JSON-able dict, or None for none.
    - available: bool, sent as online/offline on <base>/avail/<suffix>.

commands = {"<component>/<suffix>": async handler(ctx, payload: bytes) -> None}
    One HA command topic each (see command_topic above). A key that is not "<component>/<suffix>" with the rules
    above raises ValueError when Discovery is built; a topic that a built-in entity already uses is never taken
    over. The seam subscribes at QoS 0 and drops every retained message. It calls a button handler only for the
    payload b"press". It calls the handler even when configs() did not return the entity at that moment, so check
    availability yourself. Turn the payload into robot params
    through your own table: an HA string never reaches the robot unchecked (ENTITIES §7.4).

send_commands = {name: async handler(ctx, params: dict) -> None}
    Extra names for `vacuum.send_command` (ENTITIES §2.3). params is the JSON object without "command", or {}
    for the bare command word. Refuse unknown keys and booleans posing as ints. A name that is already built in
    (`clean_segment`, `remote_control_move_step`, `request_map`) or used by an earlier provider raises ValueError
    when the Context is built. The handler's result is not sent back to HA; log refusals by reason.

routes = {(method, path): (async handler(ctx, req, body) -> (status, body, headers), peer_class)}
    - method: "GET" or "POST". Another method on a known path gets 405.
    - path: exact match, after the ingress prefix `/api/hassio_ingress/<token>` and the query string are stripped
      (`req.query` keeps the query). No prefix matching. A built-in path (`/api/state`, `/api/command`, `/api/say`,
      `/api/assistant`, `/debug/mapprobe`, anything under `/api/live/`, `/api/extras/` or `/api/hassio_ingress/`),
      or a path another provider uses, raises ValueError when the web listener starts.
    - peer_class, checked before the body is read:
        "ha"       loopback, HA core and the ingress proxy (web.EXTRAS_PEERS). Classes H, M and R.
        "ingress"  the ingress proxy only (web.INGRESS_PEERS); never loopback. Class X and setup secrets.
        "robot"    the robot's `device_ip` only; with `device_ip` empty, nobody.
    - body: None for GET. For POST, the seam requires `Content-Type: application/json` (415 otherwise) and a JSON
      object (400 otherwise), then passes it as a dict. Refuse unknown keys yourself.
    - return (status, body, headers), as in httpd: a dict or list becomes JSON; a str becomes text/plain; bytes
      are application/octet-stream unless headers set "Content-Type" (e.g. "image/png", "text/html; charset=utf-8").
    - Exceptions from ctx.call are answered for you: Denied 403, RateLimited 429, RobotOffline 503,
      TimeoutError 504, RobotError 502. Anything else is 500.

ctx (one Context, shared by discovery, commands and web)
    ctx.cache           robot property cache {(siid, piid): (value, update time ms)}. Read it, never write it.
    ctx.value(s, p)     the cached value of s.p, or None.
    ctx.map             map-model slot. None until the map slice (F4) sets it; its type is F4's.
    await ctx.call(method, params, key=None, period=1.0)
        The only way to reach the robot. It goes through the guard with the INTERNAL origin.
        - "get_properties", params [{"siid": s, "piid": p}, ...]: read in blocks of 12, cache updated, returns the
          robot's items. Not rate-limited; do one read per user action, never a loop.
        - "set_properties" or "action": rate-limited per key (default: the method and the ids in params) to one
          per `period` seconds, plus the global cap shared with the built-in entities (20 commands per 10 s).
          A refused call raises RateLimited and sends nothing. 2 s after a call that went out, the seam re-reads
          2.1, 3.2, 4.1, 4.7, 4.25 and every property written.
        Returns data.result: a list of items for properties, a dict for an action. A non-zero `code` inside it is
        not raised, so check it. Raises Denied (guard), RateLimited, RobotOffline, RobotError, TimeoutError.
        Build params from validated ints and table keys only. A JSON string value (4.50, 6/2 piid 4) is built
        with json.dumps(obj, separators=(",", ":")): the guard republishes 6/2 strings in that form, and a
        ticket digest (guard.digest) is taken over it.

Wiring (slice W, __main__.py):
    providers = [...]
    robot = Robot(broker, guard, cfg, providers=providers)
    ctx = provider.Context(robot, providers)
    Discovery(cfg, broker, robot, store, extras, voices, forward, ctx=ctx)   # only when mqtt_host is set
    web.serve(..., ctx=ctx, device_ip=cfg.device_ip)
    at stop, without a Discovery: await ctx.commands.stop()  (Discovery.stop() does it otherwise)
"""
import functools

from .commands import BUILT_IN_COMMANDS, Commands, RateLimited

__all__ = ["Context", "RateLimited"]


class Context:
    def __init__(self, robot, providers=()):
        self.providers = tuple(providers)
        self._robot = robot
        self.map = None
        self.commands = Commands(robot)  # the one rate limiter; discovery binds its map callbacks to it
        extra = {}
        for p in self.providers:
            for name, handler in getattr(p, "send_commands", {}).items():
                if name in BUILT_IN_COMMANDS or name in extra:
                    raise ValueError(f"send_command name {name!r} is already taken")
                extra[name] = functools.partial(handler, self)
        self.commands.extra = extra

    @property
    def cache(self):
        return self._robot.cache

    def value(self, siid, piid):
        item = self.cache.get((siid, piid))
        return None if item is None else item[0]

    async def call(self, method, params, key=None, period=1.0):
        return await self.commands.provider_call(method, params, key, period)
