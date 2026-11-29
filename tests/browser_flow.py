"""Run against an isolated, disposable server using Playwright Chromium."""
import os
import io
import wave
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
APP_PYTHON = os.environ.get("APP_PYTHON", sys.executable)


def start_server(directory, port=0):
    env = dict(os.environ)
    env["OPENAI_API_KEY"] = ""
    env["GEMINI_API_KEY"] = ""
    process = subprocess.Popen(
        [APP_PYTHON, str(ROOT / "server.py"), "--port", str(port), "--data-dir", str(directory)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, text=True,
    )
    for line in process.stdout:
        if line.startswith("Ekpathon · http://"):
            return process, line.split()[-1]
    process.wait()
    raise RuntimeError("The isolated test server did not start.")


def stop_server(process):
    process.terminate()
    process.wait(timeout=10)


def check_pendulum_board(page):
    trigger = page.get_by_role("button", name="Ανάγνωση πίνακα")
    trigger.press("Enter")
    dialog = page.get_by_role("dialog", name="Ανάγνωση πίνακα")
    expect(dialog.locator(".board-text")).to_contain_text("Απλό εκκρεμές")
    expect(dialog.locator(".board-text")).to_contain_text("Μικρές ταλαντώσεις")
    dialog.get_by_role("button", name="Επόμενο", exact=True).press("Enter")
    expect(dialog.locator(".board-text math mfrac")).to_have_count(1)
    image = dialog.locator(".reader-dialog-content img")
    card = dialog.locator(".board-card")
    assert card.bounding_box()["x"] > image.bounding_box()["x"] + image.bounding_box()["width"]
    formula = dialog.get_by_role("button", name="T = 2π √(ℓ/g)", exact=True)
    expect(formula).to_have_attribute("aria-pressed", "true")
    original_size = dialog.locator(".board-text").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
    dialog.get_by_role("button", name="Αύξηση μεγέθους κειμένου").click()
    assert dialog.locator(".board-text").evaluate("el => parseFloat(getComputedStyle(el).fontSize)") > original_size
    dialog.get_by_role("button", name="Μεγέθυνση αποσπάσματος").click()
    expect(dialog.locator("#board-excerpt img")).to_be_visible()
    dialog.locator("#reader-preview-light").select_option("strong")
    expect(image).to_have_css("filter", "contrast(1.4)")
    expect(dialog.locator("#board-excerpt img")).to_have_css("filter", "contrast(1.4)")
    dialog.locator("#reader-preview-light").select_option("normal")
    dialog.locator("#reader-preview-zoom").select_option("200")
    layer = dialog.locator(".board-layer")
    assert abs(layer.bounding_box()["width"] - image.bounding_box()["width"]) < 1
    assert abs(formula.bounding_box()["width"] / image.bounding_box()["width"] - (282 - 61) / 600) < 0.01
    dialog.locator("#reader-preview-zoom").select_option("100")
    dialog.get_by_role("button", name="m", exact=True).click()
    expect(dialog.locator(".board-text")).to_have_text("m")
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()


def check_board_and_focus(page):
    page.get_by_role("button", name="Ανάγνωση σημειώσεων").click()
    dialog = page.get_by_role("dialog", name="Ανάγνωση σημειώσεων")
    dialog.locator("#reader-preview-zoom").select_option("100")
    expect(dialog.locator(".board-text")).to_have_text("Παράγωγος συνάρτησης")
    formula = dialog.get_by_role("button", name="f(x) = x²", exact=True)
    formula.press("Enter")
    expect(formula).to_have_attribute("aria-pressed", "true")
    expect(dialog.locator(".board-text")).to_have_text("f(x) = x²")
    picture = dialog.locator(".reader-dialog-content").bounding_box()
    card = dialog.locator(".board-card").bounding_box()
    assert card["y"] >= picture["y"] + picture["height"]
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.keyboard.press("Escape")

    page.locator("#prefs-button").click()
    page.locator("#prefs-profile").select_option("adhd")
    page.locator("[data-apply-profile]").click()
    page.locator("[data-done]").click()
    expect(page.locator("[data-reading-section]:visible")).to_have_count(4)
    expect(page.locator("#reader-title-diagram")).to_be_visible()
    page.evaluate("""() => {
        const saved = JSON.parse(localStorage.getItem("noima-reading"));
        delete saved.version;
        saved.focusSection = true;
        localStorage.setItem("noima-reading", JSON.stringify(saved));
    }""")
    page.reload()
    expect(page.locator("#reader-title-diagram")).to_be_visible()
    expect(page.locator("[data-reading-section]:visible")).to_have_count(4)
    page.locator("#prefs-button").click()
    page.locator(".advanced-settings summary").click()
    page.locator('[data-pref="focusSection"]').check()
    page.locator("[data-done]").click()
    expect(page.locator("[data-reading-section]:visible")).to_have_count(1)
    page.locator("#focus-section").select_option("personal")
    expect(page.locator('[data-field="personal"]')).to_be_visible()
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-reduce-motion", "true")
    expect(page.locator("[data-reading-section]:visible")).to_have_count(1)
    page.locator("#prefs-button").click()
    page.locator("[data-reset-prefs]").click()
    page.locator("[data-done]").click()
    expect(page.locator("[data-reading-section]:visible")).to_have_count(4)


def check_study_tools(page):
    page.locator("#sentence-mode").check()
    page.locator("#sentence-highlight").check()
    expect(page.locator("#sentence-text")).to_have_class("reader-reading-text sentence-mark")
    first = page.locator("#sentence-text").inner_text()
    page.locator('[data-action="next-sentence"]').click()
    expect(page.locator("#sentence-text")).not_to_have_text(first)
    page.locator('[data-action="prev-sentence"]').click()
    expect(page.locator("#sentence-text")).to_have_text(first)
    page.locator("#sentence-mode").uncheck()
    expect(page.locator("#live-panel")).to_have_attribute("open", "")
    expect(page.locator("#live-toggle")).to_have_text("Έναρξη μεταγραφής")
    expect(page.locator("#formula-panel")).to_have_count(0)


def check_accessibility_preferences(page):
    page.locator('[data-action="describe"]').press("Enter")
    expect(page.locator("#reader-title-diagram")).to_be_focused()
    transcription = "Συνάρτηση f(x) = x²\nΠαράγωγος f′(x) = 2x\n\nΔεύτερη παράγραφος."
    page.locator('[data-action="edit"]').click()
    page.locator('[data-field="transcription"]').fill(transcription)
    page.locator('[data-action="save"]').first.press("Enter")
    expect(page.locator('[data-feedback="save"]')).to_contain_text("αποθηκεύτηκαν")
    page.locator('[data-action="edit"]').click()

    page.set_viewport_size({"width": 320, "height": 800})
    settings = page.locator("#prefs-button")
    settings.press("Enter")
    dialog = page.get_by_role("dialog", name="Προσβασιμότητα")
    page.locator(".advanced-settings summary").press("Enter")
    expect(dialog.get_by_role("group", name="Κείμενο και διάταξη")).to_be_visible()
    dialog.locator("#prefs-profile").select_option(label="Ολική τύφλωση")
    dialog.get_by_role("button", name="Εφαρμογή προφίλ").press("Enter")
    expect(dialog.locator('[data-shortcut="speakFocus"]')).to_have_attribute("aria-pressed", "false")
    page.keyboard.press("Escape")
    page.reload()
    for key, label in (("transcription", "Μεταγραφή σημειώσεων"), ("diagram", "Περιγραφή διαγράμματος")):
        page.get_by_role("navigation", name="Μετάβαση στη σημείωση").get_by_role("button", name=label).press("Enter")
        expect(page.locator("#reader-title-" + key)).to_be_focused()
    settings.press("Enter")
    expect(dialog.locator("#prefs-profile")).to_have_value("blindness")
    page.locator(".advanced-settings summary").press("Enter")
    for profile, field, value in (
        ("albinism", "theme", "dark"), ("color-vision", "size", "100"),
        ("low-vision", "size", "175"), ("dyslexia", "theme", "cream"),
    ):
        dialog.locator("#prefs-profile").select_option(profile)
        dialog.locator("[data-apply-profile]").press("Enter")
        expect(dialog.locator(f"#pref-{field}")).to_have_value(value)
    page.keyboard.press("Escape")
    settings.press("Enter")
    page.locator(".advanced-settings summary").press("Enter")
    expect(dialog.locator("#prefs-profile")).to_have_value("dyslexia")
    for field, value in {
        "size": "200", "letter-spacing": "0.12em", "word-spacing": "0.16em",
        "paragraph-spacing": "wide", "reading-width": "focused", "theme": "dark",
        "image-light": "mono", "image-zoom": "600", "speech-rate": "0.75",
    }.items():
        dialog.locator(f"#pref-{field}").select_option(value)
    dialog.locator("[data-pref=visualCues]").check()
    expect(dialog.locator("#prefs-profile")).to_have_value("")
    expect(dialog).to_have_css("color-scheme", "dark")
    assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth + 1")
    page.keyboard.press("Escape")
    expect(settings).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.reload()
    prose = page.locator('[data-content="transcription"] .reader-reading-text').first
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    expect(page.locator("html")).to_have_attribute("data-visual-cues", "true")
    assert prose.evaluate("el => parseFloat(getComputedStyle(el).letterSpacing) >= 3")
    assert prose.evaluate("el => parseFloat(getComputedStyle(el).wordSpacing) >= 4")
    expect(page.locator('[data-content="transcription"] .reader-reading-text')).to_have_count(2)
    assert page.locator('[data-content="transcription"]').text_content() == transcription
    expect(page.locator(".reader-preview img")).to_have_css("filter", "grayscale(1)")
    page.locator('[data-action="expand"]').click()
    expect(page.locator("#reader-preview-zoom")).to_have_value("600")
    page.keyboard.press("Escape")
    settings.press("Enter")
    dialog.get_by_role("button", name="Επαναφορά προεπιλογών").click()
    expect(dialog.get_by_role("status")).to_have_text("Οι προεπιλογές επανήλθαν.")
    expect(dialog.locator("#pref-theme")).to_have_value("default")
    expect(dialog.locator("#pref-size")).to_have_value("100")
    page.keyboard.press("Escape")
    expect(page.locator(".reader-preview img")).to_have_css("filter", "none")


def check_speech_controls(page):
    def session(route):
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "greekSpeech": True})

    wav = io.BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", ""))
        audio.writeframes(bytes(4800))
    spoken = []

    def speak(route):
        spoken.append(route.request.post_data_json)
        route.fulfill(content_type="audio/wav", body=wav.getvalue())

    def transcribe(route):
        assert route.request.headers["x-audio-language"] == "en"
        assert route.request.post_data_buffer
        route.fulfill(content_type="application/json", body=json.dumps({"text": "My spoken note."}))

    page.route("**/api/session", session)
    page.route("**/api/speech", speak)
    page.route("**/api/transcribe", transcribe)
    page.reload()
    # These controls only appear in the accessibility menu. Exercise native Tab
    # and a bounded microphone recording with a deterministic provider response.
    expect(page.locator("#voice-command")).to_be_hidden()
    page.evaluate("""() => {
        window.focusLines = [];
        window.focusCancels = 0;
        window.SpeechSynthesisUtterance = class {constructor(text) {this.text = text}};
        Object.defineProperty(window, 'speechSynthesis', {configurable:true, value:{
            getVoices: () => [{lang:'el-GR',voiceURI:'online-el',name:'Greek online',localService:false}, {lang:'el-GR',voiceURI:'device-el',name:'Greek device',localService:true}],
            speak: line => focusLines.push([line.text,line.voice.localService]),
            cancel: () => focusCancels++
        }});
    }""")
    page.locator("#prefs-button").press("Enter")
    page.locator('[data-shortcut="speakFocus"]').press("Space")
    page.locator('[data-shortcut="voiceControl"]').press("Space")
    page.locator('[data-done]').press("Enter")
    page.locator("#prefs-button").focus()
    page.keyboard.press("Tab")
    page.wait_for_function("focusLines.length === 1")
    expect(page.locator("#voice-command")).to_be_focused()
    expect(page.locator("#modal")).not_to_be_visible()
    assert page.evaluate("focusLines[0]") == ["Φωνητική εντολή, κουμπί", True]
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Shift+Tab")
    page.wait_for_function("focusLines.length === 2")
    assert page.evaluate("focusLines[1][0]") == "Προσβασιμότητα, κουμπί"
    assert page.evaluate("focusCancels") >= 1
    assert not spoken
    expect(page.locator("#prefs-button")).to_be_focused()
    page.locator("#prefs-button").click()
    expect(page.locator("#focus-voice")).to_be_hidden()
    page.locator(".advanced-settings > summary").press("Enter")
    page.locator("#focus-voice").select_option("online-el")
    page.locator("[data-test-focus]").click()
    assert page.evaluate("focusLines.at(-1)") == ["Η ελληνική εκφώνηση είναι ενεργή.", False]
    page.locator("[data-done]").click()
    page.locator("#prefs-button").click()
    page.locator(".advanced-settings > summary").press("Enter")
    expect(page.locator("#focus-voice")).to_have_value("online-el")
    page.locator("#focus-voice").select_option("")
    page.locator("[data-done]").click()
    page.locator("#prefs-button").focus()
    commands = []
    def voice_command(route):
        commands.append(route.request.headers["x-audio-language"])
        route.fulfill(json={"text": "Πάτησε Προσβασιμότητα."})
    page.route("**/api/transcribe", voice_command)
    page.keyboard.press("Alt+Shift+KeyK")
    expect(page.locator("#toast")).to_have_text("Πες την εντολή σου τώρα.")
    page.keyboard.press("Escape")
    expect(page.locator("#toast")).to_have_text("Η εντολή ακυρώθηκε.")
    assert not commands
    page.keyboard.press("Alt+Shift+KeyK")
    expect(page.get_by_role("dialog", name="Προσβασιμότητα")).to_be_visible(timeout=12000)
    assert commands == ["el"]
    page.locator('[data-shortcut="voiceControl"]').press("Space")
    page.locator('[data-shortcut="speakFocus"]').press("Space")
    page.locator('[data-done]').press("Enter")
    expect(page.locator("#voice-command")).to_be_hidden()
    page.unroute("**/api/transcribe", voice_command)
    spoken.clear()
    page.locator('[data-action="expand"]').press("Enter")
    dialog = page.locator(".reader-dialog")
    dialog.locator("#expanded-overlay").press("Space")
    label = dialog.locator(".board-transcription").last
    for zoom in ("100", "200", "600"):
        dialog.locator("#reader-preview-zoom").select_option(zoom)
        image = dialog.locator(".board-canvas img").bounding_box()
        box = label.bounding_box()
        coords = label.evaluate("b => [b.style.left,b.style.top,b.style.width,b.style.height].map(parseFloat)")
        for actual, value in zip((box["x"]-image["x"], box["y"]-image["y"], box["width"], box["height"]),
                                 (coords[0]*image["width"]/100, coords[1]*image["height"]/100,
                                  coords[2]*image["width"]/100, coords[3]*image["height"]/100)):
            assert abs(actual-value) < 1
    label.press("Enter")
    selected = label.inner_text()
    expect(dialog.locator(".board-text")).to_have_text(selected)
    dialog.locator('[data-board="speak"]').press("Enter")
    expect(dialog.locator('[data-board="speech-status"]')).to_have_text("Η ακρόαση ολοκληρώθηκε.")
    assert spoken[-1]["text"] == selected
    dialog.locator("#reader-preview-zoom").select_option("100")
    page.keyboard.press("Escape")
    spoken.clear()
    page.locator("#reader-dictation-language").select_option("en")
    dictate = page.locator('[data-action="dictate"]')
    dictate.click()
    expect(page.locator('[data-feedback="dictate"]')).to_contain_text("Ηχογράφηση για")
    page.wait_for_timeout(300)
    dictate.click()
    expect(page.locator('[data-field="personal"]')).to_have_value("My spoken note.")
    play = page.locator('[data-action="play"]')
    section = page.locator("#reader-speech-section")
    section.select_option("personal")
    page.evaluate("""async () => {
        const {setReadingPreference} = await import('/preferences.js');
        setReadingPreference('speechRate', '0.75');
        setReadingPreference('speakFocus', true);
        window.lessonRates = [];
        const play = HTMLMediaElement.prototype.play;
        HTMLMediaElement.prototype.play = function() {
            if (this.src.startsWith('blob:')) lessonRates.push([this.playbackRate, this.preservesPitch]);
            return play.call(this);
        };
    }""")
    play.click()
    expect(page.locator('[data-feedback="speech"]')).to_have_text("Η ακρόαση ολοκληρώθηκε.")
    assert page.evaluate("lessonRates[0]") == [0.75, True]
    page.evaluate("""async () => (await import('/preferences.js')).setReadingPreference('speakFocus', false)""")
    assert spoken == [{"text": "My spoken note.", "language": "en"}]
    shortcut = page.get_by_role("button", name="Ακρόαση σχήματος και εξίσωσης")
    shortcut.press("Enter")
    expect(section).to_have_value("diagram-explanation")
    spoken.clear()
    page.locator('[data-action="edit"]').click()
    diagram = page.locator('[data-field="diagram"]')
    explanation = page.locator('[data-field="explanation"]')
    diagram_text = "Η παραβολή ανοίγει προς τα πάνω."
    explanation_text = "Η παράγωγος ισούται με δύο επί χ."
    diagram.fill(diagram_text)
    explanation.fill(explanation_text)
    assert spoken == []
    play.press("Enter")
    expect(page.locator('[data-feedback="speech"]')).to_have_text("Η ακρόαση ολοκληρώθηκε.")
    assert [part["text"] for part in spoken] == [diagram_text, explanation_text]

    diagram.fill("  ")
    expect(page.locator('[data-feedback="voices"]')).to_contain_text("Η περιγραφή διαγράμματος δεν έχει κείμενο")
    play.press("Enter")
    expect(page.locator('[data-feedback="speech"]')).to_have_text("Η ακρόαση ολοκληρώθηκε.")
    assert [part["text"] for part in spoken] == [diagram_text, explanation_text]

    explanation.fill("")
    expect(play).to_be_disabled()
    expect(shortcut).to_be_hidden()
    expect(page.locator('[data-feedback="voices"]')).to_contain_text("Η περιγραφή διαγράμματος και η επεξήγηση δεν έχουν κείμενο")

    diagram.fill(diagram_text)
    expect(shortcut).to_be_visible()
    expect(page.locator('[data-feedback="voices"]')).to_contain_text("Η επεξήγηση δεν έχει κείμενο")
    play.press("Enter")
    expect(page.locator('[data-feedback="speech"]')).to_have_text("Η ακρόαση ολοκληρώθηκε.")
    assert [part["text"] for part in spoken] == [diagram_text, explanation_text]


def run():
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        temp = Path(temp)
        pdf = temp / "English lecture.pdf"
        subprocess.run([APP_PYTHON, "-c",
                        "import sys,pymupdf; d=pymupdf.open(); "
                        "d.new_page().insert_text((80,80),'Position x(t)'); "
                        "d.new_page().insert_text((80,80),'Velocity v(t)'); d.save(sys.argv[1])",
                        str(pdf)], check=True)
        server, url = start_server(temp / "data")
        try:
            kwargs = {"headless": True, "args": ["--no-first-run", "--disable-extensions"]}
            if os.getenv("BROWSER_EXECUTABLE"):
                kwargs["executable_path"] = os.environ["BROWSER_EXECUTABLE"]
            kwargs["args"].extend(["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
            browser = pw.chromium.launch(**kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            # The landing demonstration works even when a student has removed the seeded notes.
            visitor = browser.new_page(viewport={"width": 375, "height": 812})
            visitor.goto(url)
            visitor.locator('[data-demo-view="simple"]').press("Enter")
            expect(visitor.locator("[data-demo-content]")).to_contain_text("Ένα βάρος κρέμεται")
            visitor.locator('[data-demo-view="audio"]').press("Space")
            expect(visitor.locator(".lesson-demo audio")).to_be_visible()
            visitor.route("**/api/library", lambda route: route.fulfill(json={"courses": [], "notes": []}))
            visitor.locator("[data-open-example]").press("Enter")
            expect(visitor.get_by_role("heading", level=1)).to_have_text("Το απλό εκκρεμές")
            expect(visitor.locator(".example-board")).to_be_visible()
            visitor.close()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            expect(page.locator("#email")).to_be_visible()
            sample = page.locator('[data-sample="0"]')
            expect(sample).to_have_accessible_name("Το απλό εκκρεμές")
            expect(sample).to_have_accessible_description("Φυσική Φωτογραφία πίνακα Άνοιγμα με τον λογαριασμό demo.")
            page.keyboard.press("Tab")
            expect(page.locator(".skip-link")).to_be_focused()
            page.keyboard.press("Enter")
            expect(page.locator("main")).to_be_focused()
            # Before login, browsers with device recognition can navigate the
            # current modal and operate native selects without touching the page behind it.
            page.evaluate("""() => {
              window.SpeechRecognition = class {
                start() {
                  this.onstart();
                  queueMicrotask(() => { this.onresult({results:[[{transcript:window.testCommand}]]}); this.onend(); });
                }
                abort() { this.onend(); }
              };
            }""")
            page.locator("#prefs-button").press("Enter")
            page.locator('[data-shortcut="voiceControl"]').press("Space")
            profile = page.locator("#prefs-profile")
            profile.focus()
            page.evaluate("window.testCommand = 'επίλεξε Δυσλεξία'")
            page.keyboard.press("Alt+Shift+KeyK")
            expect(profile).to_have_value("dyslexia")
            page.evaluate("window.testCommand = 'επόμενο'")
            page.keyboard.press("Alt+Shift+KeyK")
            expect(page.locator('[data-apply-profile]')).to_be_focused()
            page.evaluate("window.testCommand = 'προηγούμενο'")
            page.keyboard.press("Alt+Shift+KeyK")
            expect(profile).to_be_focused()
            page.locator('[data-shortcut="voiceControl"]').press("Space")
            page.locator('[data-done]').press("Enter")
            page.locator("#email").fill("demo@ekpathon.local")
            page.locator("#password").fill("incorrect")
            page.locator("#password").press("Enter")
            expect(page.locator("#login-error")).not_to_be_empty()
            page.locator("#password").fill("Ekpathon2026!")
            page.locator("#password").press("Enter")
            page.locator(".note-tile", has_text="Το απλό εκκρεμές").click()
            expect(page.locator(".reader-sample")).to_be_visible()
            expect(page.locator(".reader-preview img")).to_be_visible()
            page.locator("#ai-quiz summary").click()
            expect(page.get_by_role("button", name="Δημιουργία κουίζ")).to_be_hidden()
            expect(page.locator("#quiz-help")).to_contain_text("χρειάζεται κλειδί")
            expect(page.locator("#quiz-questions textarea")).to_have_count(3)
            page.locator("#ai-quiz summary").click()
            expect(page.locator('[data-action="simple"]')).to_have_count(0)
            page.locator("#prefs-button").press("Enter")
            simple = page.locator('[data-shortcut="simpleReading"]')
            simple.press("Enter")
            expect(simple).to_have_attribute("aria-pressed", "true")
            page.locator("[data-done]").press("Enter")
            expect(page.locator("dialog[open]")).to_have_count(0)
            expect(page.locator("#simple-reading")).to_contain_text("Ένα βάρος κρέμεται")
            expect(page.locator('[data-content="explanation"]')).to_be_hidden()
            page.reload()
            expect(page.locator("#simple-reading")).to_be_visible()
            page.locator("#prefs-button").press("Enter")
            simple.press("Space")
            expect(simple).to_have_attribute("aria-pressed", "false")
            page.locator("[data-done]").press("Enter")
            expect(page.locator("dialog[open]")).to_have_count(0)
            expect(page.locator('[data-content="explanation"]')).to_contain_text("τετραγωνική ρίζα")
            check_pendulum_board(page)
            recorded = page.locator(".reader-listen audio")
            expect(recorded).to_be_visible()
            recorded.evaluate("async el => {await el.play(); el.pause()}")
            launcher = page.get_by_role("button", name="Ρώτησε για το μάθημα", exact=True)
            expect(launcher).to_have_text("Ρώτησε για το μάθημα")
            launcher.press("Enter")
            expect(page.locator("#chat-help")).to_contain_text("χρειάζεται σύνδεση")
            expect(page.locator("#chat-question")).to_be_hidden()
            page.keyboard.press("Escape")
            expect(launcher).to_be_focused()
            page.locator('[data-action="edit"]').click()
            page.locator('[data-field="transcription"]').fill("Διορθωμένη μεταγραφή")
            page.locator('[data-field="personal"]').fill("Το μήκος επηρεάζει την περίοδο.")
            save = page.locator('[data-action="save"]').first
            save.press("Enter")
            expect(page.locator('[data-feedback="save"]')).to_contain_text("αποθηκεύτηκαν")
            expect(save).to_be_focused()
            page.locator(".reader-back").click()
            page.locator("[data-new-course]").click()
            page.locator("#course-name").fill("Δοκιμή")
            page.locator("#course-name").press("Enter")
            expect(page.get_by_role("button", name="Δοκιμή", exact=True)).to_have_attribute("aria-pressed", "true")
            expect(page.get_by_role("button", name="Δοκιμή", exact=True).locator(".course-selected")).to_be_visible()

            def upload(path, title):
                page.locator("[data-new-note]").click()
                page.locator("#upload-file").set_input_files(path)
                page.locator("#note-title").fill(title)
                page.locator("#note-unit").fill("Εργαστήριο")
                if title == "Νέα εικόνα":
                    page.locator("#upload-file").set_input_files(
                        {"name": "empty.jpg", "mimeType": "image/jpeg", "buffer": b""}
                    )
                    expect(page.locator(".upload-form [role=alert]")).to_contain_text("μη κενό")
                    page.locator('.upload-form button[type="submit"]').click()
                    expect(page.locator(".upload-form [role=alert]")).to_contain_text("φωτογραφία ή PDF")
                    page.locator("#upload-file").set_input_files(path)
                page.locator('.upload-form button[type="submit"]').click()
                expect(page.locator(".reader-heading h1")).to_have_text(title)
                expect(page.locator(".reader-preview")).to_have_attribute("aria-busy", "false")
                expect(page.locator(".reader-sample")).to_be_hidden()

            upload(ROOT / "examples" / "pendulum.jpg", "Νέα εικόνα")
            page.locator('[data-action="crop"]').click()
            page.locator('[data-crop-index="0"]').fill("10")
            page.locator('[data-crop-index="0"]').press("Tab")
            page.locator('[data-action="analyze"]').click()
            expect(page.locator('[data-feedback="analysis"]')).to_contain_text("GEMINI_API_KEY")
            page.locator('[data-action="analyze"]').click()
            expect(page.locator('[data-action="analyze"]')).to_contain_text("Επανάληψη")
            page.locator('[data-action="crop"]').click()
            page.locator('[data-action="edit"]').click()
            page.locator('[data-field="transcription"]').fill("Κείμενο χωρίς συντεταγμένες")
            page.locator('[data-action="save"]').first.click()
            expect(page.locator('[data-feedback="save"]')).to_contain_text("αποθηκεύτηκαν")
            if not page.locator('#reader-material-type').is_visible():
                page.locator('.source-tools summary').click()
            page.locator('#reader-material-type').select_option("board")
            page.get_by_role("button", name="Ανάγνωση πίνακα").click()
            board = page.get_by_role("dialog", name="Ανάγνωση πίνακα")
            expect(board.locator(".board-text")).to_have_text("Κείμενο χωρίς συντεταγμένες")
            expect(board.locator(".board-label")).to_have_count(0)
            expect(board.get_by_role("button", name="Μεγέθυνση αποσπάσματος")).to_be_hidden()
            page.keyboard.press("Escape")
            page.locator(".reader-back").click()
            upload(pdf, "English lecture")
            expect(page.locator('[data-content="transcription"]')).to_have_text("Position x(t)")
            page.locator('[data-action="next"]').click()
            expect(page.locator(".reader-preview img")).to_have_attribute("alt","Προεπισκόπηση σελίδας 2 του PDF")
            expect(page.locator(".reader-preview")).to_have_attribute("aria-busy","false")
            expect(page.locator('[data-content="transcription"]')).to_have_text("Velocity v(t)")
            expect(page.locator("#reader-listen-title")).to_contain_text("Σελίδα 2")
            if not page.locator('a[download]').is_visible():
                page.locator('.source-tools > summary').click()
            with page.expect_download() as download:
                page.locator("a[download]").click()
            assert Path(download.value.path()).read_bytes() == pdf.read_bytes()
            page.locator('[data-action="expand"]').click()
            expect(page.locator(".reader-dialog")).to_be_visible()
            page.locator("#reader-preview-zoom").select_option("200")
            expect(page.locator("html")).to_have_attribute("data-image-zoom", "200")
            page.keyboard.press("Escape")

            page.set_viewport_size({"width":390,"height":844})
            page.locator("#prefs-button").click()
            page.locator(".advanced-settings summary").press("Enter")
            page.locator("#pref-size").select_option("130")
            page.locator("#pref-spacing").select_option("1.85")
            page.locator("#pref-font").select_option("spaced")
            page.locator("#pref-image-light").select_option("invert")
            page.locator("[data-pref=contrast]").check()
            page.locator("[data-done]").click()
            expect(page.locator("html")).to_have_attribute("data-contrast","true")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator(".reader-back").click()
            expect(page.locator(".notes-grid")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button",name="Όλα τα μαθήματα").click()
            page.locator('.search input').fill("ΕΚΚΡΕΜΕΣ")
            expect(page.locator(".note-tile")).to_have_count(1)
            page.locator(".note-tile").click()
            expect(page.locator('[data-content="transcription"]')).to_have_text("Διορθωμένη μεταγραφή")
            saved_url=page.url
            stop_server(server)
            server, _ = start_server(temp / "data", urlsplit(url).port)
            page.reload()
            expect(page.locator('[data-field="personal"]')).to_have_value("Το μήκος επηρεάζει την περίοδο.")
            expect(page.locator("html")).to_have_attribute("data-font","spaced")
            expect(page.locator("html")).to_have_attribute("data-image-light", "invert")
            page.locator('[data-action="expand"]').click()
            expect(page.locator("#reader-preview-zoom")).to_have_value("200")
            page.keyboard.press("Escape")
            note_id=saved_url.split("/")[-1]
            page.locator(".account-button").click()
            page.locator("[data-logout]").click()
            expect(page.locator("#login-form")).to_be_visible()
            page.goto(saved_url)
            expect(page.locator("#login-form")).to_be_visible()
            for suffix in ("", "/original", "/preview"):
                assert page.request.get(f"{url}/api/notes/{note_id}{suffix}").status == 401
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator('[data-sample="1"]').click()
            expect(page.locator(".reader-heading h1")).to_have_text("Η παράγωγος συνάρτησης")
            check_board_and_focus(page)
            check_study_tools(page)
            check_accessibility_preferences(page)
            check_speech_controls(page)
            page.locator('[data-action="save"]').first.click()
            expect(page.locator('[data-feedback="save"]')).to_contain_text("αποθηκεύτηκαν")
            # A newly saved photo starts analysis once. Reopening a saved note
            # leaves the existing result alone. Use an isolated provider response.
            page.locator(".reader-back").click()
            expect(page.locator("[data-new-note]")).to_be_visible()
            def configured_session(route):
                response = route.fetch()
                route.fulfill(response=response, json={**response.json(), "configured": True, "aiProvider": "OpenAI"})
            page.route("**/api/session", configured_session)
            page.reload()
            calls = []
            def analyzed_photo(route):
                note_url = route.request.url.rsplit("/", 1)[0]
                saved = page.request.get(note_url).json()
                calls.append(route.request.post_data_json)
                route.fulfill(json={**saved, "transcription": "Κείμενο", "regions": [
                    {"text": "Κείμενο", "left": .2, "top": .2, "right": .4, "bottom": .3}
                ]})
            page.route("**/api/notes/*/analyze", analyzed_photo)
            upload(ROOT / "examples" / "pendulum.jpg", "Αυτόματη ανάγνωση")
            toggle = page.locator("#board-toggle")
            toggle.press("Enter")
            expect(page.locator("#board-text-overlay .board-label")).to_have_text("Κείμενο")
            toggle.press("Space")
            expect(page.locator("#board-text-overlay")).to_be_hidden()
            page.reload()
            expect(page.locator(".reader-preview img")).to_be_visible()
            assert len(calls) == 1
            assert not errors, errors
            browser.close()
            print("Browser flow passed: authentication, samples, uploads, persistence, keyboard, mobile, and accessibility preferences.")
        finally:
            stop_server(server)


if __name__ == "__main__":
    run()
