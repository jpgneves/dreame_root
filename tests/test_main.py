"""Entry point: SIGTERM from the Supervisor must run stop() (R8: final interupt and monitor end)."""
import asyncio
import os
import signal
from types import SimpleNamespace

from mova_local import __main__ as entry


def test_sigterm_runs_stop(monkeypatch):
    calls = []

    async def fake_start(cfg, root):
        calls.append("start")
        return "app"

    async def fake_stop(app):
        calls.append(("stop", app))

    monkeypatch.setattr(entry.config, "load", lambda path: SimpleNamespace(log_level="info"))
    monkeypatch.setattr(entry, "start", fake_start)
    monkeypatch.setattr(entry, "stop", fake_stop)

    async def go():
        task = asyncio.create_task(entry.main("opts.json", "root"))
        while not calls:
            await asyncio.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(task, 5)

    asyncio.run(go())
    assert calls == ["start", ("stop", "app")]
