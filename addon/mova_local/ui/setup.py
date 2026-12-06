"""The setup page (PHASE2 §D, slice O4): serves setup.html, setup.css and setup.js to the ingress proxy only.

The page is plain HTML, CSS and vanilla JS with relative URLs only (ingress prefixes the path), so it must be served
at the ingress root depth: "/" (what the ingress panel opens), "/setup", "/setup.css", "/setup.js". Loading it only
reads (GET /api/setup/status and GET /api/setup/preflight); every change is a button press.

The page calls the O3 routes of onboard.Onboard, and two routes slice W adds:
    GET  /api/setup/preflight   {"ok": true, "checks": [preflight.Result.as_dict(), ...]} from preflight.run_all
                                (a bare list is also accepted); 404 shows "not available"
    POST /api/setup/restart     {} restarts the add-on through the Supervisor; 404 tells the user to restart it
                                from the add-on page

Wiring (slice W, __main__.py), one line in the provider list:
    providers = [..., onboard.Onboard(store, options), ui.setup.SetupPage()]
"""
from pathlib import Path

_DIR = Path(__file__).parent
_CSP = "default-src 'self'; object-src 'none'; base-uri 'none'"  # the page has no inline script or style
_TYPES = {"html": "text/html", "css": "text/css", "js": "text/javascript"}


def _file(name):
    body = (_DIR / name).read_bytes()
    headers = {"Content-Type": f"{_TYPES[name.rsplit('.', 1)[1]]}; charset=utf-8", "Cache-Control": "no-store",
               "X-Content-Type-Options": "nosniff", "Content-Security-Policy": _CSP}

    async def handler(ctx, req, body_):
        return 200, body, headers
    return handler


class SetupPage:
    name = "setup_page"
    poll = ()
    commands = {}
    send_commands = {}

    def __init__(self):
        html = _file("setup.html")
        self.routes = {("GET", "/"): (html, "ingress"), ("GET", "/setup"): (html, "ingress"),
                       ("GET", "/setup.css"): (_file("setup.css"), "ingress"),
                       ("GET", "/setup.js"): (_file("setup.js"), "ingress")}

    def configs(self, ctx):
        return ()

    def states(self, ctx):
        return {}
