"""Run with uv run --with playwright python tests/browser/pair_tile.py (Chromium installed)."""
import functools
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID

from playwright.sync_api import expect, sync_playwright


class StaticViewer(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def check(page, base):
    participants = [
        {"id": f"nest/codex:{UUID(int=i)}", "host": "nest", "name": name, "provider": "codex"}
        for i, name in enumerate(("Atlas", "Bridge", "Coast"), start=1)
    ]
    pairs = [
        {"id": str(UUID(int=20+i)), "sender": participants[0], "recipient": person, "count": 1,
         "status": "submitted", "created": 100+i, "preview": "Survey notes", "unread": 0}
        for i, person in enumerate(participants[1:])
    ]
    opened = []

    def transcript(route):
        pair = next(p for p in pairs if route.request.url.endswith(p["id"]))
        opened.append(pair["id"])
        route.fulfill(json={"messages": [dict(pair, kind="inform", body=pair["recipient"]["name"] + " notes")]})

    page.route("**/sessions", lambda r: r.fulfill(json={"sessions": [], "nodes": [], "latest_caw": 2}))
    page.route("**/api/conversations", lambda r: r.fulfill(json={"threads": pairs, "next_before": None}))
    page.route("**/api/conversations/*", transcript)
    page.route("**/api/sessions/*", lambda r: r.fulfill(status=404, json={"error": "session not found"}))
    page.goto(base)
    tiles = page.locator(".thread")
    expect(tiles).to_have_count(2)
    expect(page.locator("#messages .msg")).to_have_count(1)
    second = tiles.nth(1)
    # This point is in the outer tile padding, outside the name and preview.
    second.click(position={"x": 25, "y": 4})
    expect(page).to_have_url(re.compile(r"#/conversation/" + pairs[1]["id"] + "$"))
    expect(second.locator(".thread-choice")).to_have_attribute("aria-current", "true")
    expect(page.locator("#messages .msg")).to_have_count(1)
    expect(page.locator("#messages .body")).to_have_text("Coast notes")
    assert page.evaluate("document.scrollingElement.scrollHeight === innerHeight")
    transcript_panel = page.locator("#transcript-scroll")
    assert transcript_panel.evaluate("el => el.scrollHeight === el.clientHeight")
    transcript_panel.hover()
    page.mouse.wheel(0, 900)
    page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    assert page.evaluate("window.scrollY") == 0
    previous = opened.copy()
    name = tiles.first.locator(".profile-link").last
    target = name.get_attribute("href")
    name.click()
    expect(page).to_have_url(base + target)
    expect(page.locator("#profile-feedback")).to_have_text("Session not found.")
    assert opened == previous, "opening a participant profile also requested a transcript"


if __name__ == "__main__":
    assets = Path(__file__).resolve().parents[2] / "src/rookery/conversations_ui"
    with ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(StaticViewer, directory=assets)) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            with sync_playwright() as pw:
                with pw.chromium.launch() as browser:
                    check(browser.new_page(reduced_motion="reduce", viewport={"width": 1440, "height": 900}), f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.shutdown()
            worker.join()
