import base64
import json
import socket
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pymupdf
from PIL import Image, ImageDraw
from board_geometry import has_paper_surface

import analysis


def gemini_stream(*events):
    response = BytesIO(b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events))
    response.status = 200
    return response


def gemini_parts(parts, finish=None):
    candidate = {"content": {"parts": parts}}
    if finish:
        candidate["finishReason"] = finish
    return {"candidates": [candidate]}


def image_bytes(image, file_format="PNG", **options):
    stream = BytesIO()
    image.save(stream, file_format, **options)
    return stream.getvalue()


class RenderingTest(unittest.TestCase):
    def test_shifted_board_labels_follow_visible_lines(self):
        board = Image.new("RGB", (400, 240), "#294f45")
        regions = []
        for baseline in (60, 120, 180):
            for x in range(40, 201, 16):
                board.paste("white", (x, baseline, x + 8, baseline + 14))
            regions.append(dict(text="ABCDEFGHIJK", left=.09, right=.54,
                                top=(baseline-20)/240, bottom=(baseline+3)/240))
        aligned = analysis.align_preview_regions(image_bytes(board), regions)
        for box, y in zip(aligned, (60, 120, 180)):
            self.assertTrue(y-8 < box["top"]*240 <= y)
            self.assertTrue(y+14 <= box["bottom"]*240 < y+22)
            self.assertLessEqual(box["left"]*400, 40)
            self.assertGreaterEqual(box["right"]*400, 208)

    def test_empty_locations_do_not_cover_the_board(self):
        board = Image.new("RGB", (1200, 800), "#304841")
        ImageDraw.Draw(board).text((160, 160), "BPF2", fill="white", font_size=45)
        actual = dict(text="BPF2", left=.13, right=.24, top=.20, bottom=.27)
        blank = dict(text="BPF1", left=.6, right=.72, top=.8, bottom=.87)
        regions = analysis.align_preview_regions(image_bytes(board), [actual, blank])
        self.assertEqual([r["text"] for r in regions], ["BPF2"])

    def test_local_page_detector_keeps_portrait_orientation_and_top_ink(self):
        photo = Image.new("RGB", (720, 960), "#635245")
        draw = ImageDraw.Draw(photo)
        draw.polygon([(236, 300), (425, 286), (438, 563), (232, 574)], fill="#dedede")
        for y in (327, 350, 375):
            draw.text((254, y), "f(x) = x + 1", fill="black", font_size=19)
        jpeg = image_bytes(photo, "JPEG")
        with patch("analysis.detect_corners", return_value=[]), patch("analysis._request") as model:
            corners = analysis.locate_photo_board(jpeg)
        model.assert_not_called()
        self.assertEqual(len(corners), 4)
        with Image.open(BytesIO(analysis.render_preview(jpeg, corners=corners))) as preview:
            self.assertGreater(preview.height, preview.width)
            self.assertLess(preview.height, 315)
            self.assertLess(preview.crop((20, 20, preview.width - 20, 105)).convert("L").getextrema()[0], 60)

    def test_notebook_selection_keeps_local_crop_without_provider_veto(self):
        jpeg = image_bytes(Image.new("RGB", (720, 960), "white"), "JPEG")
        portrait = [[.25, .18], [.74, .18], [.74, .82], [.25, .82]]
        with (patch("analysis.detect_page_corners", return_value=[]),
              patch("analysis.detect_corners", return_value=portrait[1:] + portrait[:1]),
              patch("analysis._request") as model):
            self.assertEqual(analysis.locate_photo_board(jpeg, notebook=True), portrait)
        model.assert_not_called()

    def test_model_notebook_crop_is_rejected_if_it_keeps_writing_but_mostly_background(self):
        photo = Image.new("RGB", (600, 800), "#373042")
        photo.paste("#d9d8d2", (150, 240, 430, 570))
        ImageDraw.Draw(photo).text((230, 515), "f(x)", fill="black")
        jpeg = image_bytes(photo, "JPEG")
        writing = dict(left=.37, top=.64, right=.52, bottom=.69)
        for top, bottom, accepted in ((.60, .96, False), (.30, .7125, True)):
            with self.subTest(top=top):
                corners = [[.25, top], [.71, top], [.71, bottom], [.25, bottom]]
                response = {"materialKind": "notebook", "writingBounds": [writing],
                            "boardCorners": [dict(x=x, y=y) for x, y in corners]}
                with (patch("analysis.detect_page_corners", return_value=[]),
                      patch("analysis.detect_corners", return_value=[]),
                      patch("analysis._request", side_effect=[response, {"complete": True, "writingBounds": [writing]}])):
                    self.assertEqual(analysis.locate_photo_board(jpeg, notebook=True), corners if accepted else [])

    def test_independent_coverage_restores_truncated_top_lines_or_keeps_full_photo(self):
        photo = Image.new("RGB", (600, 800), "#3a3438")
        photo.paste("#e5e3df", (135, 200, 465, 720))
        draw = ImageDraw.Draw(photo)
        draw.text((165, 254), "First equation", fill="black")
        draw.text((165, 505), "Second equation", fill="black")
        jpeg = image_bytes(photo, "JPEG")
        lower = dict(left=.27, top=.62, right=.49, bottom=.66)
        upper = dict(left=.27, top=.31, right=.49, bottom=.34)
        proposal = {"materialKind": "notebook", "writingBounds": [lower],
                    "boardCorners": [dict(x=x, y=y) for x, y in ((.24,.42),(.76,.42),(.76,.88),(.24,.88))]}
        for coverage, accepted in (
            ({"complete": True, "writingBounds": [upper, lower]}, True),
            ({"complete": False, "writingBounds": [lower]}, False),
            ({"complete": True, "writingBounds": [dict(upper, top=.05), lower]}, False),
            ({"complete": True, "writingBounds": []}, False),
            (analysis.AnalysisError("Provider unavailable"), False),
        ):
            with self.subTest(coverage=coverage):
                with (patch("analysis.detect_page_corners", return_value=[]),
                      patch("analysis.detect_corners", return_value=[]),
                      patch("analysis._request", side_effect=[proposal, coverage]) as model):
                    corners = analysis.locate_photo_board(jpeg, notebook=True)
                self.assertEqual(bool(corners), accepted)
                first, second = model.call_args_list
                self.assertEqual((first.args[0], second.args[0]), ("board_location", "crop_coverage"))
                self.assertEqual(second.args[3][0], analysis._image_content(jpeg)[0])
                self.assertEqual(len([item for item in second.args[3] if item["type"] == "input_image"]), 2)
                if accepted:
                    self.assertLess(corners[0][1], upper["top"])
                    self.assertGreater(corners[2][1], lower["bottom"])

    def test_enlarged_review_recovers_page_without_initial_corners(self):
        photo = Image.new("RGB", (600, 800), "#3a3438")
        photo.paste("#e5e3df", (150, 240, 450, 600))
        jpeg = image_bytes(photo, "JPEG")
        writing = [dict(left=.32, top=.39, right=.66, bottom=.62)]
        expected = [[.25,.30], [.75,.30], [.75,.75], [.25,.75]]
        points = [dict(x=x, y=y) for x, y in expected]
        replies = [{"materialKind": "notebook", "boardCorners": [], "writingBounds": writing},
                   {"complete": True, "refinedCorners": points, "writingBounds": writing}]
        with (patch("analysis.detect_page_corners", return_value=[]),
              patch("analysis.detect_corners", return_value=[]),
              patch("analysis._request", side_effect=replies)):
            self.assertEqual(analysis.locate_photo_board(jpeg, notebook=True), expected)

    def test_shaded_paper_surface_passes_but_page_cut_into_dark_background_does_not(self):
        photo = Image.new("RGB", (400, 500), "#51545a")
        draw = ImageDraw.Draw(photo)
        for y in range(80, 380):
            shade = round(145 - (y - 80) * .09)
            draw.line((60, y, 340, y), fill=(shade + 4, shade, shade - 4))
        page = [[.15,.16], [.85,.16], [.85,.76], [.15,.76]]
        clipped = [[.15,.52], [.85,.52], [.85,.97], [.15,.97]]
        self.assertTrue(has_paper_surface(photo, page))
        self.assertFalse(has_paper_surface(photo, clipped))

    def test_stacked_board_crop_and_overlay_fail_closed_on_widespread_misses(self):
        photo = Image.new("RGB", (800, 600), "#e6e3e0")
        photo.paste("#284442", (35, 50, 585, 260))
        photo.paste("#203b39", (46, 280, 600, 535))
        data = image_bytes(photo)
        with patch("analysis.detect_corners", return_value=[]), patch("analysis._request") as model:
            corners = analysis.locate_photo_board(data)
        model.assert_not_called()
        self.assertEqual(len(corners), 4)
        self.assertLess(corners[0][0], 35 / 800)
        self.assertGreater(corners[2][1], 535 / 600)
        self.assertLess(corners[2][0], .80)

        valid = dict(text="x²", left=.10, top=.20, right=.24, bottom=.26)
        wrong = dict(text="y²", left=.81, top=.20, right=.92, bottom=.26)
        self.assertEqual(analysis.align_preview_regions(data, [valid, wrong], refine=False), [valid])
        misses = [dict(wrong, top=.20 + i * .12, bottom=.26 + i * .12) for i in range(3)]
        self.assertEqual(analysis.align_preview_regions(data, [valid, *misses], refine=False), [])

    def test_secondary_panel_only_extends_crop_when_it_has_writing(self):
        photo = Image.new("RGB", (800, 600), "#ddd5c7")
        draw = ImageDraw.Draw(photo)
        draw.rectangle((80, 100, 719, 301), fill="#354b41")
        draw.rectangle((80, 319, 719, 499), fill="#354b41")
        draw.text((115, 151), "F = ma", font_size=40, fill="#d2d6cb")
        primary = [[x / 799, y / 599] for x, y in ((80, 100), (719, 100), (719, 301), (80, 301))]

        with patch("analysis.detect_corners", return_value=primary), patch("analysis._request") as model:
            self.assertEqual(analysis.locate_photo_board(image_bytes(photo)), primary)
            draw.line((118, 455, 240, 355, 390, 460), fill="#e0e6db", width=5)
            combined = analysis.locate_photo_board(image_bytes(photo))

        model.assert_not_called()
        self.assertLessEqual(combined[0][1], primary[0][1])
        self.assertGreaterEqual(combined[2][1], 499 / 599)

    def test_conflicting_labels_do_not_claim_the_same_pixels(self):
        data = image_bytes(Image.new("RGB", (400, 240), "white"))
        label = dict(text="S =", left=.10, top=.20, right=.24, bottom=.26)
        self.assertEqual(analysis.align_preview_regions(data, [label, dict(label)], refine=False), [label])
        self.assertEqual(analysis.align_preview_regions(data, [label, dict(label, text="s =")], refine=False), [])

    def test_stacked_chalkboards_with_clipped_and_occluded_edges(self):
        image = Image.new("RGB", (500, 360), "white")
        for bounds in ((8, 0, 500, 95), (5, 103, 500, 302)):
            image.paste((60, 86, 72), bounds)
        image.paste((148, 112, 80), (360, 235, 500, 360))
        corners = analysis.board_corners(image_bytes(image))
        self.assertEqual(len(corners), 4)
        for (x, y), (reference_x, reference_y) in zip(corners, [(0.02, 0), (1, 0), (1, 0.84), (0, 0.84)]):
            self.assertAlmostEqual(x, reference_x, delta=0.03)
            self.assertAlmostEqual(y, reference_y, delta=0.03)

    def test_upright_image_and_normalized_crop(self):
        image = Image.new("RGB", (120, 80), "red")
        image.paste("blue", (60, 0, 120, 80))
        exif = image.getexif()
        exif[274] = 6  # Rotate the stored image clockwise for display.
        data = image_bytes(image, "JPEG", exif=exif)
        self.assertEqual(analysis.inspect_file(data), ("image", 1, "image/jpeg"))
        with Image.open(BytesIO(analysis.render_preview(data, crop=(0, 0.5, 1, 1)))) as preview:
            self.assertEqual(preview.format, "JPEG")
            self.assertEqual(preview.size, (80, 60))
            self.assertGreater(preview.getpixel((20, 20))[2], 240)

    def test_jpeg_with_auxiliary_image_uses_primary_frame(self):
        primary = Image.new("RGB", (120, 80), "white")
        auxiliary = Image.new("RGB", primary.size, "black")
        data = image_bytes(primary, "MPO", save_all=True, append_images=[auxiliary])
        self.assertEqual(analysis.inspect_file(data), ("image", 1, "image/jpeg"))
        with Image.open(BytesIO(analysis.render_preview(data))) as preview:
            self.assertEqual(preview.size, primary.size)
            self.assertEqual(preview.getpixel((60, 40)), (255, 255, 255))

    def test_heic_is_recognized_and_rendered_as_jpeg(self):
        data = image_bytes(Image.new("RGB", (120, 80), "white"), "HEIF")
        self.assertEqual(analysis.inspect_file(data), ("image", 1, "image/heic"))
        with Image.open(BytesIO(analysis.render_preview(data))) as preview:
            self.assertEqual(preview.format, "JPEG")
            self.assertEqual(preview.size, (120, 80))

    def test_png_transparency_is_rendered_on_white(self):
        data = image_bytes(Image.new("RGBA", (80, 40), (0, 0, 0, 0)))
        self.assertEqual(analysis.inspect_file(data), ("image", 1, "image/png"))
        with Image.open(BytesIO(analysis.render_preview(data))) as preview:
            self.assertEqual(preview.getpixel((20, 20)), (255, 255, 255))

    def test_pdf_renders_only_the_selected_page_region(self):
        with pymupdf.open() as document:
            document.new_page(width=180, height=160)
            second_page = document.new_page(width=240, height=180)
            second_page.draw_rect(pymupdf.Rect(120, 0, 240, 180), width=0, fill=(0, 0, 1))
            data = document.tobytes()
        self.assertEqual(analysis.inspect_file(data), ("pdf", 2, "application/pdf"))
        with Image.open(BytesIO(analysis.render_preview(data, page=1))) as preview:
            self.assertEqual(preview.size, (540, 480))
            self.assertEqual(preview.getpixel((20, 20)), (255, 255, 255))
        with Image.open(BytesIO(analysis.render_preview(data, page=2, crop=(0.5, 0, 1, 1)))) as preview:
            self.assertEqual(preview.size, (360, 540))
            self.assertGreater(preview.getpixel((20, 20))[2], 240)
            self.assertLess(preview.getpixel((20, 20))[0], 10)
        with self.assertRaisesRegex(analysis.AnalysisError, "σελίδα"):
            analysis.render_preview(data, page=3)

    def test_invalid_file_page_and_crop(self):
        for data in (b"", b"not an image", b"%PDF-1.4\ninvalid PDF"):
            with self.subTest(data=data), self.assertRaises(analysis.AnalysisError):
                analysis.inspect_file(data)
        data = image_bytes(Image.new("RGB", (80, 40)))
        with self.assertRaisesRegex(analysis.AnalysisError, "σελίδα"):
            analysis.render_preview(data, page=2)
        for crop in ((1, 0, 0, 1), (0, -1, 1, 1), (0, 0, 1), (0, 0, float("nan"), 1)):
            with self.subTest(crop=crop), self.assertRaisesRegex(analysis.AnalysisError, "περιοχή"):
                analysis.render_preview(data, crop=crop)


class VisionTest(unittest.TestCase):
    def setUp(self):
        self.jpeg = image_bytes(Image.new("RGB", (80, 40)), "JPEG")
        self.result = {
            "questions": ["Α;", "Β;", "Γ;"],
            "regions": [{"text": "F", "left": 0.1, "top": 0.2, "right": 0.4, "bottom": 0.5}],
            "transcription": "Force F = ma\nΕπιτάχυνση",
            "diagram": "Το βέλος F δείχνει δεξιά.",
            "explanation": "Η δύναμη F ισούται με το γινόμενο της μάζας επί την επιτάχυνση.",
            "language": "el",
        }

    def response(self, result):
        payload = {"status": "completed", "output": [
            {"type": "reasoning"},
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(result)}]},
        ]}
        return BytesIO(json.dumps(payload).encode())

    def test_success_sends_selected_pixels_and_requires_structured_output(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key", "OPENAI_MODEL": "gpt-4.1"}, clear=True):
            with patch("analysis.urlopen", return_value=self.response(self.result)) as post:
                self.assertEqual(analysis.analyze_image(self.jpeg), self.result)
        request = post.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "gpt-4.1")
        self.assertFalse(payload["store"])
        self.assertTrue(payload["text"]["format"]["strict"])
        self.assertEqual(set(payload["text"]["format"]["schema"]["required"]), set(self.result))
        data_url = payload["input"][0]["content"][0]["image_url"]
        mime, encoded = data_url.split(",", 1)
        self.assertEqual(mime, "data:image/jpeg;base64")
        self.assertEqual(base64.b64decode(encoded), self.jpeg)

    def test_detail_region_is_mapped_to_the_full_preview(self):
        image = image_bytes(Image.new("RGB", (1201, 800), "white"), "JPEG")
        self.result["regions"][0]["view"] = 4
        with patch("analysis._request", return_value=self.result) as request:
            region = analysis.analyze_image(image)["regions"][0]
        self.assertEqual(sum(item["type"] == "input_image" for item in request.call_args.args[3]), 5)
        images = [base64.b64decode(item["image_url"].split(",", 1)[1])
                  for item in request.call_args.args[3] if item["type"] == "input_image"]
        self.assertEqual(images[0], image)
        for data in images[1:]:
            with Image.open(BytesIO(data)) as detail:
                self.assertEqual(detail.getextrema(), ((255, 255),) * 3)
        self.assertAlmostEqual(region["left"], (540 + 661 * .1) / 1201)
        self.assertAlmostEqual(region["top"], .45 + .55 * .2)
        self.assertNotIn("view", region)

    def test_dense_board_reads_axes_in_their_detail_windows(self):
        jpeg = image_bytes(Image.new("RGB", (2200, 1400)), "JPEG")
        def reply(name, instructions, fields, content):
            if name == "handwritten_notes":
                return {**self.result, "regions": []}
            return {"regions": [{"text": "−6W", "left": .4, "top": .4, "right": .6, "bottom": .6}]}
        with patch("analysis._request", side_effect=reply) as post:
            result = analysis.analyze_image(jpeg, board=True)
        self.assertEqual(post.call_count, 5)
        self.assertEqual(len(result["regions"]), 4)
        self.assertEqual(result["transcription"].count("−6W"), 4)

    def test_both_keys_use_openai_with_default_model(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test", "GEMINI_API_KEY": "other"}, clear=True):
            with patch("analysis.urlopen", return_value=self.response(self.result)) as post:
                analysis.analyze_image(self.jpeg)
        request = post.call_args.args[0]
        self.assertEqual(request.full_url, analysis.API_URL)
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "gpt-6-luna")
        self.assertEqual(payload["reasoning"], {"effort": "none"})

    def test_gemini_image_and_quiz_use_structured_output(self):
        questions = self.result["questions"]
        evaluations = [{"verdict": "σωστή", "feedback": "Σωστή απάντηση."}] * 3

        def gemini_response(result):
            response = BytesIO(json.dumps({"candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"thought": True, "text": "Internal"},
                {"text": json.dumps(result)},
            ]}}]}).encode())
            response.status = 200
            return response

        serialized = json.dumps({"questions": questions}, ensure_ascii=False)
        replies = [
            gemini_response(self.result),
            gemini_stream(
                gemini_parts([{"thought": True, "text": "Internal"}]),
                gemini_parts([{"text": serialized[:17]}]),
                gemini_parts([{"text": serialized[17:]}], finish="STOP"),
            ),
            gemini_stream(gemini_parts([{"text": json.dumps({"evaluations": evaluations})}], finish="STOP")),
        ]
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gemini-test"}, clear=True):
            with patch("analysis.urlopen", side_effect=replies) as post:
                self.assertEqual(analysis.analyze_image(self.jpeg), self.result)
                self.assertEqual(analysis.request_quiz({"transcription": "F = ma"}), questions)
                self.assertEqual(analysis.request_quiz({"transcription": "F = ma"}, questions, ["α", "β", "γ"]), evaluations)

        image_request, _, grade_request = [call.args[0] for call in post.call_args_list]
        self.assertEqual(image_request.full_url, analysis.GEMINI_URL + "/gemini-3.8-flash:generateContent")
        self.assertEqual(grade_request.full_url, analysis.GEMINI_URL + "/gemini-3.8-flash:streamGenerateContent?alt=sse")
        self.assertEqual(image_request.get_header("X-goog-api-key"), "gemini-test")
        payload = json.loads(image_request.data)
        inline = payload["contents"][0]["parts"][0]["inlineData"]
        self.assertEqual(base64.b64decode(inline["data"]), self.jpeg)
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
        grade = json.loads(json.loads(grade_request.data)["contents"][0]["parts"][0]["text"])
        self.assertEqual(grade["answers"], ["α", "β", "γ"])

    def test_gemini_retries_503_and_recovers_on_same_request(self):
        questions = self.result["questions"]
        response = gemini_stream(gemini_parts([{"text": json.dumps({"questions": questions})}], finish="STOP"))
        unavailable = HTTPError(analysis.GEMINI_URL, 503, "busy", {"Retry-After": "3"}, None)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gemini-test"}, clear=True):
            with patch("analysis.urlopen", side_effect=[unavailable, response]) as post:
                with patch("analysis.time.sleep") as sleep:
                    self.assertEqual(analysis.request_quiz({"transcription": "F = ma"}), questions)
        sleep.assert_called_once_with(3)
        self.assertEqual(post.call_count, 2)
        self.assertIs(post.call_args_list[0].args[0], post.call_args_list[1].args[0])

    def test_gemini_stops_retrying_after_three_attempts(self):
        errors = [HTTPError(analysis.GEMINI_URL, 503, "busy", {}, None) for _ in range(3)]
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gemini-test"}, clear=True):
            with patch("analysis.urlopen", side_effect=errors) as post, patch("analysis.time.sleep") as sleep:
                with self.assertRaisesRegex(analysis.AnalysisError, "HTTP 503"):
                    analysis.request_quiz({"transcription": "F = ma"})
        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_gemini_does_not_retry_authentication_failure(self):
        unauthorized = HTTPError(analysis.GEMINI_URL, 401, "unauthorized", {}, None)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gemini-test"}, clear=True):
            with patch("analysis.urlopen", side_effect=unauthorized) as post:
                with self.assertRaisesRegex(analysis.AnalysisError, "HTTP 401"):
                    analysis.request_quiz({"transcription": "F = ma"})
        post.assert_called_once()

    def test_gemini_quota_failure_does_not_use_openai(self):
        quota_error = HTTPError(analysis.GEMINI_URL, 429, "limit", {}, None)
        with patch.dict("os.environ", {"GEMINI_API_KEY": "gemini-test"}, clear=True):
            with patch("analysis.urlopen", side_effect=quota_error) as post:
                with self.assertRaisesRegex(analysis.AnalysisError, "όριο χρήσης"):
                    analysis.analyze_image(self.jpeg)
                post.assert_called_once()

    def test_gemini_timeout_after_headers_is_logged_without_payload(self):
        class SlowResponse(BytesIO):
            status = 200

            def read(self, *args):
                raise TimeoutError("private response detail")

        with patch.dict("os.environ", {"GEMINI_API_KEY": "private key"}, clear=True):
            with patch("analysis.urlopen", return_value=SlowResponse()), self.assertLogs("noima.gemini") as logs:
                with self.assertRaisesRegex(analysis.AnalysisError, "χρόνου αναμονής"):
                    analysis.analyze_image(self.jpeg)
        output = "\n".join(logs.output)
        self.assertRegex(output, r"event=headers_received elapsed_ms=\d+ http_status=200")
        self.assertIn("stage=reading_body error_type=TimeoutError", output)
        self.assertNotIn("private", output)

    def test_gemini_quiz_reports_timeout_waiting_for_headers(self):
        env = {"GEMINI_API_KEY": "test-key", "GEMINI_QUIZ_MODEL": "quiz-model"}
        with patch.dict("os.environ", env, clear=True), self.assertLogs("noima.gemini") as logs:
            with patch("analysis.urlopen", side_effect=URLError(socket.timeout("timed out"))) as post:
                with self.assertRaisesRegex(analysis.AnalysisError, "χρόνου αναμονής"):
                    analysis.request_quiz({"transcription": "F = ma"})
        request = post.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/quiz-model:streamGenerateContent?alt=sse"))
        self.assertEqual(post.call_args.kwargs["timeout"], 90)
        self.assertIn("event=timeout", "\n".join(logs.output))

    def test_gemini_quiz_rejects_an_interrupted_stream(self):
        response = gemini_stream(gemini_parts([{"text": '{"questions":["Α;","Β;","Γ;"]}'}]))
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}, clear=True):
            with patch("analysis.urlopen", return_value=response):
                with self.assertRaisesRegex(analysis.AnalysisError, "διακόπηκε"):
                    analysis.request_quiz({"transcription": "F = ma"})

    def test_missing_key_does_not_make_a_network_request(self):
        with patch.dict("os.environ", {}, clear=True), patch("analysis.urlopen") as post:
            with self.assertRaisesRegex(analysis.AnalysisError, "OPENAI_API_KEY"):
                analysis.analyze_image(self.jpeg)
        post.assert_not_called()

    def test_invalid_schema_refusal_and_malformed_json(self):
        responses = (
            self.response({**self.result, "language": "other"}),
            self.response({"explanation": "Το αποτέλεσμα λείπει."}),
            BytesIO(b'{"output":[{"type":"message","content":[{"type":"refusal"}]}]}'),
            BytesIO(b"invalid JSON"),
        )
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}, clear=True):
            for response in responses:
                with self.subTest(response=response), patch("analysis.urlopen", return_value=response):
                    with self.assertRaises(analysis.AnalysisError):
                        analysis.analyze_image(self.jpeg)

    def test_upstream_errors_are_safe_to_display(self):
        errors = (
            (HTTPError(analysis.API_URL, 401, "upstream message", {}, BytesIO()), "κλειδί"),
            (HTTPError(analysis.API_URL, 429, "upstream message", {}, None), "όριο"),
            (URLError("upstream message"), "σύνδεση"),
        )
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}, clear=True):
            for error, label in errors:
                with self.subTest(error=error), patch("analysis.urlopen", side_effect=error):
                    with self.assertRaisesRegex(analysis.AnalysisError, label) as raised:
                        analysis.analyze_image(self.jpeg)
                    self.assertNotIn("upstream message", str(raised.exception))
