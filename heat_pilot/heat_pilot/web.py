"""The panel and its small API."""

from __future__ import annotations

import re
import base64
from pathlib import Path
from typing import Any

from aiohttp import web

FRONTEND = Path(__file__).parent / "frontend"


LOGIN = """<!doctype html><meta name=viewport content="width=device-width"><title>Heat Pilot</title>
<body style="font-family:sans-serif;max-width:360px;margin:15vh auto;padding:0 16px">
<h2>Heat Pilot</h2><p>Enter the key from the app's log (or the HP_KEY you set):</p>
<form><input name=key autofocus style="width:100%;padding:10px;font-size:16px"><button style="margin-top:10px;padding:10px 18px">Open</button></form>"""


def api_key(pilot) -> str | None:
    """Standalone (Docker, reachable from the network) the app asks for a key; as a Home Assistant add-on it doesn't -
    it is only reached through Home Assistant there (ingress, the companion on the internal network). The key is
    HP_KEY, or one made at the first start, kept in the data folder and written to the log."""
    import os
    import secrets

    if os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HP_NO_KEY"):
        return None
    if os.environ.get("HP_KEY"):
        return os.environ["HP_KEY"]
    f = (pilot.file.parent if getattr(pilot, "file", None) else Path(os.environ.get("DATA_DIR", "/data"))) / "api_key"
    try:
        key = f.read_text().strip()
    except OSError:
        key = ""
    import logging

    log = logging.getLogger("heat_pilot")
    if not key:
        if (getattr(pilot, "settings", None) or {}).get("setup_done"):
            # Running before the key came (0.37): its companion and bookmarks keep working - asked to set one
            log.warning("Heat Pilot is open to anyone who can reach port 8099 - set HP_KEY to ask for a key")
            return None
        key = secrets.token_urlsafe(18)
        try:
            f.write_text(key)
        except OSError:
            pass
    log.warning("Open Heat Pilot with this key: %s (or set HP_KEY)", key)
    return key


def key_guard(key: str | None):
    """Every page and call needs the key: as a Bearer header (the companion integration), a cookie (the browser,
    set once from ?key=) - else the page shows a small form for it, and the API answers 401."""
    import hmac

    @web.middleware
    async def guard(request: web.Request, handler):
        if not key:
            return await handler(request)
        given = request.query.get("key") or request.cookies.get("hp_key") or ""
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            given = auth[7:]
        if not hmac.compare_digest(given.encode(), key.encode()):
            if request.path == "/" and request.method == "GET":
                return web.Response(text=LOGIN, content_type="text/html")
            return web.json_response({"ok": False, "error": "key"}, status=401)
        resp = await handler(request)
        if request.query.get("key"):
            resp.set_cookie("hp_key", key, max_age=365 * 86400, httponly=True, samesite="Strict")
        return resp

    return guard


@web.middleware
async def gzip_big(request: web.Request, handler):
    """The bigger answers (the page, the 3D library, the status every half minute) sent compressed when the browser
    takes it - about a fifth of the size over a phone's line. The same content."""
    resp = await handler(request)
    try:
        if isinstance(resp, web.Response) and not resp.prepared and resp.body is not None and len(resp.body) > 4096 \
                and "gzip" in request.headers.get("Accept-Encoding", "") and not resp.headers.get("Content-Encoding"):
            resp.enable_compression()
    except Exception:  # noqa: BLE001 - sent as it is
        pass
    return resp


def make_app(pilot) -> web.Application:
    async def index(req: web.Request) -> web.Response:
        """The page, in Home Assistant's own language (not the browser's) - or ?lang=de to see another."""
        q = str(req.query.get("lang", ""))[:2]
        lang = q if q in ("da", "en", "de", "fr", "nl", "sv", "nb") else pilot.lang()
        html = (FRONTEND / "index.html").read_text().replace("__HA_LANG__", lang)
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def status(_req: web.Request) -> web.Response:
        return web.json_response(pilot.status())

    async def room(req: web.Request) -> web.Response:
        body = await req.json()
        area = str(body.pop("area_id", ""))
        if not area:
            return web.json_response({"ok": False}, status=400)
        pilot.set_room(area, body)
        pilot.tick()
        return web.json_response({"ok": True})

    async def hold(req: web.Request) -> web.Response:
        """The dashboard card (through the companion integration): boost, +/-, a temperature, or back to the plan."""
        body = await req.json()
        area = str(body.get("area_id", ""))
        if body.get("resume"):
            pilot.resume(area)
            out = {"ok": True}
        else:
            r = pilot.hold(area, body.get("temperature"), body.get("step"), bool(body.get("boost")), float(body.get("minutes") or 60),
                           body.get("until") if body.get("until") in ("next", "resume") else None)
            if r is None:
                return web.json_response({"ok": False, "error": "unknown room"}, status=404)
            out = {"ok": True, **r}
        pilot.tick()
        await pilot.control()
        if getattr(pilot, "card_pub", None):
            await pilot.card_pub.publish(pilot.ha, pilot)
        return web.json_response(out)

    async def feature(req: web.Request) -> web.Response:
        body = await req.json()
        pilot.set_feature(str(body.get("key")), bool(body.get("on")))
        pilot.tick()
        return web.json_response({"ok": True})

    async def district(req: web.Request) -> web.Response:
        pilot.set_district(await req.json())
        pilot.tick()
        return web.json_response({"ok": True})

    async def hotwater(req: web.Request) -> web.Response:
        pilot.set_hotwater(await req.json())
        pilot.tick()
        return web.json_response({"ok": True})

    async def plant_api(req: web.Request) -> web.Response:
        pilot.set_plant(await req.json())
        pilot.tick()
        return web.json_response({"ok": True})

    async def demand_api(req: web.Request) -> web.Response:
        pilot.set_demand(await req.json())
        pilot.tick()
        return web.json_response({"ok": True})

    async def vent(req: web.Request) -> web.Response:
        pilot.set_ventilation(await req.json())
        pilot.tick()
        return web.json_response({"ok": True})

    async def messages(req: web.Request) -> web.Response:
        pilot.set_messages(await req.json())
        return web.json_response({"ok": True})

    async def tune(req: web.Request) -> web.Response:
        body = await req.json()
        pilot.set_tune(str(body.get("key")), body.get("value"))
        pilot.tick()
        return web.json_response({"ok": True})

    async def history(req: web.Request) -> web.Response:
        """A room's last 24 hours (the room temperature, every 15 minutes) and its plan for the next 24."""
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        area = req.query.get("area", "")
        room = next((r for r in pilot.rooms() if r["area_id"] == area), None)
        if not room:
            return web.json_response({"past": [], "plan": []})
        tz = ZoneInfo(pilot.ha.config.get("time_zone") or "UTC")
        end = datetime.now(tz)
        start = end - timedelta(hours=24)
        past: list = []
        e = room.get("temp_sensor") or (room["thermostats"][0]["entity_id"] if room["thermostats"] else None)
        if e:
            try:
                rows = (await pilot.ha.history(e, start, end) or [[]])[0]
            except Exception:  # noqa: BLE001
                rows = []
            pts = []
            for h in rows:
                if e.startswith("sensor."):
                    unit = ((pilot.ha.states.get(e) or {}).get("attributes") or {}).get("unit_of_measurement") or "°C"
                    v = pilot.c(h.get("state"), unit)
                else:
                    v = pilot.c((h.get("attributes") or {}).get("current_temperature"))
                try:
                    pts.append((datetime.fromisoformat(h["last_changed"]).astimezone(tz), float(v)))
                except (TypeError, ValueError, KeyError):
                    continue
            # One value per quarter hour: the last known one.
            t, i, last = start.replace(minute=start.minute // 15 * 15, second=0, microsecond=0), 0, None
            while t <= end:
                while i < len(pts) and pts[i][0] <= t:
                    last = pts[i][1]
                    i += 1
                if last is not None:
                    past.append({"t": t.isoformat(), "temp": round(last, 2)})
                t += timedelta(minutes=15)
        return web.json_response({"past": past, "plan": pilot.timelines.get(area) or []})

    async def setup(req: web.Request) -> web.Response:
        body = await req.json()
        if "control_since" in body:  # the day Heat Pilot took over (for the measured saving) - a past date only
            from datetime import date as _date

            try:
                d = _date.fromisoformat(str(body["control_since"])[:10])
                if d <= _date.today():
                    pilot.settings["control_since"] = d.isoformat()
            except ValueError:
                return web.json_response({"error": "YYYY-MM-DD"}, status=400)
        else:
            pilot.settings["setup_done"] = bool(body.get("done", True))
        pilot.save()
        return web.json_response({"ok": True})

    async def mode(req: web.Request) -> web.Response:
        body = await req.json()
        pilot.set_mode(body.get("area_id"), str(body.get("mode")))
        pilot.tick()
        return web.json_response({"ok": True})

    async def rediscover(_req: web.Request) -> web.Response:
        await pilot.discover()
        pilot.tick()
        return web.json_response({"ok": True})

    def build_diagnostics() -> dict:
        st = pilot.ha.states
        ents = {t["entity_id"] for r in pilot.found for t in r["thermostats"]}
        ents |= {e for r in pilot.found for e in [r.get("temp_sensor"), *r.get("windows", []), *r.get("presence", [])] if e}
        settings = {k: v for k, v in pilot.settings.items() if k != "support"}
        return {"settings": settings, "found": pilot.found, "now": pilot.now, "states": {e: st.get(e) for e in sorted(ents)}}

    async def diagnostics(_req: web.Request) -> web.Response:
        return web.json_response(build_diagnostics(), headers={"Content-Disposition": "attachment; filename=heat_pilot_diagnostics.json"})

    async def support(req: web.Request) -> web.Response:
        """Help and answers (support.py) - the same actions as the integrations' websocket."""
        sup = getattr(pilot, "support", None)
        if not sup:
            return web.json_response({"error": "not_ready"}, status=503)
        b = await req.json() if req.can_read_body else {}
        a, res = str(b.get("action") or "status"), {}
        if a == "send":
            res = await sup.send(b.get("note", ""), b.get("images") or [], build_diagnostics())
        elif a == "reply":
            res = await sup.reply(b.get("report", ""), b.get("text", ""))
        elif a == "hide":
            sup.hide(str(b.get("key", "")))
        elif a == "share":
            sup.d["share"] = bool(b.get("on", True))
            pilot.save()
        elif a == "full":  # "Share my setup": the full entity names too
            sup.d["full"] = bool(b.get("on", False))
            pilot.save()
        elif a == "snooze":
            sup.snooze()
        return web.json_response({**res, **(await sup.status())})

    def _num(v: Any, lo: float, hi: float) -> float:
        return max(lo, min(hi, round(float(v) * 4) / 4))

    async def layout(req: web.Request) -> web.Response:
        """"Fit the plan": each room's place on the floor plan in metres, rooms without a thermostat, the plan's width."""
        b = await req.json()
        rooms = {r["area_id"] for r in pilot.rooms()}

        def rect(v: dict) -> dict:  # a room's place, and its parts (an L-shaped room has more than one)
            out = {k: _num(v[k], 0 if k in "xy" else 0.5, 60) for k in ("x", "y", "w", "h")}
            parts = [{k: _num(q[k], 0 if k in "xy" else 0.5, 60) for k in ("x", "y", "w", "h")}
                     for q in (v.get("parts") or [])[:4] if isinstance(q, dict) and all(k in q for k in "xywh")]
            return out | ({"parts": parts} if parts else {})

        lay = {a: rect(v) for a, v in (b.get("layout") or {}).items() if a in rooms and isinstance(v, dict) and all(k in v for k in "xywh")}
        extra = [{"id": str(e.get("id"))[:12], "name": str(e.get("name") or "")[:30], "floor": e.get("floor"), **rect(e)}
                 for e in (b.get("extra") or [])[:40] if isinstance(e, dict) and all(k in e for k in "xywh")]
        plans = {str(f)[:64]: {"w": _num((v or {}).get("w", 14), 2, 60)} for f, v in (b.get("plans") or {}).items() if _plan_file(str(f)).exists()}
        pilot.settings.update({"layout": lay, "layout_extra": extra, "layout_plans": plans})
        pilot.save()
        return web.json_response({"ok": True})

    def _plan_file(floor: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", floor or "_")[:64]
        return pilot.file.parent / "plans" / f"{safe}.jpg"

    async def plan(req: web.Request) -> web.Response:
        """A picture of the floor plan, shown faintly behind the rooms while fitting them."""
        if req.method == "GET":
            f = _plan_file(req.query.get("floor", "_"))
            return web.FileResponse(f, headers={"Cache-Control": "no-cache"}) if f.exists() else web.Response(status=404)
        b = await req.json()
        f = _plan_file(str(b.get("floor") or "_"))
        img = b.get("image")
        if not img:
            f.unlink(missing_ok=True)
            pilot.settings.get("layout_plans", {}).pop(str(b.get("floor") or "_"), None)
            pilot.save()
            return web.json_response({"ok": True})
        m = re.match(r"data:image/(?:jpeg|png|webp);base64,(.+)", str(img), re.S)
        if not m:
            return web.json_response({"ok": False}, status=400)
        raw = base64.b64decode(m.group(1))
        if len(raw) > 4_000_000:
            return web.json_response({"ok": False, "error": "too big"}, status=413)
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(raw)
        return web.json_response({"ok": True})

    async def suggest(req: web.Request) -> web.Response:
        """"Fits your home too" (suggest.js): what HA has, for the shared suggestions - and what was shown or closed."""
        if req.method == "POST":
            b = await req.json() if req.can_read_body else {}
            pilot.settings["suggest"] = b.get("value") if isinstance(b.get("value"), dict) else None
            pilot.save()
            return web.json_response({"ok": True})
        ha = pilot.ha
        try:
            reg = (await ha.command({"type": "config/entity_registry/list_for_display"})).get("entities", [])
        except Exception:  # noqa: BLE001 - suggestions just get fewer
            reg = []
        keep = {"mobile_app", "zha", "mqtt", "zwave_js", "deconz"}
        cfg = ha.config or {}
        return web.json_response({
            "language": cfg.get("language") or "en",
            "config": {"components": cfg.get("components") or [], "country": cfg.get("country")},
            "states": {e: {"attributes": {k: v for k, v in (st.get("attributes") or {}).items() if k in ("device_class", "friendly_name")}}
                       for e, st in ha.states.items()},
            "entities": {r["ei"]: {"entity_id": r["ei"], "platform": r.get("pl"), "device_id": r.get("di")} for r in reg if r.get("pl") in keep},
            "store": pilot.settings.get("suggest"),
        })

    async def suggest_js(_req: web.Request) -> web.Response:
        return web.Response(text=(FRONTEND / "suggest.js").read_text(), content_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    async def house3d_js(_req: web.Request) -> web.Response:
        return web.Response(text=(FRONTEND / "house3d.js").read_text(), content_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    vendor = {f.name for f in (FRONTEND / "vendor" / "three").glob("*.js")}

    async def three_js(req: web.Request) -> web.Response:
        """three.js (MIT), kept with the app: the 3D house works without the internet."""
        name = req.match_info["name"]
        if name not in vendor:
            raise web.HTTPNotFound()
        return web.Response(body=(FRONTEND / "vendor" / "three" / name).read_bytes(), content_type="application/javascript",
                            headers={"Cache-Control": "public, max-age=86400"})

    async def openings(req: web.Request) -> web.Response:
        """Doors and windows placed by hand in the 3D house, per floor - none sent: back to the ones guessed."""
        b = await req.json()
        floor = str(b.get("floor") or "_")[:64]
        allo = dict(pilot.settings.get("layout_openings") or {})
        ops = b.get("openings")

        def n(v: Any, lo: float, hi: float) -> float:
            try:
                return max(lo, min(hi, round(float(v), 2)))
            except (TypeError, ValueError):
                return lo

        if ops is None:
            allo.pop(floor, None)
        else:
            allo[floor] = [{"k": "window" if o.get("k") == "window" else "door", "o": "v" if o.get("o") == "v" else "h",
                            "line": n(o.get("line"), -10, 80), "at": n(o.get("at"), -10, 80), "w": n(o.get("w"), 0.4, 20),
                            **({"front": True} if o.get("front") else {})}
                           for o in (ops or [])[:200] if isinstance(o, dict)]
        pilot.settings["layout_openings"] = allo
        pilot.save()
        return web.json_response({"ok": True})

    async def support_js(_req: web.Request) -> web.Response:
        return web.Response(text=(FRONTEND / "support.js").read_text(), content_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    app = web.Application(middlewares=[key_guard(api_key(pilot)), gzip_big])
    app.router.add_get("/", index)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/room", room)
    app.router.add_post("/api/discover", rediscover)
    app.router.add_post("/api/feature", feature)
    app.router.add_post("/api/hold", hold)
    app.router.add_post("/api/district", district)
    app.router.add_post("/api/ventilation", vent)
    app.router.add_post("/api/plant", plant_api)
    app.router.add_post("/api/demand", demand_api)
    app.router.add_post("/api/hotwater", hotwater)
    app.router.add_post("/api/messages", messages)
    app.router.add_post("/api/tune", tune)
    app.router.add_get("/api/history", history)
    app.router.add_post("/api/setup", setup)
    app.router.add_post("/api/mode", mode)
    app.router.add_get("/api/diagnostics", diagnostics)
    app.router.add_post("/api/support", support)
    app.router.add_get("/support.js", support_js)
    app.router.add_post("/api/layout", layout)
    app.router.add_get("/api/plan", plan)
    app.router.add_post("/api/plan", plan)
    app.router.add_get("/api/suggest", suggest)
    app.router.add_post("/api/suggest", suggest)
    app.router.add_get("/suggest.js", suggest_js)
    app.router.add_get("/house3d.js", house3d_js)
    app.router.add_get("/vendor/three/{name}", three_js)
    app.router.add_post("/api/openings", openings)
    return app
