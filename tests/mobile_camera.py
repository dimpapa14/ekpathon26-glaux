"""Exercise the phone and laptop with independent sign-ins against disposable data."""
import tempfile
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from browser_flow import ROOT, start_server, stop_server

with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
    server, url = start_server(Path(directory))
    try:
        browser = pw.chromium.launch()
        laptop = browser.new_page()
        phone = browser.new_page(viewport={"width": 375, "height": 812})
        for page, path in ((phone, "/camera"), (laptop, "/")):
            page.goto(url + path)
            page.locator("[data-demo]").click()
        expect(phone.locator("h1")).to_have_text("Κάμερα πίνακα")
        expect(phone.locator("[data-gallery]")).to_be_disabled()
        laptop.locator("[data-new-note]").click()
        laptop.locator("#note-title").fill("Ο σημερινός πίνακας")
        laptop.locator("[data-receive]").click()
        expect(phone.locator("[data-gallery]")).to_be_enabled()
        photo = ROOT / "public/assets/pendulum-thumb.jpg"
        phone.locator("[data-file]").set_input_files(photo)
        phone.locator("[data-send]").click()
        expect(laptop.locator(".transfer-preview")).to_be_visible()
        expect(laptop.locator("#note-title")).to_have_value("Ο σημερινός πίνακας")
        transfer = phone.request.get(url + "/api/camera").json()
        assert phone.request.post(url + "/api/camera/" + transfer["id"] + "/image", data=photo.read_bytes()).ok
        laptop.locator(".upload-form [type=submit]").click()
        expect(laptop.locator("h1")).to_have_text("Ο σημερινός πίνακας")
        notes = laptop.request.get(url + "/api/library").json()["notes"]
        matching = [n for n in notes if n["title"] == "Ο σημερινός πίνακας"]
        assert len(matching) == 1
        assert laptop.request.get(url + f"/api/notes/{matching[0]['id']}/original").body() == photo.read_bytes()
        assert phone.request.get(url + "/api/camera").json() is None
        print("Two-device camera transfer passed")
        browser.close()
    finally:
        stop_server(server)
