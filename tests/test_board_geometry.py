import unittest

import cv2
import numpy as np
from PIL import Image, ImageDraw

from board_geometry import detect_corners


def photograph_board(board, corners, wall, gaps):
    width, height = board.size
    source = np.float32([(0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1)])
    transform = cv2.getPerspectiveTransform(source, np.float32(corners))
    scene = np.full((600, 800, 3), wall, dtype=np.uint8)
    cv2.warpPerspective(np.asarray(board), transform, (800, 600), dst=scene, borderMode=cv2.BORDER_TRANSPARENT)
    photo = Image.fromarray(scene)
    draw = ImageDraw.Draw(photo)
    for gap in gaps:
        draw.ellipse(gap, fill=wall)
    return photo


def add_writing(board):
    width, height = board.size
    draw = ImageDraw.Draw(board)
    for (x, y), writing in (
        ((0.08, 0.14), "F = ma"),
        ((0.57, 0.15), "v = v0 + at"),
        ((0.09, 0.61), "p = m v"),
        ((0.56, 0.58), "x = x0 + vt"),
    ):
        draw.text((round(x * width), round(y * height)), writing, font_size=21, fill=(42, 42, 42))


class BoardGeometryTests(unittest.TestCase):
    def assert_corners(self, photo, expected):
        corners = detect_corners(photo)
        self.assertEqual(len(corners), len(expected))
        for (actual_x, actual_y), (expected_x, expected_y) in zip(corners, expected):
            self.assertAlmostEqual(actual_x * (photo.width - 1), expected_x, delta=5)
            self.assertAlmostEqual(actual_y * (photo.height - 1), expected_y, delta=5)

    def test_sliding_board_includes_the_narrow_exposed_panel(self):
        photo = Image.new("RGB", (800, 600), (217, 215, 209))
        draw = ImageDraw.Draw(photo)
        draw.rectangle((140, 40, 150, 512), fill=(154, 151, 149))
        draw.rectangle((650, 40, 660, 512), fill=(154, 151, 149))
        draw.rectangle((150, 126, 650, 160), fill=(50, 89, 64))
        draw.rectangle((150, 166, 650, 405), fill=(50, 89, 64))
        draw.text((180, 194), "F = ma", font_size=21, fill=(225, 232, 217))
        draw.text((455, 330), "x = x0 + vt", font_size=21, fill=(225, 232, 217))

        self.assert_corners(photo, [(150, 126), (650, 126), (650, 405), (150, 405)])

    def test_small_frame_requires_writing_on_a_consistent_background(self):
        wall = (217, 215, 209)
        photo = Image.new("RGB", (800, 600), wall)
        draw = ImageDraw.Draw(photo)
        draw.rectangle((230, 180, 568, 341), fill=(117, 117, 116))
        draw.rectangle((235, 185, 563, 336), fill=wall)
        self.assertEqual(detect_corners(photo), [])

        for point, writing in (
            ((249, 204), "F = ma"),
            ((420, 204), "v = v0 + at"),
            ((250, 280), "p = m v"),
            ((415, 282), "x = x0 + vt"),
        ):
            draw.text(point, writing, font_size=21, fill=(40, 43, 51))

        self.assert_corners(photo, [(230, 180), (568, 180), (568, 341), (230, 341)])

        draw.rectangle((360, 222, 440, 271), fill=(150, 45, 30))
        self.assertEqual(detect_corners(photo), [])

    def test_faint_rolled_board_with_interrupted_edges(self):
        corners = [(437, 56), (609, 485), (377, 571), (205, 147)]
        board = Image.new("RGB", (445, 242), (222, 221, 220))
        wall = (214, 212, 208)
        gaps = ((486, 246, 578, 338), (394, 502, 486, 594), (252, 330, 344, 422))

        self.assertEqual(detect_corners(photograph_board(board, corners, wall, gaps)), [])
        add_writing(board)
        self.assert_corners(photograph_board(board, corners, wall, gaps), corners)

    def test_interrupted_frame_outside_the_image_center(self):
        corners = [(405, 60), (781, 94), (747, 306), (394, 291)]
        board = Image.new("RGB", (370, 170), (228, 227, 225))
        draw = ImageDraw.Draw(board)
        draw.rectangle((0, 0, 369, 169), outline=(136, 136, 136), width=3)
        add_writing(board)
        wall = (217, 215, 212)
        gaps = ((533, 48, 594, 96), (755, 177, 785, 227), (530, 271, 590, 333))

        self.assert_corners(photograph_board(board, corners, wall, gaps), corners)

    def test_interrupted_chalk_box_does_not_crop_outside_writing(self):
        photo = Image.new("RGB", (800, 600), (59, 57, 56))
        draw = ImageDraw.Draw(photo)
        for segment in (
            ((93, 166), (279, 166)),
            ((323, 166), (631, 166)),
            ((631, 166), (631, 261)),
            ((631, 300), (631, 478)),
            ((631, 478), (388, 478)),
            ((340, 478), (93, 478)),
            ((93, 478), (93, 305)),
            ((93, 257), (93, 166)),
        ):
            draw.line(segment, fill=(79, 79, 78), width=3)
        for point, writing in (
            ((130, 190), "The force on a mass"),
            ((382, 202), "velocity and time"),
            ((150, 65), "Solved with d = vt"),
            ((425, 520), "x = x0 + v t"),
            ((130, 300), "The force on a mass"),
            ((382, 312), "velocity and time"),
            ((130, 409), "The force on a mass"),
            ((382, 421), "velocity and time"),
        ):
            draw.text(point, writing, font_size=24, fill=(208, 208, 206))

        self.assertEqual(detect_corners(photo), [])
