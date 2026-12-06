"""Tease-pet sounds (PLAN3 slice D; camera.md "Tease pets"): five HA buttons that play a sound on the robot.

The app (TeasePetsDialog) sends action 7/2 [{piid 4, value 684..688}]. When 4.22 bit 16 (pet detection) is off it
first sets that bit; this provider does the same, in the same order, and only when a sound was asked for: one fresh
4.22 read, then 4.22 = old | 16 (the other bits kept), then 7/2. A sound is class H (nothing to undo); the bit is a
setting the user can turn off again (settings switch `ai_pet_detection`). One sound per 5 s (PLAN3 §2), checked
before anything is read or written, so a refused press never leaves the bit changed. Guard R20 allows only piid 4 with
684-688.

Slice W wiring (no constructor arguments):
    providers = [..., teasepet.TeasePet()]
"""
import logging
import time

log = logging.getLogger(__name__)

AI = (4, 22)  # tables.PROPERTIES["ai_obstacle_detection"]: the 4.22 bit field
PET_BIT = 16  # tables.AIProperty.AI_PET_DETECTION
U32 = 0xFFFFFFFF
SOUNDS = {"meow": 684, "woof": 685, "footsteps": 686, "purring": 687, "tick_tock": 688}  # camera.md @37031981
NAMES = {"meow": "Meow", "woof": "Woof", "footsteps": "Footsteps", "purring": "Purring", "tick_tock": "Tick-Tock"}
PERIOD = 5.0


def _bits(value):
    return value if type(value) is int and 0 <= value <= U32 else None


class TeasePet:
    name = "teasepet"
    poll = (AI,)
    send_commands = {}
    routes = {}

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._last = None
        self.commands = {f"button/tease_pet_{n}": self._handler(sound) for n, sound in SOUNDS.items()}

    def configs(self, ctx):
        if _bits(ctx.value(*AI)) is None:  # existence: the pet bits are known
            return
        for n in SOUNDS:
            yield "button", f"tease_pet_{n}", {"name": f"Tease Pet {NAMES[n]}", "icon": "mdi:paw"}

    def states(self, ctx):
        ok = _bits(ctx.value(*AI)) is not None
        return {f"tease_pet_{n}": (None, None, ok) for n in SOUNDS}

    def _handler(self, sound):
        async def press(ctx, payload):
            await self._play(ctx, sound)
        return press

    async def _play(self, ctx, sound):
        now = self._clock()
        if self._last is not None and now - self._last < PERIOD:
            log.info("tease sound refused: one per %d s", PERIOD)
            return
        self._last = now
        items = await ctx.call("get_properties", [{"siid": AI[0], "piid": AI[1]}])
        got = [i.get("value") for i in items or () if isinstance(i, dict) and i.get("code") == 0
               and (i.get("siid"), i.get("piid")) == AI]
        bits = _bits(got[0]) if got else None
        if bits is None:
            log.info("tease sound refused: 4.22 not readable")
            return
        if not bits & PET_BIT:  # the app's order: the pet bit first, then the sound
            await ctx.call("set_properties", [{"siid": AI[0], "piid": AI[1], "value": bits | PET_BIT}])
        result = await ctx.call("action", {"siid": 7, "aiid": 2, "in": [{"piid": 4, "value": sound}]})
        code = result.get("code", 0) if isinstance(result, dict) else 0
        if code != 0:
            log.info("tease sound answered code %.16r", code)
