"""Deterministic Pillow visual baseline comparison with masks & tolerance (SRS v2.0 P3-05)."""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw


@dataclass(frozen=True)
class VisualDiffResult:
    comparable: bool
    status: str  # "match" | "diff_detected" | "incomparable"
    diff_percent: float
    changed_pixels: int
    total_pixels: int
    dimensions: str
    reason: str
    diff_image_bytes: bytes | None = None


def compare_screenshots(
    baseline_bytes: bytes,
    current_bytes: bytes,
    *,
    tolerance_percent: float = 0.5,
    pixel_threshold: int = 12,
    masks: list[tuple[int, int, int, int]] | None = None,
) -> VisualDiffResult:
    """Compare two PNG/JPEG screenshots at matching dimensions with optional dynamic masks.

    A diff is strictly a candidate change — never an automatically confirmed defect.
    """
    base_img = Image.open(io.BytesIO(baseline_bytes)).convert("RGB")
    curr_img = Image.open(io.BytesIO(current_bytes)).convert("RGB")

    if base_img.size != curr_img.size:
        return VisualDiffResult(
            comparable=False,
            status="incomparable",
            diff_percent=0.0,
            changed_pixels=0,
            total_pixels=0,
            dimensions=f"{base_img.size[0]}x{base_img.size[1]} vs {curr_img.size[0]}x{curr_img.size[1]}",
            reason=(
                f"Incomparable image dimensions: baseline {base_img.size} != current {curr_img.size}. "
                "Capture at matching viewport and DPR."
            ),
        )

    # Apply neutral gray masks to ignore approved dynamic regions (timestamps, IDs, etc.)
    if masks:
        draw_b = ImageDraw.Draw(base_img)
        draw_c = ImageDraw.Draw(curr_img)
        for x1, y1, x2, y2 in masks:
            draw_b.rectangle([x1, y1, x2, y2], fill=(128, 128, 128))
            draw_c.rectangle([x1, y1, x2, y2], fill=(128, 128, 128))

    diff = ImageChops.difference(base_img, curr_img)
    width, height = base_img.size
    total_pixels = width * height
    changed_pixels = 0
    diff_bytes = diff.tobytes()

    overlay = curr_img.copy()
    highlight = Image.new("RGB", (width, height), (255, 48, 48))
    mask_data = bytearray(total_pixels)

    for idx in range(total_pixels):
        base = idx * 3
        if max(diff_bytes[base], diff_bytes[base + 1], diff_bytes[base + 2]) > pixel_threshold:
            changed_pixels += 1
            mask_data[idx] = 160

    mask_img = Image.frombytes("L", (width, height), bytes(mask_data))
    overlay.paste(highlight, (0, 0), mask_img)

    out = io.BytesIO()
    overlay.save(out, format="PNG")

    pct = round((changed_pixels / total_pixels) * 100.0, 3) if total_pixels else 0.0
    status = "diff_detected" if pct > tolerance_percent else "match"
    return VisualDiffResult(
        comparable=True,
        status=status,
        diff_percent=pct,
        changed_pixels=changed_pixels,
        total_pixels=total_pixels,
        dimensions=f"{width}x{height}",
        reason=(
            f"{pct:.3f}% pixels changed (threshold {tolerance_percent:.3f}%)."
            if status == "diff_detected"
            else f"Within tolerance ({pct:.3f}% <= {tolerance_percent:.3f}%)."
        ),
        diff_image_bytes=out.getvalue(),
    )
