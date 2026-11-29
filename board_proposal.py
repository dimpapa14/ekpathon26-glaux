"""Optional local CLIPSeg mask and frame refinement for reviewable crop proposals."""
import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
from PIL import Image

from board_geometry import detect_corners


LOGGER = logging.getLogger(__name__)
MODEL_PATH = Path(__file__).resolve().parent / "local" / "models" / "clipseg-rd64-refined.onnx"
MODEL_REVISION = "924dc94f85f58739f353f94258b33bc47eae4862"
MODEL_SHA256 = "049010b152839f339d6115e668d560860d0031f7b750b24828c07167ba68812a"

# CLIP BPE IDs for “a classroom chalkboard” and “a classroom whiteboard”.
PROMPTS = np.int64([[49406, 320, 9001, 31362, 1972, 49407], [49406, 320, 9001, 40839, 49407, 49407]])
ATTENTION = np.int64([[1, 1, 1, 1, 1, 1], [1, 1, 1, 1, 1, 0]])
MEAN = np.float32([0.485, 0.456, 0.406])
STD = np.float32([0.229, 0.224, 0.225])


class BoardSegmenter:
    def __init__(self, session):
        self.session = session
        self.lock = Lock()

    def mask(self, image):
        resized = image.convert("RGB").resize((352, 352), Image.Resampling.BILINEAR)
        pixels = (np.asarray(resized, dtype=np.float32) / 255 - MEAN) / STD
        inputs = {"input_ids": PROMPTS, "attention_mask": ATTENTION, "pixel_values": pixels.transpose(2, 0, 1)[None]}
        with self.lock:
            logits, = self.session.run(["logits"], inputs)
        return np.uint8(logits.max(axis=0) >= 0)  # probability ≥ 0.5


@lru_cache(maxsize=1)
def load_segmenter(path=MODEL_PATH):
    if not path.is_file():
        return None
    try:
        os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        return BoardSegmenter(session)
    except Exception:
        LOGGER.warning("Could not initialize the optional board segmentation model.", exc_info=True)
        return None


def _rail(gradient, start, end, search):
    delta = end - start
    normal = np.array([-delta[1], delta[0]]) / np.linalg.norm(delta)
    t = np.linspace(.04, .96, 64)
    # Search independently at both ends of each coarse edge to recover its tilt.
    first, last = np.meshgrid(np.linspace(-search, search, 19), np.linspace(-search, search, 19))
    offsets = first.ravel()[:, None] * (1 - t) + last.ravel()[:, None] * t
    probes = start + t[:, None] * delta + offsets[..., None] * normal
    magnitude = abs(gradient[0] * normal[0] + gradient[1] * normal[1])
    along = cv2.remap(magnitude, probes[..., 0].astype("f"), probes[..., 1].astype("f"), cv2.INTER_LINEAR)
    evidence = np.mean(np.minimum(along, 32), axis=1)
    penalty = (abs(first.ravel()) + abs(last.ravel())) / (2 * search)
    i = np.argmax(evidence - 4 * penalty)
    if evidence[i] < 6:
        return None
    a = start + normal * first.ravel()[i]
    b = end + normal * last.ravel()[i]
    return np.cross([*a, 1], [*b, 1])


def _snap(image, hull, mask_size):
    size = np.float32(image.size) - 1
    perimeter = cv2.arcLength(hull, True)
    for epsilon in (.012, .02, .032, .045, .065):
        polygon = cv2.approxPolyDP(hull, epsilon * perimeter, True)
        if len(polygon) == 4:
            break
    else:
        return []
    approx = polygon[:, 0].astype("f") / (mask_size - 1) * size
    if cv2.contourArea(approx, oriented=True) < 0:
        approx = approx[::-1]
    gray = cv2.GaussianBlur(np.asarray(image.convert("L")), (3, 3), 0)
    gradient = [cv2.Sobel(gray, cv2.CV_32F, dx, 1-dx, ksize=3, scale=.25) for dx in (1, 0)]
    search = max(6, .10 * cv2.contourArea(approx) ** .5)
    lines = [_rail(gradient, a, b, search) for a, b in zip(approx, np.roll(approx, -1, axis=0))]
    if any(line is None for line in lines):
        return []
    corners = np.cross(np.roll(lines, 1, axis=0), lines)
    if np.min(abs(corners[:, 2])) < 1e-4:
        return []
    quad = np.float32(corners[:, :2] / corners[:, 2:] / size)
    if np.any(quad < -.01) or np.any(quad > 1.01) or not cv2.isContourConvex(quad):
        return []
    quad = np.clip(quad, 0, 1)
    if not cv2.isContourConvex(quad) or cv2.contourArea(quad, oriented=True) <= 0:
        return []
    return np.roll(quad, -np.argmin(quad.sum(axis=1)), axis=0).tolist()


def propose_corners(image, mask, existing_corners=()):
    """Fit the mask to image edges, returning a proposal the student can inspect."""
    if min(image.size) < 80:
        return []
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return []
    largest = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(largest)
    if area < mask.size * .045 or sum(cv2.contourArea(c) >= .48 * area for c in contours) > 1:
        return []
    hull = cv2.convexHull(largest)
    visible = np.zeros_like(mask)
    cv2.drawContours(visible, [largest], -1, 1, cv2.FILLED)
    mask_size = np.array(mask.shape[::-1], dtype=np.float32)

    def agreement(quad):
        if not len(quad):
            return 0
        polygon = np.zeros_like(mask)
        cv2.fillConvexPoly(polygon, np.int32(np.round(np.asarray(quad) * (mask_size - 1))), 1)
        return (polygon & visible).sum() / max(1, (polygon | visible).sum())

    if agreement(existing_corners) >= .70:
        return existing_corners
    reduced = image.copy()
    reduced.thumbnail((960, 960), Image.Resampling.LANCZOS)
    snapped = _snap(reduced, hull, mask_size)
    if agreement(snapped) >= .72:
        return snapped

    # If the coarse corners do not snap to four rails, re-run geometry around the mask.
    x, y, w, h = cv2.boundingRect(hull)
    margin = .17 * max(w, h)
    size = np.array(image.size)
    lower = np.maximum(0, np.array([x, y]) - margin) / mask_size
    upper = np.minimum(mask_size, np.array([x+w, y+h]) + margin) / mask_size
    left, top = np.floor(lower * size).astype(int)
    right, bottom = np.ceil(upper * size).astype(int)
    crop = detect_corners(image.crop((left, top, right, bottom)))
    if crop:
        quad = (np.array([left, top]) + np.array(crop) * [right-left-1, bottom-top-1]) / (size - 1)
        if agreement(quad) >= .65:
            return quad.tolist()
    return []
