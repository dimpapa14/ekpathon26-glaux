"""Run with the path to the official axe-core distribution's axe.min.js."""
import json
import base64
import os
import sys
import pymupdf
import tempfile
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from browser_flow import start_server, stop_server

AXE = Path(sys.argv[1]).read_text()
PROFILES = ["default", "albinism", "color-vision", "dyslexia", "adhd", "low-vision"]


def check_tab_order(page):
    # Include each enabled, visible native control in the current modal or page.
    count = page.evaluate("""() => {
      const scope = document.querySelector('dialog[open]') || document;
      window.auditTargets = [...scope.querySelectorAll('button, a[href], input, select, textarea, summary, [tabindex]')]
        .filter(el => el.tabIndex >= 0 && !el.matches(':disabled') && el.checkVisibility() &&
          !el.closest('[inert]') && !el.closest('details:not([open]) > :not(summary)'));
      window.auditSeen = new Set();
      return auditTargets.length;
    }""")
    for key in ("Tab", "Shift+Tab"):
        page.evaluate("auditSeen.clear(); void 0")
        for _ in range(count * 2 + 10):
            page.keyboard.press(key)
            if page.evaluate("auditSeen.add(document.activeElement); auditTargets.every(el => auditSeen.has(el))"):
                break
        else:
            break
    return page.evaluate("auditTargets.filter(el => !auditSeen.has(el)).map(el => el.outerHTML.slice(0,110))")


def run(page, url):
    failures = []
    def audit(name):
        if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
            failures.append((name, "horizontal overflow"))
        missing = check_tab_order(page)
        if missing:
            failures.append((name, "Tab", missing))
        result = page.evaluate("""async () => {
          const r = await axe.run(document, {runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']},
            resultTypes:['violations','incomplete','passes']});
          return {violations:r.violations.map(v=>[v.id,v.nodes.map(n=>[n.target,n.any[0]?.data])]),
            manual:r.incomplete.filter(v=>v.id==='color-contrast').flatMap(v=>v.nodes.map(n=>n.target)),
            contrasts:r.passes.filter(v=>v.id==='color-contrast').flatMap(v=>v.nodes.map(n=>n.any[0]?.data?.contrastRatio)).filter(Number.isFinite)};

        }""")
        if result["violations"]:
            failures.append((name, "WCAG", result["violations"]))
        # axe cannot sample some image-adjacent text. These components have opaque
        # backing surfaces. Resolve the actual CSS colors and apply WCAG luminance.
        ratios = page.evaluate("""targets => {
          const ctx=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
          function pixel(color) {
            ctx.clearRect(0,0,1,1); ctx.fillStyle=color; ctx.fillRect(0,0,1,1);
            return [...ctx.getImageData(0,0,1,1).data];
          }
          function luminance(rgb) {
            const v=rgb.slice(0,3).map(n=>n/255).map(n=>n<=0.04045?n/12.92:((n+0.055)/1.055)**2.4);
            return v[0]*0.2126+v[1]*0.7152+v[2]*0.0722;
          }
          const theme=getComputedStyle(document.documentElement);
          const pairs=[];
          for(const name of ['--control-line','--focus']){
            for(const surface of ['--surface','--canvas']){
              const a=luminance(pixel(theme.getPropertyValue(name).trim()));
              const b=luminance(pixel(theme.getPropertyValue(surface).trim()));
              pairs.push([name+' on '+surface,(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05),3]);
            }
          }
          return pairs.concat(targets.map(([selector])=>{
            const el=document.querySelector(selector);
            let ancestor=el;
            while(ancestor && pixel(getComputedStyle(ancestor).backgroundColor)[3]===0) ancestor=ancestor.parentElement;
            const bg=ancestor && pixel(getComputedStyle(ancestor).backgroundColor);
            const fg=pixel(getComputedStyle(el,el.matches(':placeholder-shown')?'::placeholder':null).color);
            if(!bg || bg[3]!==255 || fg[3]!==255) return [selector,0,4.5];
            const a=luminance(fg), b=luminance(bg);
            return [selector,(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05),4.5];
          }));
        }""", result["manual"])
        for selector, ratio, threshold in ratios:
            if ratio < threshold:
                failures.append((name, "contrast", selector, ratio))
        for threshold in (3, 4.5):
            measured = [ratio for _, ratio, minimum in ratios if minimum == threshold]
            if measured:
                print(name, "threshold", threshold, "lowest", round(min(measured), 2), flush=True)
        print(name, "problems" if missing or result["violations"] else "passed", flush=True)

    page.goto(url)
    expect(page.locator("#email")).to_be_visible()
    page.add_script_tag(content=AXE)
    def profile(key):
        page.evaluate("""async key => { const prefs=await import('/preferences.js');
          if(key==='default') prefs.resetReadingPreferences(); else prefs.applyReadingProfile(key); }""", key)
    def profiles(view):
        for key in PROFILES:
            profile(key)
            audit(view + "/" + key)
        profile("default")
    profiles("login")
    page.locator("[data-demo]").press("Enter")
    expect(page.locator(".notes-grid")).to_be_visible()
    profiles("library")
    for selector in ("[data-new-course]", "[data-new-note]", ".account-button"):
        page.locator(selector).press("Enter")
        profiles(selector)
        page.keyboard.press("Escape")
    page.locator(".note-tile").first.press("Enter")
    expect(page.locator("#ai-quiz")).to_be_visible()
    page.locator("#board-toggle").click()
    page.locator("#ai-quiz summary").press("Enter")
    page.locator('[data-jump="ai-quiz"]').press("Enter")
    expect(page.locator("#ai-quiz summary")).to_be_focused()
    profiles("reader")
    page.locator('[data-action="edit"]').press("Enter")
    audit("edit-transcription")
    page.locator('[data-action="edit"]').press("Enter")
    page.locator('[data-action="expand"]').press("Enter")
    profiles("image-zoom")
    page.keyboard.press("Escape")
    page.locator("#prefs-button").press("Enter")
    expect(page.locator(".advanced-settings")).not_to_have_attribute("open", "")
    tile = page.locator('[data-shortcut="contrast"]')
    tile.press("Space")
    expect(tile).to_have_attribute("aria-pressed","true")
    page.locator('[data-shortcut="voiceControl"]').press("Space")
    audit("voice-control-settings")
    page.locator('[data-done]').press("Enter")
    audit("voice-control-header")
    page.locator("#prefs-button").press("Enter")
    page.locator('[data-shortcut="voiceControl"]').press("Space")
    profiles("basic-settings")
    page.locator(".advanced-settings summary").press("Enter")
    profiles("advanced-settings")
    page.keyboard.press("Escape")
    expect(page.locator("#prefs-button")).to_be_focused()
    # A real multi-page upload exposes controls which are absent on the demo samples.
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50,50), "Accessible lecture")
        doc.new_page()
        data = base64.b64encode(doc.tobytes()).decode()
    library = page.request.get(url + "/api/library").json()
    uploaded = page.request.post(url + "/api/notes", headers={"Origin": url}, data={
        "course_id": library["courses"][0]["id"], "title": "Δοκιμή PDF", "date": "2026-11-28",
        "filename": "lecture.pdf", "data": data,
    })
    assert uploaded.ok, uploaded.text()
    page.goto(url + "/#note/" + str(uploaded.json()["id"]))
    crop = page.locator('[data-action="crop"]')
    if not crop.is_visible():
        page.locator(".source-tools > summary").press("Enter")
    expect(crop).to_be_enabled()
    crop.press("Enter")
    profiles("pdf-crop")
    page.locator('[data-action="next"]').press("Enter")
    expect(page.locator("#reader-page")).to_have_value("2")
    # Populate an answered quiz, without contacting an external AI service.
    note_url = url + "/api/notes/" + str(uploaded.json()["id"])
    fixture = page.request.get(note_url).json()
    questions = ["Τι βλέπεις;", "Πού φαίνεται;", "Πώς το εξηγείς;"]
    answers = ["Στο σχήμα."] * 3
    fixture.update(quiz={"questions": questions, "answers": answers, "evaluations": [
        {"verdict": "σωστή", "feedback": "Η απάντηση συμφωνεί με το σχήμα."} for _ in questions
    ]}, study_data=json.dumps({"quizAnswers": dict(zip(questions, answers))}))
    page.route(note_url, lambda route: route.fulfill(json=fixture))
    session = page.request.get(url + "/api/session").json()
    page.route(url + "/api/session", lambda route: route.fulfill(json={**session, "configured": True, "aiProvider": "Gemini"}))
    page.reload()
    page.add_script_tag(content=AXE)
    page.locator("#ai-quiz summary").press("Enter")
    expect(page.locator('[data-action="grade"]')).to_be_enabled()
    profiles("quiz-feedback")
    # Generating questions replaces the focused trigger with the first answer.
    fixture["transcription"] = "Δοκιμαστικό κείμενο μαθήματος."
    fixture["study_data"] = "{}"
    page.route(note_url, lambda route: route.fulfill(json={**fixture, "quiz": {}}))
    page.route(note_url + "/quiz", lambda route: route.fulfill(json=fixture))
    page.reload()
    page.locator("#ai-quiz summary").press("Enter")
    page.locator('[data-action="quiz"]').press("Enter")
    expect(page.locator("#quiz-answer-0")).to_be_focused()
    page.keyboard.press("Tab")
    expect(page.locator("#quiz-answer-1")).to_be_focused()
    if failures:
        for failure in failures:
            print(failure)
        raise SystemExit(1)


with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
    server, url = start_server(Path(directory))
    try:
        browser = pw.chromium.launch()
        run(browser.new_page(viewport={"width": int(os.getenv("AUDIT_WIDTH","1280")), "height": 900}), url)
        browser.close()
    finally:
        stop_server(server)
