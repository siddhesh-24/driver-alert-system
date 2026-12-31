import socket
import threading
import time
from urllib.request import urlopen

import numpy as np
import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from backend.config import Settings
from backend.detector.metrics import Measurements
from backend.main import create_app
from backend.services.camera import Monitor


@pytest.fixture
def dashboard(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    monitor = Monitor(tmp_path)
    server = uvicorn.Server(
        uvicorn.Config(create_app(monitor), host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    url = f"http://127.0.0.1:{port}"
    try:
        with urlopen(f"{url}/api/status", timeout=2) as response:
            assert response.status == 200
        with sync_playwright() as browser_tools:
            browser = browser_tools.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1100})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            page.locator("#connection").get_by_text("Backend online").wait_for()
            yield page, monitor
            assert errors == []
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_settings_validation_apply_and_reset(dashboard):
    page, _ = dashboard
    assert page.locator("#start").is_disabled()
    page.locator("#settings-open").click()
    expect(page.locator("#setting-pose_enabled")).not_to_be_checked()
    page.locator("#setting-eye_critical_seconds").fill("0.5")
    page.get_by_role("button", name="Apply settings", exact=True).click()
    page.locator("#settings-error").get_by_text(
        "Eye critical duration must exceed warning duration.", exact=False
    ).wait_for()
    page.locator("#setting-eye_critical_seconds").fill("2.5")
    page.locator("#setting-ear_threshold").fill("0.24")
    page.get_by_role("button", name="Apply settings", exact=True).click()
    page.locator("#notification").get_by_text("Settings applied for this server run.").wait_for()
    assert page.locator("#ear-limit").inner_text() == "Threshold 0.240"
    page.locator("#settings-open").click()
    page.locator("#reset-settings").click()
    page.locator("#settings-error").get_by_text(
        "Defaults loaded. Click Apply to activate them."
    ).wait_for()
    page.get_by_role("button", name="Apply settings", exact=True).click()
    expect(page.locator("#ear-limit")).to_have_text("Threshold 0.220")


def test_responsive_layout_and_video_input_failure(dashboard):
    page, monitor = dashboard
    for width in (1440, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        panel = page.locator(".video-panel").bounding_box()
        video = page.locator(".video-stage").bounding_box()
        assert video["width"] >= panel["width"] - 30
    page.locator("#source-kind").select_option("video")
    assert page.locator("#video-name").is_visible()
    assert not page.locator("#camera-index").is_visible()
    expect(page.locator("#check")).to_be_disabled()
    expect(page.locator("#source-hint")).to_contain_text("No sample videos found")
    assert page.locator("#start").is_disabled()
    expect(page.locator("#mirror")).not_to_be_checked()
    (monitor.samples / "demo.mp4").write_bytes(b"")
    page.locator("#refresh-videos").click()
    expect(page.locator("#video-name")).to_have_value("demo.mp4")
    expect(page.locator("#check")).to_be_enabled()
    page.locator("#source-kind").select_option("camera")
    expect(page.locator("#mirror")).to_be_checked()
    expect(page.locator("#video")).to_have_class("hidden mirrored")
    page.locator("#mirror").uncheck()
    expect(page.locator("#video")).not_to_have_class("hidden mirrored")
    assert monitor.settings.ear_threshold == 0.22
    monitor.mode = "preview"
    expect(page.locator("#source-kind")).to_be_disabled()
    expect(page.locator("#source-hint")).to_contain_text("Click Stop")
    monitor.stop()


def test_session_selection_and_confirmed_history_deletion(dashboard):
    page, monitor = dashboard
    first = monitor.events.begin("Camera 0", Settings().model_dump())
    second = monitor.events.begin("Sample video", Settings().model_dump())
    for session in (first, second):
        session["status"] = "completed"
        monitor.events.save_session(session)
    monitor.events.record(
        first,
        "Sustained eye closure",
        Measurements(0.1, 0.2, 0, 0, 150),
        0.22,
        np.zeros((40, 60, 3), dtype=np.uint8),
    )
    page.get_by_role("link", name="History", exact=True).click()
    expect(page.locator("#session-select option")).to_have_count(2)
    page.locator("#session-select").select_option(first["id"])
    expect(page.locator(".event-detail")).to_contain_text("Sustained eye closure")
    page.locator("#delete-session").click()
    page.locator("#delete-confirmation").fill("delete")
    expect(page.locator("#delete-confirm")).to_be_disabled()
    page.locator("#delete-cancel").click()
    assert len(monitor.events.sessions()) == 2
    page.locator("#delete-session").click()
    page.locator("#delete-confirmation").fill("DELETE")
    page.locator("#delete-confirm").click()
    expect(page.locator("#notification")).to_have_text("Session deleted.")
    assert not monitor.events.session_path(first["id"]).exists()
    assert monitor.events.session_path(second["id"]).exists()
    page.locator("#clear-history").click()
    page.locator("#delete-confirmation").fill("CLEAR ALL")
    page.locator("#delete-confirm").click()
    expect(page.locator("#notification")).to_have_text("All session history cleared.")
    assert monitor.events.sessions() == []
    expect(page.locator("#delete-session")).to_be_disabled()


def test_how_it_works_diagrams_and_mobile_navigation(dashboard):
    page, _ = dashboard
    page.get_by_role("link", name="How it works", exact=True).click()
    expect(page.locator("#how-it-works")).to_be_visible()
    expect(page.locator("#overview")).not_to_be_visible()
    for image in page.locator("#how-it-works img").all():
        assert image.evaluate("image => image.complete && image.naturalWidth > 0")
    expect(page.locator("#how-it-works")).to_contain_text("Seconds", ignore_case=True)
    page.locator("#how-it-works details").first.click()
    expect(page.locator("#how-it-works details").first).to_have_attribute("open", "")
    page.set_viewport_size({"width": 390, "height": 900})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("link", name="Overview", exact=True).click()
    expect(page.locator("#overview")).to_be_visible()
