"""Docker reachable from the network: every page and call needs the key (not as a Home Assistant add-on)."""
import asyncio

from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from heat_pilot.web import key_guard


async def _ok(_req):
    return web.Response(text="page")


def _call(key, path, headers=None, cookie=None):
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = f"hp_key={cookie}"
    req = make_mocked_request("GET", path, headers=h)
    return asyncio.run(key_guard(key)(req, _ok))


def test_needs_the_key():
    assert _call("k1", "/api/status").status == 401
    assert "Enter the key" in _call("k1", "/").text
    assert _call("k1", "/api/status", {"Authorization": "Bearer k1"}).text == "page"
    r = _call("k1", "/?key=k1")
    assert r.text == "page" and r.cookies["hp_key"].value == "k1"
    assert _call("k1", "/api/status", cookie="k1").text == "page"
    assert _call("k1", "/api/status", {"Authorization": "Bearer nope"}).status == 401


def test_open_as_an_add_on():
    assert _call(None, "/api/status").text == "page"


def test_big_answers_compressed():
    from heat_pilot.web import gzip_big

    async def big(_r):
        return web.json_response({"x": "a" * 10000})

    req = make_mocked_request("GET", "/api/status", headers={"Accept-Encoding": "gzip"})
    assert asyncio.run(gzip_big(req, big))._compression
