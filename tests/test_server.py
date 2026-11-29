import base64
import io
import json
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pymupdf
from PIL import Image, ImageDraw

from analysis import AnalysisError
from greek_speech import OpenAIVoice
from server import DEMO_EMAIL, DEMO_PASSWORD, ApiError, Application, Handler, password_hash


class MemoryConnection:
    def __init__(self, incoming):
        self.incoming = incoming
        self.outgoing = io.BytesIO()

    def makefile(self, *args):
        return io.BytesIO(self.incoming)

    def sendall(self, data):
        self.outgoing.write(data)

    def settimeout(self, timeout):
        pass


class TestHandler(Handler):
    def log_message(self, format, *args):
        pass


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = io.BytesIO()
        Image.new("RGB", (40, 30), "white").save(data, format="PNG")
        cls.png = data.getvalue()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.public = self.root / "public"
        self.public.mkdir()
        (self.public / "index.html").write_text("<h1>Οι σημειώσεις μου</h1>", encoding="utf-8")
        self.examples = self.root / "examples"
        self.host = "127.0.0.1:8000"
        self.origin = f"http://{self.host}"
        self.app = self.make_app()

    def make_app(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
            return Application(self.root / "data", self.public, self.examples)

    def request(self, method, path, body=None, cookie=None, headers=None):
        request_headers = {"Host": self.host}
        if cookie:
            request_headers["Cookie"] = cookie
        payload = b""
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers.update({
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
                "Origin": self.origin,
                "Sec-Fetch-Site": "same-origin",
            })
        request_headers.update(headers or {})
        head = f"{method} {path} HTTP/1.1\r\n"
        head += "".join(f"{name}: {value}\r\n" for name, value in request_headers.items())
        connection = MemoryConnection(f"{head}\r\n".encode("ascii") + payload)
        server = SimpleNamespace(app=self.app, allowed_hosts={self.host}, public_host=getattr(self, "public_host", None),
                                 public_origin=getattr(self, "public_origin", None))
        TestHandler(connection, ("127.0.0.1", 12345), server)
        response = HTTPResponse(MemoryConnection(connection.outgoing.getvalue()))
        response.begin()
        data = response.read()
        if response.getheader("Content-Type", "").startswith("application/json"):
            data = json.loads(data)
        return response, data

    def login(self, email=DEMO_EMAIL, password=DEMO_PASSWORD):
        response, body = self.request("POST", "/api/login", {"email": email, "password": password})
        self.assertEqual(response.status, 200, body)
        return response.getheader("Set-Cookie").split(";", 1)[0]

    def new_note(self, cookie, course_id=None):
        if course_id is None:
            response, course = self.request("POST", "/api/courses", {"name": "Μαθηματικά"}, cookie)
            self.assertEqual(response.status, 201, course)
            course_id = course["id"]
        return self.request(
            "POST", "/api/notes",
            {
                "course_id": course_id, "title": "Η παράγωγος", "date": "2026-11-25",
                "unit": "Ενότητα 1", "filename": "παράγωγος.png",
                "data": base64.b64encode(self.png).decode("ascii"),
            },
            cookie,
        )

    def test_pdf_pages_restore_edits_and_extract_only_the_selected_page(self):
        cookie = self.login()
        _, course = self.request("POST", "/api/courses", {"name": "PDF"}, cookie)
        with pymupdf.open() as doc:
            doc.new_page().insert_text((60, 60), "Heat")
            doc.new_page().insert_text((60, 60), "Sound")
            doc.new_page()
            source = base64.b64encode(doc.tobytes()).decode()
        _, note = self.request("POST", "/api/notes", dict(course_id=course["id"], title="Lecture",
                               date="2026-11-28", filename="lecture.pdf", data=source), cookie)
        path = "/api/notes/" + str(note["id"])
        self.assertEqual(note["transcription"], "Heat")
        _, edited = self.request("PATCH", path, dict(version=note["version"], transcription="Edited heat",
                                explanation="Page one", personal="Note-wide"), cookie)
        def turn(note, page):
            response, result = self.request("POST", path + "/page", dict(version=note["version"], page=page), cookie)
            self.assertEqual(response.status, 200, result)
            return result
        second = turn(edited, 2)
        self.assertEqual((second["transcription"], second["explanation"], second["personal"]),
                         ("Sound", "", "Note-wide"))
        self.assertEqual(self.request("POST", path + "/page", dict(version=edited["version"], page=3),
                                      cookie)[0].status, 409)
        empty = turn(second, 3)
        self.assertEqual(empty["transcription"], "")
        first = turn(empty, 1)
        self.assertEqual((first["transcription"], first["explanation"]), ("Edited heat", "Page one"))

    def test_live_archive_retries_are_idempotent_and_separate_from_note_edits(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}/live-text"
        body = {"batch_id": "test-batch", "text": "Αρχή " + "α" * 15000 + " τέλος"}
        self.assertEqual(self.request("GET", path)[0].status, 401)
        for _ in range(2):
            self.assertEqual(self.request("POST", path, body, cookie)[0].status, 200)
        self.assertEqual(self.request("GET", path, cookie=cookie)[1]["entries"], [body])
        self.assertEqual(self.request("POST", path, {**body, "text":"Άλλο"}, cookie)[0].status, 409)
        self.assertEqual(self.request("GET", path.rsplit("/", 1)[0], cookie=cookie)[1]["version"], note["version"])

    def test_chat_uses_saved_lesson_and_recent_turns_only(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        _, note = self.request("PATCH", path, {"version": note["version"], "explanation": "Η περίοδος αυξάνεται.",
                                                "personal": "ιδιωτικό"}, cookie)
        history = [{"question": "Τι αλλάζει;", "answer": "Η περίοδος."}]
        body = {"version": note["version"], "question": "Γιατί;", "history": history, "simple": True}
        with patch("server.lesson_answer", return_value="Απάντηση") as model:
            self.assertEqual(self.request("POST", path + "/chat", body)[0].status, 401)
            self.assertEqual(self.request("POST", path + "/chat", {**body, "history": history * 7}, cookie)[0].status, 400)
            self.assertEqual(self.request("POST", path + "/chat", {**body, "version": 99}, cookie)[0].status, 409)
            response, result = self.request("POST", path + "/chat", body, cookie)
            self.assertEqual((response.status, result), (200, {"answer": "Απάντηση"}))
            material, turns, question, simple = model.call_args.args
            self.assertEqual(material["explanation"], note["explanation"])
            self.assertNotIn("personal", material)
            self.assertEqual((turns, question, simple), (history, "Γιατί;", True))
            self.assertEqual(model.call_count, 1)

    def test_simple_reading_is_cached_and_source_edits_invalidate_it(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        _, note = self.request("PATCH", path, {"version": note["version"], "explanation": "Υλικό"}, cookie)
        payload = {"version": note["version"]}
        self.assertEqual(self.request("POST", path + "/simple", payload)[0].status, 401)
        with patch("server.simple_explanation", return_value="Απλή ιδέα.\nΔεύτερη ιδέα.") as simplify:
            for _ in range(2):
                reply, result = self.request("POST", path + "/simple", payload, cookie)
                self.assertEqual(reply.status, 200)
                self.assertEqual(result["text"], simplify.return_value)
            simplify.assert_called_once_with({"explanation": "Υλικό", "transcription": "", "diagram": ""})
            _, changed = self.request("PATCH", path, {**payload, "explanation": "Άλλη έννοια"}, cookie)
            self.assertEqual(changed["simple_text"], "")
            self.assertEqual(self.request("POST", path + "/simple", payload, cookie)[0].status, 409)

    def test_delete_note_and_course(self):
        cookie = self.login()
        _, course = self.request("POST", "/api/courses", {"name": "Διαγραφή"}, cookie)
        course_path = f"/api/courses/{course['id']}"
        _, note = self.new_note(cookie, course["id"])
        note_path = f"/api/notes/{note['id']}"
        for path, body in ((course_path, {"noteCount": 1}), (note_path, {"version": note["version"]})):
            self.assertEqual(self.request("DELETE", path, body)[0].status, 401)
            self.assertEqual(self.request("DELETE", path, body, cookie, {"Origin":"https://example.org"})[0].status, 403)
        self.assertEqual(self.request("DELETE", course_path, {"noteCount": 0}, cookie)[0].status, 409)
        self.assertEqual(self.request("DELETE", note_path, {"version": 99}, cookie)[0].status, 409)
        self.assertEqual(self.request("DELETE", note_path, {"version": 1}, cookie)[0].status, 200)
        _, replacement = self.new_note(cookie, course["id"])
        self.assertNotEqual(replacement["id"], note["id"])
        self.assertEqual(self.request("DELETE", course_path, {"noteCount": 1}, cookie)[0].status, 200)
        self.assertEqual(self.request("GET", f"/api/notes/{replacement['id']}/original", cookie=cookie)[0].status, 404)
        self.assertEqual(self.request("GET", note_path, cookie=cookie)[0].status, 404)

    def test_board_perspective_preview_matches_analysis_and_preserves_original(self):
        photo = Image.new("RGB", (640, 480), "#686868")
        draw = ImageDraw.Draw(photo)
        draw.polygon([(110, 70), (579, 127), (536, 410), (65, 342)], fill="white")
        draw.line([(111, 117), (569, 173)], fill="black", width=5)
        encoded = io.BytesIO()
        photo.save(encoded, format="PNG")
        self.png = encoded.getvalue()
        cookie = self.login()
        _, note = self.new_note(cookie)
        self.assertTrue(note["canStraighten"])
        self.assertTrue(note["straightened"])
        path = f"/api/notes/{note['id']}"
        _, full = self.request("GET", path + "/preview?straightened=0", cookie=cookie)
        _, uploaded_preview = self.request("GET", path + "/preview", cookie=cookie)
        self.assertNotEqual(uploaded_preview, full)
        results = dict(questions=["Α;", "Β;", "Γ;"], transcription="x", diagram="x", explanation="x",
                       language="el", regions=[dict(text="x", left=.4, top=.4, right=.5, bottom=.5)],
                       boardCorners=[dict(x=x/639, y=y/479) for x, y in
                                     [(110, 70), (579, 127), (536, 410), (65, 342)]])
        calls = []
        def provider(name, instructions, fields, content):
            jpeg = base64.b64decode(content[0]["image_url"].split(",")[1])
            calls.append((name, jpeg))
            if name == "board_location":
                return {"boardCorners": results["boardCorners"], "writingBounds": [results["regions"][0]]}
            if name == "crop_coverage":
                return {"complete": True, "writingBounds": [results["regions"][0]]}
            return {k: v for k, v in results.items() if k != "boardCorners"} | {"questions": ["Α;"]}

        with patch("analysis._request", side_effect=provider):
            response, updated = self.request("POST", path + "/analyze", {}, cookie)
            self.assertEqual(response.status, 200, updated)
            self.assertEqual(updated["transcription"], "x")
            self.assertFalse(updated["quiz"].get("questions"))
            self.assertTrue(updated["straightened"])
            self.assertAlmostEqual(updated["regions"][0]["left"], .4, delta=.001)
            _, preview = self.request("GET", path + "/preview", cookie=cookie)
            self.assertEqual(preview, uploaded_preview)
            self.assertEqual(calls, [("handwritten_notes", preview)])
            for body, expected in [({"straightened": True}, preview), ({"straightened": False}, full)]:
                calls.clear()
                self.assertEqual(self.request("POST", path + "/analyze", body, cookie)[0].status, 200)
                self.assertEqual(calls, [("handwritten_notes", expected)])
            calls.clear()
            self.assertEqual(self.request("POST", path + "/analyze", {"findBoard": True}, cookie)[0].status, 200)
            _, preview = self.request("GET", path + "/preview", cookie=cookie)
            self.assertEqual(calls, [("board_location", full), ("crop_coverage", full), ("handwritten_notes", preview)])
        with Image.open(io.BytesIO(preview)) as board:
            self.assertTrue(465 <= board.width <= 485 and 275 <= board.height <= 300)
            # A sloping line parallel to the board's top edge should now be level.
            heights = []
            for x in (20, board.width - 20):
                heights.append(min(range(20, 70), key=lambda y: board.getpixel((x, y))[0]))
            self.assertLess(abs(heights[0] - heights[1]), 6)
        results = dict(questions=["Α;", "Β;", "Γ;"], regions=[], transcription="x", diagram="x",
                       explanation="x", language="el")
        with patch("server.analyze_image", return_value=results) as model:
            _, plain = self.request("GET", path + "/preview?straightened=0", cookie=cookie)
            _, updated = self.request("POST", path + "/analyze", {"straightened": False}, cookie)
            self.assertFalse(updated["straightened"])
            self.assertEqual(model.call_args.args[0], plain)
        _, original = self.request("GET", path + "/original", cookie=cookie)
        self.assertEqual(original, self.png)

    def test_board_location_failure_does_not_block_upload_or_repeat_during_analysis(self):
        cookie = self.login()
        results = dict(questions=[], regions=[], transcription="x", diagram="x", explanation="x", language="el")
        with patch("server.locate_photo_board", side_effect=AnalysisError("Δεν απάντησε ο πάροχος.")) as locate:
            response, note = self.new_note(cookie)
            self.assertEqual(response.status, 201, note)
            self.assertFalse(note["straightened"])
            path = f"/api/notes/{note['id']}"
            with patch("server.analyze_image", return_value=results):
                response, updated = self.request("POST", path + "/analyze", {}, cookie)
            self.assertEqual(response.status, 200, updated)
            self.assertEqual(updated["transcription"], "x")
            locate.assert_called_once()
        _, original = self.request("GET", path + "/original", cookie=cookie)
        self.assertEqual(original, self.png)

    def test_upload_crops_notebook_and_open_book_when_no_board_is_found(self):
        cookie = self.login()
        _, course = self.request("POST", "/api/courses", {"name": "Χειρόγραφες σημειώσεις"}, cookie)
        photo = Image.new("RGB", (800, 1000), "#4a3c32")
        draw = ImageDraw.Draw(photo)
        draw.rectangle((320, 380, 480, 700), fill="#eee9df")
        draw.text((345, 420), "f(x)=x²", fill="black")
        draw.text((419, 422), "x=3", fill="black")
        encoded = io.BytesIO()
        photo.save(encoded, format="PNG")
        self.png = encoded.getvalue()
        for kind, left, right in (("notebook", .40, .50), ("book", .40, .60)):
            with self.subTest(kind=kind):
                points = [dict(x=x, y=y) for x, y in ((left, .38), (right, .38), (right, .70), (left, .70))]
                bounds = [dict(left=.43, right=.49, top=.41, bottom=.46)]
                if kind == "book":
                    bounds.append(dict(left=.52, right=.58, top=.41, bottom=.46))
                with (patch("server.configured", return_value=True),
                      patch("analysis.detect_corners", return_value=[]),
                      patch("analysis.detect_page_corners", return_value=[]),
                      patch("analysis._request", side_effect=[{"materialKind": kind, "boardCorners": points,
                            "writingBounds": bounds, "proposalFitsWriting": False},
                            {"complete": True, "writingBounds": bounds}]) as model):
                    response, note = self.new_note(cookie, course["id"])
                self.assertEqual(response.status, 201, note)
                self.assertTrue(note["straightened"])
                self.assertEqual([call.args[0] for call in model.call_args_list], ["board_location", "crop_coverage"])
                path = f"/api/notes/{note['id']}"
                _, jpeg = self.request("GET", path + "/preview", cookie=cookie)
                with Image.open(io.BytesIO(jpeg)) as preview:
                    self.assertAlmostEqual(preview.width, 800 * (right - left), delta=2)
                    self.assertAlmostEqual(preview.height, 320, delta=2)
                _, original = self.request("GET", path + "/original", cookie=cookie)
                self.assertEqual(original, self.png)

    def test_analysis_retries_original_when_automatic_crop_loses_text(self):
        cookie = self.login()
        corners = [[.34, .50], [.51, .50], [.52, .80], [.34, .80]]
        with patch("server.locate_photo_board", return_value=(corners, "notes")):
            _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        _, cropped = self.request("GET", path + "/preview", cookie=cookie)
        _, original_preview = self.request("GET", path + "/preview?straightened=0", cookie=cookie)
        missing = dict(questions=[], regions=[], transcription="[δεν εντοπίστηκε κείμενο]",
                       diagram="x", explanation="x", language="el")
        region = dict(text="x", left=.39, top=.43, right=.48, bottom=.47)
        recovered = dict(missing, transcription="x", regions=[region])
        with patch("server.analyze_image", return_value=missing) as model:
            response, manual = self.request("POST", path + "/analyze",
                                            {"crop": [.10, .10, .90, .90]}, cookie)
            self.assertEqual(response.status, 200, manual)
            self.assertFalse(manual["cropFallback"])
            model.assert_called_once()
        with patch("server.analyze_image", side_effect=[missing, recovered]) as model:
            response, updated = self.request("POST", path + "/analyze", {}, cookie)
        self.assertEqual(response.status, 200, updated)
        self.assertEqual([call.args[0] for call in model.call_args_list], [cropped, original_preview])
        self.assertTrue(updated["cropFallback"])
        self.assertFalse(updated["canStraighten"])
        self.assertFalse(updated["straightened"])
        self.assertEqual(updated["transcription"], "x")
        self.assertEqual(updated["regions"], [region])
        _, final_preview = self.request("GET", path + "/preview", cookie=cookie)
        self.assertEqual(final_preview, original_preview)

    def test_two_images_keep_separate_material_with_shared_chat_context(self):
        cookie = self.login()
        _, first = self.new_note(cookie)
        path = f"/api/notes/{first['id']}"
        _, first = self.request("PATCH", path, {"version": first["version"], "transcription": "Πρώτος πίνακας",
                                               "explanation": "Πρώτη εξήγηση", "material_type": "board",
                                               "personal": "Κοινές σημειώσεις"}, cookie)
        second_file = io.BytesIO()
        Image.new("RGB", (50, 45), "blue").save(second_file, "PNG")
        second_bytes = second_file.getvalue()
        body = {"version": first["version"], "filename": "δεύτερη.png", "notebook": True,
                "data": base64.b64encode(second_bytes).decode()}
        self.assertEqual(self.request("POST", path + "/images", body)[0].status, 401)
        response, second = self.request("POST", path + "/images", body, cookie)
        self.assertEqual(response.status, 201, second)
        self.assertEqual((second["page"], second["pages"], second["material_type"]), (2, 2, "notes"))
        self.assertEqual(second["transcription"], "")
        self.assertEqual(second["personal"], first["personal"])
        self.assertEqual(self.request("GET", path + "/original?page=1", cookie=cookie)[1], self.png)
        self.assertEqual(self.request("GET", path + "/original?page=2", cookie=cookie)[1], second_bytes)
        with patch("server.lesson_answer", return_value="Απάντηση") as answer:
            response, _ = self.request("POST", path + "/chat", {"version": second["version"], "question":"Τι έγραφε πριν;"}, cookie)
            self.assertEqual(response.status, 200)
            self.assertEqual(answer.call_args.args[0]["images"][0]["transcription"], "Πρώτος πίνακας")
        recognized = dict(transcription="Δεύτερη μεταγραφή", explanation="Δεύτερη εξήγηση", diagram="Δεύτερο σχήμα",
                          language="el", questions=[], regions=[])
        with patch("server.analyze_image", return_value=recognized) as analyze:
            response, second = self.request("POST", path + "/analyze", {"page": 2, "version": second["version"]}, cookie)
            self.assertEqual(response.status, 200, second)
            self.assertEqual(analyze.call_args.args[0], self.request("GET", path + "/preview?page=2", cookie=cookie)[1])
        _, first_again = self.request("POST", path + "/page", {"page": 1, "version": second["version"]}, cookie)
        self.assertEqual(first_again["explanation"], "Πρώτη εξήγηση")
        self.assertEqual(first_again["material_type"], "board")
        history = [{"question": "Τι έγραφε πριν;", "answer": "Απάντηση"}]
        with patch("server.lesson_answer", return_value="Και τα δύο") as answer:
            response, _ = self.request("POST", path + "/chat", {"version": first_again["version"],
                    "question":"Σύγκρινε τα δύο", "history": history}, cookie)
            self.assertEqual(response.status, 200)
            material, recent = answer.call_args.args[:2]
            self.assertEqual((material["active_image"], recent), (1, history))
            self.assertEqual([item["explanation"] for item in material["images"]], ["Πρώτη εξήγηση", "Δεύτερη εξήγηση"])
        _, second_again = self.request("POST", path + "/page", {"page": 2, "version": first_again["version"]}, cookie)
        self.assertEqual(second_again["transcription"], "Δεύτερη μεταγραφή")
        current = second_again
        self.assertEqual(current["image_limit"], 15)
        for index in range(3, 16):
            photo = io.BytesIO()
            Image.new("RGB", (40 + index, 30), "white").save(photo, "PNG")
            upload = {**body, "version": current["version"], "filename": f"εικόνα-{index}.png",
                      "data": base64.b64encode(photo.getvalue()).decode()}
            response, current = self.request("POST", path + "/images", upload, cookie)
            self.assertEqual(response.status, 201, current)
            self.assertEqual((current["page"], current["pages"]), (index, index))
            _, original = self.request("GET", path + f"/original?page={index}", cookie=cookie)
            self.assertEqual(original, photo.getvalue())
        response, error = self.request("POST", path + "/images", {**body, "version": current["version"]}, cookie)
        self.assertEqual(response.status, 422, error)
        self.assertIn("15", error["error"])
        with patch("server.lesson_answer", return_value="Απάντηση") as answer:
            response, _ = self.request("POST", path + "/chat", {"version": current["version"], "question": "Σύνοψη"}, cookie)
            self.assertEqual(response.status, 200)
            context = answer.call_args.args[0]
            self.assertEqual(context["active_image"], 15)
            self.assertEqual([image["image"] for image in context["images"]], list(range(1, 16)))
        _, image = self.request("POST", path + "/page", {"page": 2, "version": current["version"]}, cookie)
        self.assertEqual(image["transcription"], "Δεύτερη μεταγραφή")

    def test_existing_second_image_survives_storage_migration(self):
        cookie = self.login()
        _, first = self.new_note(cookie)
        path = f"/api/notes/{first['id']}"
        body = {"version": first["version"], "filename": "δεύτερη.png", "data": base64.b64encode(self.png).decode()}
        _, second = self.request("POST", path + "/images", body, cookie)
        with self.app.database() as db:
            db.execute("ALTER TABLE note_images RENAME TO indexed_images")
            db.execute("""CREATE TABLE note_images (note_id INTEGER PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
                         mime TEXT NOT NULL, data BLOB NOT NULL, camera_transfer TEXT)""")
            db.execute("INSERT INTO note_images SELECT note_id, mime, data, camera_transfer FROM indexed_images")
            db.execute("DROP TABLE indexed_images")
        self.app = self.make_app()
        self.assertEqual(self.request("GET", path + "/original?page=2", cookie=cookie)[1], self.png)
        response, third = self.request("POST", path + "/images", {**body, "version": second["version"]}, cookie)
        self.assertEqual(response.status, 201, third)
        self.assertEqual(third["page"], 3)

    def test_uncertain_model_crop_keeps_photo_and_text(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        region = dict(text="x", left=.1, top=.1, right=.2, bottom=.2)
        for points in ([], [(.5,.5), (.9,.5), (.9,.9), (.5,.9)],
                       [(0,0), (1,1), (1,0), (0,1)]):
            with self.subTest(points=points):
                results = dict(questions=["Α;", "Β;", "Γ;"], transcription="x", diagram="x",
                               explanation="x", language="el", regions=[region],
                               boardCorners=[dict(x=x, y=y) for x, y in points])
                with patch("analysis._request", side_effect=[
                    {"boardCorners": results.pop("boardCorners"), "writingBounds": [region]}, results,
                ]):
                    response, updated = self.request("POST", path + "/analyze", {"findBoard": True}, cookie)
                self.assertEqual(response.status, 200, updated)
                self.assertFalse(updated["canStraighten"])
                self.assertEqual(updated["regions"], [region])

    def test_session_cookie_and_same_origin(self):
        root, data = self.request("GET", "/")
        self.assertEqual(root.status, 200)
        self.assertIn("Οι σημειώσεις μου".encode(), data)
        for headers in ({"Host": "foreign.example"}, {"Origin": "https://foreign.example"},
                        {"Sec-Fetch-Site": "same-site"}, {"Content-Type": "text/plain"}):
            with self.subTest(headers=headers):
                response, _ = self.request(
                    "POST", "/api/login", {"email": DEMO_EMAIL, "password": DEMO_PASSWORD}, headers=headers,
                )
                self.assertIn(response.status, (400, 403, 415))
                self.assertIsNone(response.getheader("Set-Cookie"))
        response, _ = self.request("POST", "/api/login", {"email": DEMO_EMAIL, "password": "λάθος"})
        self.assertEqual(response.status, 401)
        response, _ = self.request("POST", "/api/login", {"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
        header = response.getheader("Set-Cookie")
        self.assertIn("HttpOnly", header)
        self.assertIn("SameSite=Strict", header)
        cookie = header.split(";", 1)[0]
        response, session = self.request("GET", "/api/session", cookie=cookie)
        self.assertEqual(session["user"], {"name": "Άννα", "email": DEMO_EMAIL})
        response, _ = self.request("POST", "/api/logout", {}, cookie)
        self.assertIn("Max-Age=0", response.getheader("Set-Cookie"))
        response, body = self.request("GET", "/api/session", cookie=cookie)
        self.assertIsNone(body["user"])

    def test_camera_https_and_account_scope(self):
        self.host = self.public_host = "laptop.example.ts.net"
        self.origin = self.public_origin = "https://" + self.host
        credentials = {"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
        response, _ = self.request("POST", "/api/login", credentials)
        self.assertIn("; Secure", response.getheader("Set-Cookie"))
        response, _ = self.request("POST", "/api/login", credentials, headers={"Origin": "http://" + self.host})
        self.assertEqual(response.status, 403)
        self.assertEqual(self.request("GET", "/api/camera")[0].status, 401)
        cookie = self.login()
        course = self.request("POST", "/api/courses", {"name":"Δοκιμή κινητού"}, cookie)[1]
        request = self.request("POST", "/api/camera", {"course_id":course["id"]}, cookie)[1]
        key = request["id"]
        self.assertEqual(self.request("POST", "/api/camera", {"course_id":course["id"]}, cookie)[0].status, 409)
        with self.app.database() as db:
            self.assertIsNone(self.app.camera_row(db, -1))
        self.request("DELETE", "/api/camera/" + key, cookie=cookie)
        self.assertEqual(self.request("GET", "/api/camera/" + key, cookie=cookie)[0].status, 410)

    def test_speech_requires_authentication_and_an_installed_voice(self):
        payload = {"text": "Καλημέρα"}
        response, _ = self.request("POST", "/api/speech", payload)
        self.assertEqual(response.status, 401)
        cookie = self.login()
        _, session = self.request("GET", "/api/session", cookie=cookie)
        self.assertIs(session["greekSpeech"], False)
        response, body = self.request("POST", "/api/speech", payload, cookie)
        self.assertEqual(response.status, 503)
        self.assertIn("error", body)

    def test_speech_validates_text_and_returns_a_wav(self):
        frames = b"\x00\x01\x00\x02"
        socket = Mock()
        self.app.greek_speech = OpenAIVoice("test")
        connect = patch("greek_speech.websocket.create_connection", return_value=socket)
        connect.start()
        self.addCleanup(connect.stop)
        socket.recv.side_effect = [
            json.dumps({"type": "response.output_audio.delta", "delta": base64.b64encode(frames).decode()}),
            '{"type":"response.done","response":{"status":"completed"}}',
        ]
        response, login = self.request("POST", "/api/login", {"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
        self.assertEqual(response.status, 200)
        self.assertIs(login["greekSpeech"], True)
        cookie = response.getheader("Set-Cookie").split(";", 1)[0]
        payload = {"text": "Καλημέρα"}
        response, _ = self.request("POST", "/api/speech", payload, cookie, {"Origin": "http://foreign.example"})
        self.assertEqual(response.status, 403)
        for invalid in (None, 1, "  ", "α\x00β", "α" * 401):
            with self.subTest(invalid=invalid):
                response, _ = self.request("POST", "/api/speech", {"text": invalid}, cookie)
                self.assertEqual(response.status, 400)
        socket.send.assert_not_called()

        response, audio = self.request("POST", "/api/speech", payload, cookie)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "audio/wav")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(json.loads(socket.send.call_args.args[0])["response"]["input"][0]["content"][0]["text"], payload["text"])
        with wave.open(io.BytesIO(audio), "rb") as wav:
            self.assertEqual(wav.getframerate(), 24000)
            self.assertEqual(wav.readframes(wav.getnframes()), frames)

        socket.recv.side_effect = ['{"type":"error"}']
        response, _ = self.request("POST", "/api/speech", payload, cookie)
        self.assertEqual(response.status, 502)

    def test_upload_persists_and_files_require_the_owner(self):
        owner = self.login()
        response, note = self.new_note(owner)
        self.assertEqual(response.status, 201, note)
        self.assertFalse(note["sample"])
        path = f"/api/notes/{note['id']}"
        self.app = self.make_app()
        response, original = self.request("GET", f"{path}/original", cookie=owner)
        self.assertEqual(response.status, 200)
        self.assertEqual(original, self.png)
        self.assertIn("attachment", response.getheader("Content-Disposition"))
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        response, original = self.request("GET", f"{path}/original?view=1", cookie=owner)
        self.assertEqual(original, self.png)
        self.assertIn("inline", response.getheader("Content-Disposition"))
        response, preview = self.request("GET", f"{path}/preview?page=1", cookie=owner)
        self.assertEqual(response.getheader("Content-Type"), "image/jpeg")
        self.assertEqual(Image.open(io.BytesIO(preview)).format, "JPEG")

        with self.app.database() as db:
            salt = bytes(16)
            db.execute(
                "INSERT INTO users (email, name, salt, password_hash) VALUES (?, ?, ?, ?)",
                ("other@ekpathon.local", "Άλλος χρήστης", salt, password_hash("another pass", salt)),
            )
        other = self.login("other@ekpathon.local", "another pass")
        response, library = self.request("GET", "/api/library", cookie=other)
        self.assertEqual(library, {"courses": [], "notes": []})
        for endpoint in (path, f"{path}/original", f"{path}/original?view=1", f"{path}/preview?page=1"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.request("GET", endpoint)[0].status, 401)
                self.assertEqual(self.request("GET", endpoint, cookie=other)[0].status, 404)
        self.assertEqual(self.new_note(other, note["course_id"])[0].status, 404)
        self.assertEqual(self.request("PATCH", path, {"version": 1, "personal": "α"}, other)[0].status, 404)
        self.assertEqual(self.request("POST", f"{path}/analyze", {"page": 1}, other)[0].status, 404)

    def test_analysis_uses_crop_and_preserves_personal_notes(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        response, edited = self.request(
            "PATCH", path, {"version": note["version"], "personal": "Προσωπική σημείωση\n"}, cookie,
        )
        self.assertEqual(response.status, 200, edited)
        self.assertEqual(edited["version"], note["version"] + 1)
        response, _ = self.request("PATCH", path, {"version": note["version"], "personal": "παλιό"}, cookie)
        self.assertEqual(response.status, 409)

        results = {"questions": ["Α;", "Β;", "Γ;"], "regions": [{"text": "x²", "left": 0.2, "right": 1, "top": 0, "bottom": 0.8}], "transcription": "x²", "diagram": "Καμπύλη", "explanation": "Παράγωγος", "language": "el"}
        with patch("server.analyze_image", return_value=results) as model:
            response, _ = self.request("POST", f"{path}/analyze", {"page": 1, "version": note["version"]}, cookie)
            self.assertEqual(response.status, 409)
            model.assert_not_called()
            response, analyzed = self.request(
                "POST", f"{path}/analyze", {"page": 1, "crop": [0, 0, 0.5, 0.5], "version": edited["version"]}, cookie,
            )
        self.assertEqual(response.status, 200, analyzed)
        self.assertEqual(analyzed["transcription"], "x²")
        self.assertEqual(analyzed["regions"], [{"text": "x²", "left": 0.1, "right": 0.5, "top": 0, "bottom": 0.4}])
        self.assertEqual(analyzed["personal"], "Προσωπική σημείωση\n")
        self.assertEqual(analyzed["version"], edited["version"] + 1)
        jpeg = model.call_args.args[0]
        with Image.open(io.BytesIO(jpeg)) as crop:
            self.assertEqual(crop.size, (20, 15))

    def test_quiz_answers_persist_and_stale_grading_is_rejected(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        path = f"/api/notes/{note['id']}"
        _, edited = self.request("PATCH", path, {"version": note["version"], "transcription": "F = ma"}, cookie)
        questions = ["Τι είναι το F;", "Τι είναι το m;", "Τι είναι το a;"]
        with patch("server.request_quiz", return_value=questions):
            response, created = self.request("POST", path + "/quiz", {"version": edited["version"]}, cookie)
        self.assertEqual(response.status, 200)
        self.assertEqual(created["quiz"]["questions"], questions)
        response, _ = self.request("POST", path + "/grade", {"version": created["version"]}, cookie)
        self.assertEqual(response.status, 400)
        answers = ["δύναμη", "μάζα", "επιτάχυνση"]
        _, saved = self.request("PATCH", path, {"version": created["version"], "study_data": json.dumps(
            {"quizAnswers": dict(zip(questions, answers))})}, cookie)
        rows = [{"verdict": "σωστή", "feedback": "Σωστή ερμηνεία."} for _ in questions]
        with patch("server.request_quiz", return_value=rows) as grade:
            response, _ = self.request("POST", path + "/grade", {"version": created["version"]}, cookie)
            self.assertEqual(response.status, 409)
            grade.assert_not_called()
            response, graded = self.request("POST", path + "/grade", {"version": saved["version"]}, cookie)
            self.assertEqual(response.status, 200)
            self.assertEqual(grade.call_args.args[1:], (questions, answers))
        self.assertEqual(graded["quiz"]["evaluations"], rows)
        self.assertEqual(self.request("GET", path, cookie=cookie)[1]["quiz"], graded["quiz"])

    def test_in_flight_analysis_cannot_overwrite_a_new_edit(self):
        cookie = self.login()
        _, note = self.new_note(cookie)
        started = Event()
        finish = Event()

        def slow_analysis(jpeg):
            started.set()
            if not finish.wait(5):
                raise RuntimeError("Η δοκιμή δεν ολοκλήρωσε την ανάλυση.")
            return {"questions": ["Α;", "Β;", "Γ;"], "transcription": "Ανάλυση", "diagram": "", "explanation": "", "language": "el"}

        with self.app.database() as db:
            owner = db.execute("SELECT id FROM users WHERE email = ?", (DEMO_EMAIL,)).fetchone()["id"]
        with patch("server.analyze_image", side_effect=slow_analysis), ThreadPoolExecutor(max_workers=1) as executor:
            analysis = executor.submit(self.app.analyze_note, owner, note["id"], {"page": 1, "straightened": False})
            try:
                self.assertTrue(started.wait(5))
                edited = self.app.patch_note(owner, note["id"], {"version": note["version"], "transcription": "Διόρθωση"})
            finally:
                finish.set()
            with self.assertRaises(ApiError) as context:
                analysis.result(timeout=5)
            self.assertEqual(context.exception.status, 409)
        _, stored = self.request("GET", f"/api/notes/{note['id']}", cookie=cookie)
        self.assertEqual(stored, edited)

    def test_sample_import_is_idempotent_and_sample_analysis_uses_curated_text(self):
        self.examples.mkdir()
        (self.examples / "sample.png").write_bytes(self.png)
        manifest = {"courses": [{"name": "Μηχανική", "notes": [{
            "title": "Κίνηση", "date": "2026-10-01", "unit": "Κινηματική", "filename": "sample.png",
            "transcription": "Έτοιμη μεταγραφή", "diagram": "Διάγραμμα", "explanation": "Επεξήγηση",
            "language": "el",
        }]}]}
        (self.examples / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.app = self.make_app()
        self.app = self.make_app()
        cookie = self.login()
        _, library = self.request("GET", "/api/library", cookie=cookie)
        self.assertEqual(len(library["notes"]), 1)
        sample = library["notes"][0]
        self.assertTrue(sample["sample"])
        path = f"/api/notes/{sample['id']}/analyze"
        with patch("server.analyze_image") as model:
            response, analysis = self.request("POST", path, {"page": 1}, cookie)
            self.assertEqual(response.status, 200, analysis)
            self.assertEqual(analysis["transcription"], "Έτοιμη μεταγραφή")
            response, _ = self.request("POST", path, {"page": 1, "crop": [0, 0, 0.5, 0.5]}, cookie)
            self.assertEqual(response.status, 422)
            model.assert_not_called()
        # A prepared quiz written by the previous version must not surface or bypass the API.
        with self.app.database() as db:
            db.execute("UPDATE notes SET quiz = ? WHERE id = ?", (
                json.dumps({"source": "prepared", "questions": ["Παλιό;"]}), sample["id"],
            ))
        note_path = f"/api/notes/{sample['id']}"
        self.assertEqual(self.request("GET", note_path, cookie=cookie)[1]["quiz"], {})
        with patch.dict("os.environ", {}, clear=True), patch("analysis.urlopen") as post:
            response, error = self.request("POST", note_path + "/quiz", {"version": sample["version"]}, cookie)
            self.assertEqual(response.status, 503)
            self.assertIn("GEMINI_API_KEY", error["error"])
            post.assert_not_called()
        questions = ["Πρώτη;", "Δεύτερη;", "Τρίτη;"]
        candidate = {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps({"questions": questions})}]}}
        upstream = io.BytesIO(b"data: " + json.dumps({"candidates": [candidate]}).encode() + b"\n\n")
        upstream.status = 200
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}, clear=True):
            with patch("analysis.urlopen", return_value=upstream) as model:
                response, generated = self.request("POST", note_path + "/quiz",
                                                   {"version": sample["version"]}, cookie)
                self.assertEqual(response.status, 200)
                self.assertEqual(generated["quiz"], {"questions": questions})
                model.assert_called_once()
                self.assertTrue(model.call_args.args[0].full_url.endswith(
                    "/gemini-3.8-flash:streamGenerateContent?alt=sse",
                ))
        self.assertEqual(self.request("GET", note_path, cookie=cookie)[1]["quiz"], generated["quiz"])


if __name__ == "__main__":
    unittest.main()
