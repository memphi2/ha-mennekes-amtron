"""The navigation is rendered by the server, complete and in the page language."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from custom_components.mennekes_amtron_rtu.device import app_settings as ui
from custom_components.mennekes_amtron_rtu.device.app_nav import PLACEHOLDER, render_nav
from custom_components.mennekes_amtron_rtu.device.console_http import APP_ASSETS
from tests.test_app_settings import HEADERS, FixtureSettings

DEVICE = Path(ui.__file__).parent
PAGES = sorted(
    name for name, kind in APP_ASSETS.values() if kind == "text/html"
)
ALL = {"/", "/registers", "/charging", "/connection", "/runtime", "/log"}


def test_groups_are_tabs_and_their_pages_a_second_row():
    nav = render_nav("/charging", "de", ALL).decode()
    assert nav.count("<a ") == 4
    assert '<a href="./charging" aria-current="page">Laden</a>' in nav
    assert "app-pages" not in nav
    assert nav.count("aria-current") == 1
    # A group with one page links to it and shows no second row.
    single = render_nav("/", "fr", ALL).decode()
    assert 'aria-current="page"' in single
    assert "app-pages" not in single
    assert 'href="./"' in single


@pytest.mark.parametrize("page", PAGES)
def test_every_page_script_reveals_its_page_after_translating(page):
    html = (DEVICE / page).read_text()
    script = Path(page).with_suffix(".js").name
    source = (DEVICE / script).read_text()
    entry = html.index(f'<script src="./{script}" defer>')
    if "pollAppPage(" in source:
        assert html.index('<script src="./app_poll.js" defer>') < entry
    shared = '<script src="./app_ui.js" defer>'
    assert html.count(shared) == 1
    assert html.index(shared) < entry
    assert source.count("appUI.translate(") == 1
    assert "document.documentElement.lang" not in source


def test_page_stays_hidden_until_ready_but_never_for_good():
    css = (DEVICE / "app_settings.css").read_text()
    assert "html:not(.ready) main { opacity: 0; animation: reveal 0s 1.2s forwards; }" in css
    assert "@keyframes reveal { to { opacity: 1; } }" in css


def test_registers_are_a_subpage_of_diagnostics():
    nav = render_nav("/registers", "de", ALL).decode()
    assert '<a href="./registers" aria-current="true">Diagnose</a>' in nav
    assert '<nav class="app-pages" aria-label="Diagnose">' in nav
    assert '<a href="./registers" aria-current="page">Register</a>' in nav


def test_pages_this_app_does_not_serve_are_left_out():
    # Without a wallbox connection only the settings app runs.
    nav = render_nav("/connection", "en", {"/", "/connection", "/log"}).decode()
    assert "Charging" not in nav
    assert "app-pages" not in nav
    assert '<a href="./connection" aria-current="page">Settings</a>' in nav
    assert render_nav("/", "xx", ALL) == render_nav("/", "en", ALL)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_carries_the_shell(page):
    html = (DEVICE / page).read_bytes()
    assert html.count(PLACEHOLDER) == 1
    assert b'<meta name="color-scheme" content="light dark">' in html
    assert b'<link rel="stylesheet" href="./app_settings.css">' in html
    assert b"app-bar" not in html
    assert b"overview-nav" not in html
    assert b'lang="en"' in html


def test_served_page_is_complete_and_assets_revalidate(monkeypatch):
    async def check():
        monkeypatch.setattr(ui, "SUPERVISOR_PEER", "127.0.0.1")
        async with TestClient(TestServer(ui.create_settings_app(FixtureSettings()))) as client:
            page = await client.get("/log", headers={"Accept-Language": "de"})
            text = await page.text()
            assert page.headers["Cache-Control"] == "no-store"
            assert PLACEHOLDER.decode() not in text
            assert '<a href="./log" aria-current="page">Diagnose</a>' in text
            assert "./jobs" not in text
            # The styles are inside the page, under a policy naming exactly them.
            style = (DEVICE / "app_settings.css").read_bytes()
            digest = base64.b64encode(hashlib.sha256(style).digest()).decode()
            assert "<link" not in text
            assert "<style>" + style.decode() + "</style>" in text
            policy = page.headers["Content-Security-Policy"]
            assert f"style-src 'self' 'sha256-{digest}'" in policy
            assert "default-src 'none'" in policy
            api = await client.get("/api/overview", headers=HEADERS)
            assert "style-src 'self';" in api.headers["Content-Security-Policy"]
            # Scripts and styles answer 304 when unchanged: no empty frame.
            script = await client.get("/app_ui.js")
            assert script.content_type == "text/javascript"
            assert await script.read() == (DEVICE / "app_ui.js").read_bytes()
            cached = await client.get("/app_ui.js", headers={"If-None-Match": script.headers["ETag"]})
            assert cached.status == 304
            assert await cached.read() == b""
            style = await client.get("/app_settings.css")
            assert style.headers["Cache-Control"] == "no-cache"
            again = await client.get("/app_settings.css", headers={"If-None-Match": style.headers["ETag"]})
            assert again.status == 304
            assert again.headers["Cache-Control"] == "no-cache"
            assert await again.read() == b""
            assert (await client.get("/app_settings.css", headers={"If-None-Match": '"other"'})).status == 200
            assert b"@view-transition" in await style.read()

    asyncio.run(check())

def test_cached_templates_keep_language_per_request(monkeypatch):
    async def check():
        monkeypatch.setattr(ui, "SUPERVISOR_PEER", "127.0.0.1")
        ui._asset.cache_clear()
        async with TestClient(TestServer(ui.create_settings_app(FixtureSettings()))) as client:
            first = await client.get("/", headers={"Accept-Language": "de"})
            assert 'lang="de"' in await first.text()
            script = await client.get("/app_ui.js")
            assert await script.read()
            misses = ui._asset.cache_info().misses
            second = await client.get("/", headers={"Accept-Language": "fr"})
            assert 'lang="fr"' in await second.text()
            cached = await client.get("/app_ui.js", headers={"If-None-Match": script.headers["ETag"]})
            assert cached.status == 304
            assert ui._asset.cache_info().misses == misses

    asyncio.run(check())
