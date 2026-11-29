"""Locate a board surface using local color and projective geometry."""

from itertools import combinations

import cv2
import numpy as np
from PIL import Image


def detect_corners(image):
    """Return normalized clockwise corners, or [] if the evidence is ambiguous."""
    small = image.copy()
    small.thumbnail((960, 960))
    rgb = np.asarray(small.convert("RGB"))
    height, width = rgb.shape[:2]
    if min(height, width) < 80:
        return []

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    smooth_rgb = cv2.GaussianBlur(rgb, (5, 5), 0).astype(np.float32)
    bounds = np.float32([width - 1, height - 1])
    scale = min(bounds)
    candidates = []
    for mask, polarity in _surface_masks(rgb, gray):
        for surface, contours, area, narrow_stack in _surfaces(mask, polarity):
            extension_mask = mask if narrow_stack else None
            candidate = _candidate(surface, contours, area, smooth_rgb, gray, bounds, scale, polarity, extension_mask)
            if candidate is not None:
                candidates.append(candidate)

    if not candidates:
        candidates = _framed_candidates(gray, smooth_rgb, bounds, scale)
    if not candidates:
        candidates = _fragmented_frame(gray, smooth_rgb, bounds, scale)
    if not candidates:
        candidates = _recover_frame(gray, smooth_rgb, bounds, scale)
    if not candidates:
        return []
    candidates.sort(key=lambda result: result[0], reverse=True)
    score, points, area = candidates[0]
    for other_score, other, other_area in candidates[1:]:
        if other_score < score - 0.13:
            break
        overlap, _ = cv2.intersectConvexConvex(points, other)
        if overlap < 0.76 * min(area, other_area) and other_area >= 0.7 * area:
            return []
    return (_orient(points, bounds) / bounds).tolist()


def _surface_masks(rgb, gray):
    smooth = cv2.medianBlur(rgb, 5)
    red, green, blue = smooth.astype(np.int16).transpose(2, 0, 1)
    # A channel lead relative to brightness survives shade and moderate glare.
    yield (green - red >= np.maximum(3, green // 25)) & (green - blue >= 2), 0
    yield (blue - red >= np.maximum(8, blue // 12)) & (blue - green >= 5), 0

    lightness = cv2.GaussianBlur(gray, (5, 5), 0)
    threshold, _ = cv2.threshold(lightness, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    if 9 < threshold < 248:
        yield lightness <= threshold, -1
        yield lightness > threshold, 1
        # The second sweep helps when foreground objects or highlights shift Otsu's split.
        if threshold > 44:
            yield lightness <= threshold - 18, -1
        if threshold < 224:
            yield lightness > threshold + 18, 1


def covers_colored_surface(image, corners):
    """Confirm a frame covers the colored board, allowing separate blank panels."""
    if not corners:
        return False
    small = image.copy()
    small.thumbnail((480, 480))
    rgb = np.asarray(small.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    frame = np.zeros(gray.shape, dtype=np.uint8)
    points = np.rint(np.asarray(corners) * [small.width - 1, small.height - 1]).astype(np.int32)
    cv2.fillConvexPoly(frame, points, 1)
    inside = frame.astype(bool)
    for surface, polarity in _surface_masks(rgb, gray):
        if polarity:
            break
        covered = np.count_nonzero(surface & inside)
        if covered < .70 * inside.sum():
            continue
        if covered >= .985 * surface.sum() or _only_blank_panels_outside(surface, inside, gray):
            return True
    return False


def _only_blank_panels_outside(surface, inside, gray):
    # The rails separate panels, even when desks or people break their outlines.
    # Check for strokes inside the color mask, away from rails and occluders.
    kernel = np.ones((5, 5), dtype=np.uint8)
    panel_mask = cv2.morphologyEx(surface.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(panel_mask)
    margin = np.ones((7, 7), dtype=np.uint8)
    frame_area = inside.sum()
    gray = gray.astype(np.float32)
    detail = np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 1.8)) > 7
    unverified = 0
    verified_blank = False
    for index in range(1, count):
        x, y, width, height, area = stats[index]
        window = np.s_[y:y + height, x:x + width]
        panel = labels[window] == index
        outside = np.count_nonzero(panel & surface[window] & ~inside[window])
        if not outside:
            continue
        if area < .005 * frame_area or (panel & inside[window]).sum() > .015 * area:
            unverified += outside
            continue
        core = cv2.erode(panel.astype(np.uint8), margin, borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
        if core.sum() < .45 * area or np.any(detail[window] & core):
            unverified += outside
            continue
        verified_blank = True
    return verified_blank and unverified <= .015 * surface.sum()


def colored_board_panels(image):
    """Identify large, compact writing surfaces, including aligned sliding panels."""
    image = image.copy()
    image.thumbnail((640, 640))
    rgb = np.asarray(image.convert("RGB"))
    h, w = rgb.shape[:2]
    if min(h, w) < 80:
        return None
    red, green, blue = cv2.medianBlur(rgb, 5).astype(np.int16).transpose(2, 0, 1)
    # Chalkboards can look cyan in shadow. Require both channels to lead red.
    surface = ((green - red >= 7) & (blue - red >= 5) & (abs(green - blue) <= 12)).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    surface = cv2.morphologyEx(surface, cv2.MORPH_CLOSE, kernel)
    surface = cv2.morphologyEx(surface, cv2.MORPH_OPEN, kernel)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(surface)
    panels = []
    for index, (x, y, width, height, area) in enumerate(stats[1:], 1):
        if area < .09 * w * h or width < .38 * w or height < .14 * h or area < .72 * width * height:
            continue
        panel = (labels == index).astype(np.uint8)
        contours, _ = cv2.findContours(panel, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        panels.append((area, max(contours, key=cv2.contourArea)))
    if not panels:
        return None
    panels.sort(key=lambda item: item[0], reverse=True)
    primary = panels[0][1]
    if any(not _aligned_panels(primary, contour) for _, contour in panels[1:]):
        return None
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.drawContours(mask, [contour for _, contour in panels], -1, 1, cv2.FILLED)
    return mask, len(panels)


def stacked_board_crop(image, *, include=()):
    """Use a padded rectangular crop when a stack has no reliable four-corner fit."""
    result = colored_board_panels(image)
    if result is None or result[1] < 2:
        return []
    mask, _ = result
    x, y, width, height = cv2.boundingRect(mask)
    h, w = mask.shape
    if width * height >= .90 * w * h:
        return []
    pad = round(.025 * min(h, w))
    l, t = max(0, x - pad) / (w - 1), max(0, y - pad) / (h - 1)
    r, b = min(w - 1, x + width - 1 + pad) / (w - 1), min(h - 1, y + height - 1 + pad) / (h - 1)
    if any(not (l <= px <= r and t <= py <= b) for px, py in include):
        return []
    return [[l, t], [r, t], [r, b], [l, b]]


def detect_page_corners(image):
    """Return a single well-separated sheet with four supported edges and writing."""
    small = image.copy()
    small.thumbnail((640, 640))
    rgb = np.asarray(small.convert("RGB"))
    h, w = rgb.shape[:2]
    if min(h, w) < 80:
        return []
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    paper = ((gray >= 145) & (np.ptp(rgb, axis=2) <= 32)).astype(np.uint8)
    paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(paper, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    bounds = np.float32([w - 1, h - 1])
    candidates = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not .025 * w * h <= area <= .86 * w * h:
            continue
        outline = cv2.convexHull(contour)
        polygon = cv2.approxPolyDP(outline, .023 * cv2.arcLength(outline, True), True)
        if len(polygon) != 4:
            continue
        quad = polygon[:, 0].astype(np.float32)
        if (area < .88 * cv2.contourArea(quad) or np.any(quad < 4) or np.any(quad > bounds - 4)
                or not _has_marks(quad, gray, min(h, w), 1)):
            continue
        # Start with the visual top edge to preserve portrait pages.
        edges = np.roll(quad, -1, axis=0) - quad
        lengths = np.linalg.norm(edges, axis=1)
        if min(lengths) < .07 * min(h, w) or max(lengths) > 2.5 * min(lengths):
            continue
        angles = np.abs(np.sum(edges * np.roll(edges, -1, axis=0), axis=1)) / (lengths * np.roll(lengths, -1))
        if np.max(angles) > .32:
            continue
        if cv2.contourArea(quad, oriented=True) < 0:
            quad = quad[::-1]
        top_edge = int(np.argmin((quad[:, 1] + np.roll(quad[:, 1], -1)) / 2))
        candidates.append((area, np.roll(quad, -top_edge, axis=0)))
    if not candidates:
        return []
    candidates.sort(key=lambda item: item[0], reverse=True)
    if len(candidates) > 1 and candidates[1][0] >= .65 * candidates[0][0]:
        return []
    quad = candidates[0][1]
    # Retain narrow margins when the bright component falls just inside the paper edge.
    center = quad.mean(axis=0)
    return ((center + 1.045 * (quad - center)).clip(0, bounds) / bounds).tolist()


def _surfaces(mask, polarity):
    height, width = mask.shape
    if mask.mean() < 0.09 or mask.mean() > 0.98:
        return
    kernel_size = 2 * max(2, round(min(width, height) * 0.004)) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    cleaned = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, kernel)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(cleaned)
    components = []
    narrow = []
    scale = min(width, height)
    for index, (x, y, w, h, area) in enumerate(stats[1:], 1):
        main = area >= 0.07 * mask.size and min(w, h) >= 0.12 * scale
        slim = (polarity == 0 and area >= 0.02 * mask.size and max(w, h) >= 0.5 * scale
                and x > 1 and y > 1 and x + w < width - 1 and y + h < height - 1)
        if area < 0.29 * w * h or not (main or slim):
            continue
        selected = (labels[y:y+h, x:x+w] == index).astype(np.uint8)
        contours, _ = cv2.findContours(selected, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE, offset=(x, y))
        if not contours:
            continue
        outline = max(contours, key=cv2.contourArea)
        if main:
            components.append((index, outline, area))
        else:
            short, long = sorted(cv2.minAreaRect(outline)[1])
            if 0.03 * scale <= short <= 0.17 * long:
                narrow.append((index, outline, area))
    components.sort(key=lambda component: component[2], reverse=True)
    components = components[:3]
    for index, outline, area in components:
        if area >= 0.12 * mask.size:
            yield labels == index, [outline], area, False
    for first, second in combinations(components, 2):
        if _aligned_panels(first[1], second[1]):
            yield (labels == first[0]) | (labels == second[0]), [first[1], second[1]], first[2] + second[2], False
    # A narrow strip can be the exposed portion of a sliding panel. Keep it
    # only beside a full-sized surface with matching endpoints and a tight gap.
    for slim in sorted(narrow, key=lambda component: component[2], reverse=True)[:3]:
        for main in components:
            if main[2] >= 0.12 * mask.size and _aligned_panels(main[1], slim[1], gap_limit=0.035):
                yield (labels == main[0]) | (labels == slim[0]), [main[1], slim[1]], main[2] + slim[2], True


def _aligned_panels(first, second, gap_limit=0.085):
    rectangle = cv2.boxPoints(cv2.minAreaRect(first))
    sides = np.roll(rectangle, -1, axis=0) - rectangle
    length = np.linalg.norm(sides, axis=1)
    axis = sides[length.argmax()] / length.max()
    normal = np.float32([-axis[1], axis[0]])
    first_along, second_along = (first[:, 0] * axis).sum(axis=1), (second[:, 0] * axis).sum(axis=1)
    first_down, second_down = (first[:, 0] * normal).sum(axis=1), (second[:, 0] * normal).sum(axis=1)
    width = np.ptp(first_along)
    gap = max(first_down.min(), second_down.min()) - min(first_down.max(), second_down.max())
    return (
        abs(first_along.min() - second_along.min()) < 0.14 * width
        and abs(first_along.max() - second_along.max()) < 0.14 * width
        and -0.07 * width < gap < gap_limit * width
    )


def _line_options(contours, scale):
    outline = np.concatenate(contours)
    hull = cv2.convexHull(outline)
    center = outline[:, 0].mean(axis=0)
    segments = []
    for contour in (*contours, hull):
        points = cv2.approxPolyDP(contour, 0.009 * scale, True)[:, 0].astype(np.float32)
        segments.extend(zip(points, np.roll(points, -1, axis=0)))
    segments.sort(key=lambda segment: np.linalg.norm(segment[1] - segment[0]), reverse=True)

    lines = []
    for start, end in segments:
        delta = end - start
        length = np.linalg.norm(delta)
        if length < 0.115 * scale:
            break
        normal = np.array([delta[1], -delta[0]]) / length
        if normal @ (center - start) > 0:
            normal = -normal
        offset = normal @ start
        if np.mean((outline[:, 0] * normal).sum(axis=1) > offset + 0.013 * scale) > 0.18:
            continue
        if _duplicate_line(normal, offset, center, lines, 0.009 * scale):
            continue
        lines.append(np.float32([*normal, -offset]))
        if len(lines) == 10:
            break
    return np.array(lines)


def _duplicate_line(normal, offset, center, lines, tolerance):
    depth = normal @ center - offset
    return any(
        normal @ line[:2] > 0.9985 and abs(depth - (line[:2] @ center + line[2])) < tolerance
        for line in lines
    )


def _quadrilaterals(lines, area_range, bounds, scale):
    if len(lines) < 4:
        return []
    # Intersect adjacent outward-facing support lines, including when their corner is hidden.
    lines = lines[np.argsort(np.arctan2(lines[:, 1], lines[:, 0]))]
    choices = lines[np.array(list(combinations(range(len(lines)), 4)))]
    following = np.roll(choices, -1, axis=1)
    intersection = np.cross(choices, following)
    possible = np.all(intersection[:, :, 2] > 0.34, axis=1)
    intersection = intersection[possible]
    points = intersection[:, :, :2] / intersection[:, :, 2:]
    points = points[np.all((points >= -0.025 * scale) & (points <= bounds + 0.025 * scale), axis=(1, 2))]
    points = np.clip(points, 0, bounds)
    for quad in points:
        if not cv2.isContourConvex(quad):
            continue
        size = cv2.contourArea(quad)
        if not area_range[0] <= size <= area_range[1]:
            continue
        lengths = np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
        if lengths.min() < 0.10 * scale:
            continue
        yield quad, size, lengths


def _candidate(surface, contours, area, rgb, gray, bounds, scale, polarity, extension_mask):
    area_range = max(area * 0.76, 0.14 * bounds.prod()), min(area * 1.66, 0.96 * bounds.prod())
    possibilities = _quadrilaterals(_line_options(contours, scale), area_range, bounds, scale)
    small = surface[::4, ::4]
    surface_pixels = np.count_nonzero(small)
    best = None
    centers = [cv2.minAreaRect(outline)[0] for outline in contours] if extension_mask is not None else []
    for quad, size, lengths in possibilities:
        opposing = (max(lengths[0], lengths[2]), max(lengths[1], lengths[3]))
        if any(cv2.pointPolygonTest(quad, center, False) < 0 for center in centers):
            continue
        if polarity and max(opposing) < 1.32 * min(opposing):
            continue
        # A bright wall can fill the image edge and lack a visible frame.
        if polarity == 1 and _has_clipped_side(quad, bounds, 0.005 * scale):
            continue
        if best is not None and np.max(np.abs(best[1] - quad)) < 0.006 * scale:
            continue
        raster = np.zeros(small.shape, np.uint8)
        cv2.fillConvexPoly(raster, np.int32(np.round(quad / 4)), 1)
        selected = raster.astype(bool)
        coverage = np.count_nonzero(small & selected)
        quad_pixels = np.count_nonzero(selected)
        if coverage < 0.76 * surface_pixels or coverage < 0.61 * quad_pixels:
            continue
        full_frame_surface = polarity == 0 and size > 0.5 * bounds.prod()
        edge_score = _edge_support(quad, lengths, rgb, bounds, scale, full_frame_surface, extension_mask)
        if edge_score is None:
            continue
        if polarity and not _has_marks(quad, gray, scale, polarity):
            continue
        # Favor precise, extensive perimeter evidence and a crop that retains the entire surface.
        certainty = edge_score + 0.33 * coverage / max(surface_pixels, quad_pixels)
        certainty += 0.31 * (size / bounds.prod())**0.5 + (0.09 if polarity == 0 else 0)
        if len(contours) > 1:
            certainty += 0.14
        if best is None or certainty > best[0]:
            best = certainty, quad, size
    return best


def _framed_candidates(gray, rgb, bounds, scale):
    # A thin rail can separate a whiteboard from a similarly bright wall when
    # thresholding the surface itself does not produce a closed component.
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 24, 70)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:8]:
        area = cv2.contourArea(contour)
        if not 0.10 * bounds.prod() <= area <= 0.87 * bounds.prod():
            continue
        polygon = cv2.approxPolyDP(contour, 0.012 * cv2.arcLength(contour, True), True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        quad = polygon[:, 0].astype(np.float32)
        if cv2.contourArea(quad, oriented=True) < 0:
            quad = quad[::-1].copy()
        sides = np.roll(quad, -1, axis=0) - quad
        lengths = np.linalg.norm(sides, axis=1)
        axes = np.maximum(lengths[:2], lengths[2:])
        if lengths.min() < 0.1 * scale or not 1.32 <= max(axes) / min(axes) <= 3.7:
            continue
        edges = _edge_support(quad, lengths, rgb, bounds, scale)
        if edges is None or edges < 0.82:
            continue
        if not _has_board_interior(quad, gray, rgb, bounds):
            continue
        candidates.append((edges + 0.31 * (area / bounds.prod())**0.5, quad, cv2.contourArea(quad)))
    return candidates


def _fragmented_frame(gray, rgb, bounds, scale):
    """Recover rails that are visible in segments and separated by glare or an occluder."""
    segments, *_ = cv2.createLineSegmentDetector().detect(gray)
    if segments is None:
        return []
    segments = segments.reshape(-1, 2, 2)
    sides = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(sides, axis=1)
    center = bounds / 2
    lines = []
    for i in np.argsort(lengths)[::-1]:
        # Glare can break a long rail into short individually visible segments.
        if lengths[i] < 0.09 * scale:
            break
        normal = np.array([sides[i, 1], -sides[i, 0]]) / lengths[i]
        start = segments[i, 0]
        if normal @ (center - start) > 0:
            normal = -normal
        offset = normal @ start
        if _duplicate_line(normal, offset, center, lines, 0.016 * scale):
            continue
        lines.append(np.float32([*normal, -offset]))
        if len(lines) == 14:
            break

    candidates = []
    area_range = 0.18 * bounds.prod(), 0.84 * bounds.prod()
    for quad, area, lengths in _quadrilaterals(np.array(lines), area_range, bounds, scale):
        if ((quad < 0.012 * scale) | (quad > bounds - 0.012 * scale)).any():
            continue
        axis_lengths = np.maximum(lengths[:2], lengths[2:])
        ratio = max(axis_lengths) / min(axis_lengths)
        if not 1.30 <= ratio <= 3.4:
            continue
        edges = _edge_support(quad, lengths, rgb, bounds, scale)
        if edges is None or edges < 0.76:
            continue
        if not _has_board_interior(quad, gray, rgb, bounds):
            continue
        candidates.append((edges + 0.31 * (area / bounds.prod())**0.5, quad, area))
    return candidates


def _recover_frame(gray, rgb, bounds, scale):
    # Intersect fitted rails without assuming the board contains the image
    # center. Up to reversal, each set of four rails has three cyclic orders.
    rails = _fitted_rails(gray, scale)
    if len(rails) < 4:
        return []
    equations = np.array([equation for _, equation, _, _ in rails])
    choices = np.array(list(combinations(range(len(rails)), 4)))
    orders = np.concatenate((choices, choices[:, [0, 1, 3, 2]], choices[:, [0, 2, 1, 3]]))
    lines = equations[orders]
    crossings = np.cross(lines, np.roll(lines, 1, axis=1))
    usable = np.all(np.abs(crossings[:, :, 2]) > 0.42, axis=1)
    crossings = crossings[usable]
    points = crossings[:, :, :2] / crossings[:, :, 2:]
    usable_points = np.all((points >= 0) & (points <= bounds), axis=(1, 2))

    candidates = []
    image_area = bounds.prod()
    for quad, order in zip(points[usable_points], orders[usable][usable_points]):
        if not cv2.isContourConvex(quad):
            continue
        area = cv2.contourArea(quad, oriented=True)
        if not 0.14 * image_area <= abs(area) <= 0.83 * image_area:
            continue
        sides = np.roll(quad, -1, axis=0) - quad
        lengths = np.linalg.norm(sides, axis=1)
        axes = np.maximum(lengths[:2], lengths[2:])
        if lengths.min() < 0.12 * scale or not 1.28 <= max(axes) / min(axes) <= 3.4:
            continue
        coverage = []
        for start, end, index in zip(quad, np.roll(quad, -1, axis=0), order):
            _, _, direction, intervals = rails[index]
            low, high = sorted((start @ direction, end @ direction))
            overlap = np.maximum(0, np.minimum(intervals[:, 1], high) - np.maximum(intervals[:, 0], low))
            coverage.append(overlap.sum() / (high - low))
        # Require actual rail fragments inside each side. This excludes
        # quadrilaterals formed from the extensions of unrelated lines.
        if min(coverage) < 0.36 or np.mean(coverage) < 0.70:
            continue
        if area < 0:
            quad = quad[::-1].copy()
            lengths = np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
        edges = _edge_support(quad, lengths, rgb, bounds, scale, recovery=True)
        if edges is None or not _has_board_interior(quad, gray, rgb, bounds):
            continue
        score = edges + 0.22 * np.mean(coverage) + 0.24 * (abs(area) / image_area)**0.5
        candidates.append((score, quad, abs(area)))
    return candidates


def _fitted_rails(gray, scale):
    # A light blur smooths raster steps along faint slanted boundaries.
    smooth = cv2.GaussianBlur(gray, (3, 3), 0)
    segments, *_ = cv2.createLineSegmentDetector(quant=1.0).detect(smooth)
    if segments is None:
        return []
    segments = segments.reshape(-1, 2, 2)
    delta = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(delta, axis=1)
    longest = np.argsort(lengths)[::-1][:160]
    selected = longest[lengths[longest] >= 0.028 * scale]
    segments = segments[selected]
    directions = delta[selected] / lengths[selected, None]
    unused = np.ones(len(segments), dtype=bool)
    rails = []
    for index, direction in enumerate(directions):
        if not unused[index]:
            continue
        normal = np.float32([direction[1], -direction[0]])
        distance = np.max(np.abs((segments - segments[index, 0]) @ normal), axis=1)
        aligned = unused & (np.abs(directions @ direction) >= 0.998) & (distance <= max(1.6, 0.003 * scale))
        unused[aligned] = False
        endpoints = segments[aligned]
        dx, dy, x, y = cv2.fitLine(endpoints.reshape(-1, 2), cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        direction = np.float32([dx, dy])
        intervals = np.sort(endpoints @ direction, axis=1)
        merged = []
        for start, end in intervals[np.argsort(intervals[:, 0])]:
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(end, merged[-1][1])
            else:
                merged.append([start, end])
        intervals = np.float32(merged)
        coverage = np.sum(intervals[:, 1] - intervals[:, 0])
        if coverage >= 0.085 * scale:
            equation = np.float32([dy, -dx, dx * y - dy * x])
            rails.append((coverage, equation, direction, intervals))
    rails.sort(key=lambda rail: rail[0], reverse=True)
    return rails[:16]


def _edge_support(quad, lengths, rgb, bounds, scale, allow_clipped=False, extension_mask=None, *, recovery=False):
    starts = quad
    ends = np.roll(quad, -1, axis=0)
    axis = (ends - starts) / lengths[:, None]
    normals = np.column_stack((-axis[:, 1], axis[:, 0]))
    samples = np.linspace(0.045, 0.955, 52, dtype=np.float32)
    points = starts[:, None, :] + samples[None, :, None] * (ends - starts)[:, None, :]
    distance = max(4, scale * 0.009)
    inside = points + distance * normals[:, None]
    outside = points - distance * normals[:, None]
    outside_frame = np.any((outside < 0) | (outside > bounds), axis=2)

    def colors(positions):
        x, y = np.int32(np.round(np.clip(positions, 0, bounds))).transpose(2, 0, 1)
        return rgb[y, x]

    inner, outer, center = colors(inside), colors(outside), colors(points)
    peak = np.max(np.maximum(np.abs(inner - center), np.abs(center - outer)), axis=2)
    contrast = np.maximum(peak, np.max(np.abs(inner - outer), axis=2))
    inner_gradient = np.max(np.abs(colors(points + 3 * distance * normals[:, None]) - inner), axis=2)
    outer_gradient = np.max(np.abs(colors(points - 3 * distance * normals[:, None]) - outer), axis=2)
    # A surface boundary is a localized color transition. A broad shadow can
    # follow a contour from thresholding but still continues across that contour.
    local_gradient = 0.7 * np.minimum(inner_gradient, outer_gradient) + 0.3 * np.maximum(inner_gradient, outer_gradient)
    localized = (contrast >= 9) & (peak >= 6) & (peak >= 4 + 0.58 * local_gradient)
    if recovery:
        # A drawn box, rail or shadow line alone does not establish where
        # the writing surface ends. Look for a sustained change across it.
        step = inner - outer
        bright_step = ((step >= 5) & ~outside_frame[:, :, None]).mean(axis=1)
        dark_step = ((step <= -5) & ~outside_frame[:, :, None]).mean(axis=1)
        transitions = np.maximum(bright_step, dark_step).max(axis=1)
        if np.count_nonzero(transitions >= 0.50) < 3:
            return None
        weak = (contrast >= 6) & (peak >= 4) & (peak >= 2 + 0.65 * local_gradient)
        localized |= weak & (weak.mean(axis=1) >= 0.50)[:, None]
        scores = (localized & ~outside_frame).mean(axis=1)
        if scores.min() < 0.32 or scores.mean() < 0.75 or np.count_nonzero(scores >= 0.70) < 3:
            return None
    supported = localized | outside_frame
    scores = supported.mean(axis=1)
    if not recovery and (scores.min() < 0.42 or scores.mean() < 0.68):
        return None
    visible = outside_frame.mean(axis=1) < 0.5
    if (visible & (scores >= 0.55)).sum() < (2 if allow_clipped else 3):
        return None

    # If both opposite sides continue through the same pair of corners, the
    # candidate likely ends on an internal divider or a stripe through the board.
    offsets = np.linspace(0.02 * scale, 0.095 * scale, 12, dtype=np.float32)
    extensions = np.stack((starts[:, None, :] - offsets[None, :, None] * axis[:, None, :],
                           ends[:, None, :] + offsets[None, :, None] * axis[:, None, :]), axis=0)
    for extension, other_end in ((extensions[0], False), (extensions[1], True)):
        inner = extension + distance * normals[:, None]
        outer = extension - distance * normals[:, None]
        in_frame = np.all((inner >= 0) & (inner <= bounds) & (outer >= 0) & (outer <= bounds), axis=2)
        contrast = np.max(np.abs(colors(inner) - colors(outer)), axis=2)
        supported = (contrast >= 15) & in_frame
        if extension_mask is not None:
            # Guide rails can continue beyond sliding panels into the wall.
            # A continuation must still have the panel color on the inside.
            x, y = np.int32(np.round(np.clip(inner, 0, bounds))).transpose(2, 0, 1)
            supported &= extension_mask[y, x]
        if other_end:
            end_support = supported.mean(axis=1)
        else:
            start_support = supported.mean(axis=1)
    if np.any((end_support >= 0.75) & (np.roll(start_support, 2) >= 0.75)):
        return None
    return scores.mean() - 0.3 * outside_frame.mean()


def _has_marks(quad, gray, scale, polarity):
    # Writing is locally brighter on a dark board and darker on a whiteboard.
    # Ignore the frame so that plain doors and solid wall panels are rejected.
    x, y, w, h = cv2.boundingRect(quad)
    region = gray[y:y+h:2, x:x+w:2].astype(np.float32)
    margin = quad.mean(axis=0)
    inner_quad = 0.84 * quad + 0.16 * margin
    interior = np.zeros(region.shape, np.uint8)
    cv2.fillConvexPoly(interior, np.int32(np.round((inner_quad - [x, y]) / 2)), 1)
    residual = polarity * (cv2.GaussianBlur(region, (0, 0), max(1.2, scale * 0.005)) - region)
    # Transitions on both sides of a stroke make it stronger than a smooth shading gradient.
    fraction = np.count_nonzero((residual > 10) & (interior != 0)) / max(1, interior.sum())
    return 0.002 <= fraction <= 0.23


def _has_board_interior(quad, gray, rgb, bounds):
    # A frame alone can belong to a window or screen. Check for separate,
    # writing-sized marks away from the frame, with either ink polarity.
    width, height = 576, 384
    target = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    matrix = cv2.getPerspectiveTransform(_orient(quad, bounds), target)
    panel = cv2.warpPerspective(gray, matrix, (width, height)).astype(np.float32)
    margin_x, margin_y = round(0.09 * width), round(0.09 * height)
    interior = panel[margin_y:-margin_y, margin_x:-margin_x]
    residual = cv2.GaussianBlur(interior, (0, 0), 3) - interior
    for polarity in (1, -1):
        mask = np.uint8(polarity * residual >= 11)
        _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
        _, _, w, h, area = stats.T
        marks = (area >= 5) & (w >= 2) & (h >= 6) & (w <= 0.10 * width) & (h <= 0.10 * height)
        marks &= (w <= 4 * h) & (h <= 7 * w)
        points = centers[marks]
        if len(points) >= 8 and np.all(np.ptp(points, axis=0) >= [0.44 * width, 0.17 * height]):
            return _has_uniform_chroma(rgb, matrix, width, height, margin_x, margin_y)
    return False


def _has_uniform_chroma(rgb, matrix, width, height, margin_x, margin_y):
    # Colored ink is sparse. A broad, connected change in hue or saturation
    # indicates another material inside the candidate, as in a framed exhibit.
    half_scale = np.diag([0.5, 0.5, 1.0]) @ matrix
    panel = cv2.warpPerspective(rgb, half_scale, (width // 2, height // 2))
    x, y = margin_x // 2, margin_y // 2
    chroma = -np.diff(panel[y:-y, x:-x], axis=2)
    background = np.median(chroma.reshape(-1, 2), axis=0)
    outliers = np.uint8(np.max(np.abs(chroma - background), axis=2) >= 30)
    _, _, stats, _ = cv2.connectedComponentsWithStats(outliers)
    return np.all(stats[1:, cv2.CC_STAT_AREA] <= 0.065 * outliers.size)


def _has_clipped_side(quad, bounds, margin):
    following = np.roll(quad, -1, axis=0)
    clipped = ((quad < margin) & (following < margin)) | ((quad > bounds - margin) & (following > bounds - margin))
    return clipped.any()


def _orient(quad, bounds):
    sides = np.roll(quad, -1, axis=0) - quad
    lengths = np.linalg.norm(sides, axis=1)
    axes = np.maximum(lengths[:2], lengths[2:])
    margin = 0.012 * min(bounds)
    if not _has_clipped_side(quad, bounds, margin) and max(axes) > 1.18 * min(axes):
        first = int(np.argmax(axes))
    else:
        first = int(np.argmax((np.abs(sides[:, 0]) / lengths).reshape(2, 2).mean(axis=0)))
    if sides[first, 0] < 0 or (abs(sides[first, 0]) < 1 and sides[first, 1] < 0):
        first += 2
    return np.roll(quad, -first, axis=0)


def model_crop(points, regions, *, min_area=.025):
    """Validate model geometry and express its text boxes in the rectified view."""
    if not isinstance(points, list) or len(points) != 4 or not all(
        isinstance(p, dict) and all(type(p.get(k)) in (float, int) and 0 <= p[k] <= 1 for k in ("x", "y"))
        for p in points
    ):
        return [], regions
    corners = [[p["x"], p["y"]] for p in points]
    quad = np.float32(corners)
    if not cv2.isContourConvex(quad) or cv2.contourArea(quad, oriented=True) < min_area:
        return [], regions
    target = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    matrix = cv2.getPerspectiveTransform(quad, target)
    mapped = []
    for region in regions:
        l, t, r, b = (region[k] for k in ("left", "top", "right", "bottom"))
        box = np.float32([[l, t], [r, t], [r, b], [l, b]])
        projected = cv2.perspectiveTransform(box[None], matrix)[0]
        # Keep the original if the proposed crop would cut into detected writing.
        if not np.isfinite(projected).all() or projected.min() < -0.02 or projected.max() > 1.02:
            return [], regions
        clipped = projected.clip(0, 1)
        left, top = clipped.min(axis=0).tolist()
        right, bottom = clipped.max(axis=0).tolist()
        if left >= right or top >= bottom:
            return [], regions
        mapped.append(dict(region, left=left, top=top, right=right, bottom=bottom))
    return corners, mapped


def expand_crop_to_writing(corners, writing):
    """Allow a limited extension around independently located writing."""
    quad = np.float32(corners)
    unit = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    points = np.float32([
        [x, y]
        for region in writing
        for x in (region["left"], region["right"])
        for y in (region["top"], region["bottom"])
    ])
    mapped = cv2.perspectiveTransform(points[None], cv2.getPerspectiveTransform(quad, unit))[0]
    if not np.isfinite(mapped).all():
        return []
    margin = .02
    left, top = np.minimum(mapped.min(axis=0) - margin, 0)
    right, bottom = np.maximum(mapped.max(axis=0) + margin, 1)
    if (left, top, right, bottom) == (0, 0, 1, 1):
        return corners
    if min(left, top) < -.35 or max(right, bottom) > 1.35:
        return []
    extended = np.float32([[[left, top], [right, top], [right, bottom], [left, bottom]]])
    restored = cv2.perspectiveTransform(extended, cv2.getPerspectiveTransform(unit, quad))[0]
    if not np.isfinite(restored).all() or restored.min() < -.001 or restored.max() > 1.001:
        return []
    restored = restored.clip(0, 1)
    if not cv2.isContourConvex(restored) or cv2.contourArea(restored, oriented=True) >= .95:
        return []
    return restored.tolist()


def rectify(image, corners, max_edge):
    source = np.float32(corners) * np.float32([image.width - 1, image.height - 1])
    top, right, bottom, left = np.linalg.norm(np.roll(source, -1, axis=0) - source, axis=1)
    width, height = max(top, bottom), max(left, right)
    scale = min(1, max_edge / max(width, height))
    w, h = max(2, round(width * scale)), max(2, round(height * scale))
    target = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    # Preserve small writing when the board occupies a fraction of a large photo.
    origin = np.maximum(0, np.floor(source.min(axis=0)).astype(int) - 2)
    end = np.minimum(image.size, np.ceil(source.max(axis=0)).astype(int) + 3)
    image = image.crop((*origin, *end))
    source -= origin
    original_size = np.float32(image.size)
    image.thumbnail((max_edge * 2, max_edge * 2), Image.Resampling.LANCZOS)
    source *= (np.float32(image.size) - 1) / np.maximum(1, original_size - 1)
    matrix = cv2.getPerspectiveTransform(source, target)
    rgb = np.asarray(image.convert("RGB"))
    return Image.fromarray(cv2.warpPerspective(rgb, matrix, (w, h), flags=cv2.INTER_CUBIC))


def has_paper_surface(image, corners):
    """Reject proposed page crops where the interior is mostly background."""
    rgb = np.asarray(rectify(image, corners, 360))
    height, width = rgb.shape[:2]
    if min(height, width) < 20:
        return False
    margin_y, margin_x = height // 12, width // 10
    interior = rgb[margin_y:-margin_y, margin_x:-margin_x]
    gray = cv2.cvtColor(interior, cv2.COLOR_RGB2GRAY)
    neutral = np.ptp(interior, axis=2) <= 34
    if neutral.mean() < .60:
        return False
    # Shaded paper can be consistently darker than the default threshold.
    # Keep the lower bound and the coverage requirement across all four bands.
    cutoff = np.clip(np.percentile(gray[neutral], 60) - 15, 115, 135)
    paper = neutral & (gray >= cutoff)
    return paper.mean() >= .60 and all(band.mean() >= .30 for band in np.array_split(paper, 4))


def align_text_regions(image, regions, *, refine=True, board_surface=True):
    """Snap single-line estimates only when nearby glyphs form one plausible line."""
    if not regions:
        return regions
    check_support = max(image.size) >= 1000
    image = image.copy()
    image.thumbnail((1400, 1400))
    surface = colored_board_panels(image) if board_surface else None
    gray = np.asarray(image.convert("L"))
    h, w = gray.shape
    edges = cv2.Canny(gray, 40, 100)
    glyphs = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(glyphs)
    # Exclude long frame edges, axes and speckle before joining letters into lines.
    widths, heights, areas = stats[:, 2:].T
    valid = (areas >= 5) & (widths < w * .11) & (heights < h * .16)
    valid[0] = False
    ink = valid[labels].astype(np.uint8)
    output = []
    for region in regions:
        x, y, r, b = np.array([region[k] for k in ("left", "top", "right", "bottom")]) * [w, h, w, h]
        rw, rh = r - x, b - y
        text = region["text"].strip()
        if not refine or len(text) < 3 or "\n" in text or min(rw, rh) < 5:
            output.append(region)
            continue
        advance = rw / len(text)
        mx, my = min(.06*w, .24*rw), min(.13*h, 1.4*rh)
        x0, y0 = max(0, int(x-mx)), max(0, int(y-my))
        x1, y1 = min(w, int(r+mx+1)), min(h, int(b+my+1))
        patch = ink[y0:y1, x0:x1]
        kernel = np.ones((3, max(3, min(75, round(2.4*advance)))), np.uint8)
        # Pad the search window so closing does not erode the last letters near its edge.
        border = kernel.shape[1]
        padded = np.pad(patch, ((2, 2), (border, border)))
        joined = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, kernel)[2:-2, border:-border]
        _, _, lines, _ = cv2.connectedComponentsWithStats(joined)
        expected_y = (y+b)/2
        matches = []
        for lx, ly, lw, lh, area in lines[1:]:
            if not (.62*rw <= lw <= 1.48*rw and .27*rh <= lh <= 1.7*rh and area > 2*lw):
                continue
            dx = abs(x0 + lx + lw/2 - (x+r)/2) / rw
            dy = abs(y0 + ly + lh/2 - expected_y) / rh
            if dx < .27 and dy < 1.0:
                matches.append((dy + dx + abs(np.log(lw/rw)), lx, ly, lw, lh))
        matches.sort()
        if not matches or (len(matches) > 1 and matches[1][0] - matches[0][0] < .35):
            output.append(region)
            continue
        _, lx, ly, lw, lh = matches[0]
        pad = max(2, round(.1*lh))
        output.append(dict(region, left=max(0, x0+lx-pad)/w, top=max(0, y0+ly-pad)/h,
                           right=min(w, x0+lx+lw+pad)/w, bottom=min(h, y0+ly+lh+pad)/h))
    if surface is not None:
        mask, _ = surface
        mh, mw = mask.shape
        def on_board(region):
            l, t, r, b = [region[key] for key in ("left", "top", "right", "bottom")]
            patch = mask[int(t*mh):int(np.ceil(b*mh)), int(l*mw):int(np.ceil(r*mw))]
            return patch.size and patch.mean() >= .70
        inside = [region for region in output if on_board(region)]
        outside_count = len(output) - len(inside)
        # Widespread misses indicate unreliable positions for this view as a whole.
        if outside_count >= 3 and outside_count * 3 >= len(output):
            return []
        output = inside
    if check_support:
        # Measure the original pixels, never the model's marked-up reference image.
        # Fine chalk strokes remain visible against the local background even on
        # boards with uneven lighting. A blank patch or a single board rail does not.
        background = cv2.GaussianBlur(gray, (0, 0), 3)
        strokes = cv2.absdiff(gray, background) >= 7
        def has_writing(region):
            l, t, r, b = [region[k] for k in ("left", "top", "right", "bottom")]
            patch = strokes[int(t*h):int(np.ceil(b*h)), int(l*w):int(np.ceil(r*w))]
            if not patch.size:
                return False
            return (np.count_nonzero(patch.any(axis=0)) >= .24 * patch.shape[1]
                    and np.count_nonzero(patch.any(axis=1)) >= .20 * patch.shape[0]
                    and patch.mean() >= .012)
        output = [region for region in output if has_writing(region)]
    return remove_region_conflicts(output)


def remove_region_conflicts(regions):
    """Deduplicate equal labels and suppress unresolved clashes between different labels."""
    hidden = set()
    for i, first in enumerate(regions):
        for j in range(i + 1, len(regions)):
            second = regions[j]
            width = min(first["right"], second["right"]) - max(first["left"], second["left"])
            height = min(first["bottom"], second["bottom"]) - max(first["top"], second["top"])
            if width <= 0 or height <= 0:
                continue
            first_area = (first["right"] - first["left"]) * (first["bottom"] - first["top"])
            second_area = (second["right"] - second["left"]) * (second["bottom"] - second["top"])
            overlap = width * height / (first_area + second_area - width * height)
            if overlap < .70:
                continue
            if "".join(first["text"].split()) == "".join(second["text"].split()):
                hidden.add(j)
            else:
                hidden.update((i, j))
    return [region for i, region in enumerate(regions) if i not in hidden]
