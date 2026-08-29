#!/usr/bin/env python3
"""
mcp-image-tools.py
MCP server for image inspection and manipulation, powered by ImageMagick's
magick.exe (classic processing) and gowall's gowall.exe (AI background removal).

Requires:
    pip install mcp

Directory example:
    K:\\mcp-tools\\mcp-image-tools\\
        mcp-image-tools.py
        config.json
        bin\\
            imagemagick\\
                magick.exe
            gowall\\
                gowall.exe
        temp\\

Transport:
    python mcp-image-tools.py --transport stdio                    (default)
    python mcp-image-tools.py --transport streamable-http --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

# MCP SDK v2; keep a fallback for older v1 (fastmcp) installations.
try:
    from mcp.server import MCPServer
    from mcp.server.mcpserver import Image
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer
    from mcp.server.fastmcp import Image


BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"

DEFAULT_CONFIG = {
    "magick_path": str(BASE_DIR / "bin" / "imagemagick" / "magick.exe"),
    "gowall_path": str(BASE_DIR / "bin" / "gowall" / "gowall.exe"),
    "gowall_bg_method": "u2net",
    "gowall_bg_preview": False,
    "gowall_bg_auto_confirm": True,
    "gowall_timeout_seconds": 600,
    "output_dir": str(BASE_DIR / "temp"),
    "command_timeout_seconds": 120,
    "default_quality": 85,
    "auto_show_after_edit": False,
    "inline_preview_max_dimension": 1024,
    "inline_preview_max_bytes": 2097152,
    "cleanup_stale_after_seconds": 3600,
}


def _coerce_like(raw: str, reference: Any) -> Any:
    """Coerce an environment variable string to match an existing config value's type."""
    if isinstance(reference, bool):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(reference, int):
        return int(raw)
    if isinstance(reference, float):
        return float(raw)
    return raw


def load_config() -> dict[str, Any]:
    cfg = DEFAULT_CONFIG.copy()

    if CONFIG_FILE.exists():
        try:
            user_cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(user_cfg, dict):
                cfg.update(user_cfg)
        except Exception as exc:
            raise RuntimeError(f"Invalid config.json: {exc}") from exc

    # Environment variables win over both the built-in defaults and
    # config.json -- e.g. a Docker/Portainer deployment sets MAGICK_PATH /
    # OUTPUT_DIR / GOWALL_PATH for the container's own paths without having
    # to fork or edit the checked-in config.json. Every config.json key has
    # a matching env var: its name upper-cased (magick_path -> MAGICK_PATH).
    for key in DEFAULT_CONFIG:
        env_value = os.environ.get(key.upper())
        if env_value is not None:
            cfg[key] = _coerce_like(env_value, cfg[key])

    return cfg


CONFIG = load_config()
MAGICK = Path(CONFIG["magick_path"]).expanduser()
GOWALL = Path(CONFIG["gowall_path"]).expanduser()


def _run_hidden(exe: Path, args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    """Run an executable without opening a console window on Windows, with stdin closed."""
    startupinfo = None
    creationflags = 0

    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        creationflags = subprocess.CREATE_NO_WINDOW

    return subprocess.run(
        [str(exe), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        startupinfo=startupinfo,
        creationflags=creationflags,
        check=False,
    )


def run_magick(args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    """Run magick.exe."""
    if not MAGICK.is_file():
        raise FileNotFoundError(
            f"magick.exe not found: {MAGICK}. "
            f"Set 'magick_path' in {CONFIG_FILE} (see bin/imagemagick/README.md for download info)."
        )

    return _run_hidden(MAGICK, args, timeout or int(CONFIG["command_timeout_seconds"]))


def run_gowall(args: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    """Run gowall.exe."""
    if not GOWALL.is_file():
        raise FileNotFoundError(
            f"gowall.exe not found: {GOWALL}. "
            f"Set 'gowall_path' in {CONFIG_FILE} (see bin/gowall/README.md for download info)."
        )

    return _run_hidden(GOWALL, args, timeout or int(CONFIG["gowall_timeout_seconds"]))


def _decode_subprocess_output(value: str | bytes | None) -> str:
    """Normalize a possibly-bytes, possibly-None subprocess output field (e.g. from a caught TimeoutExpired) to a stripped str."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip()
    return value.strip()


def validate_image_path(path: str) -> Path:
    p = Path(path).expanduser().resolve()

    if not p.exists():
        raise FileNotFoundError(f"Image does not exist: {p}")
    if not p.is_file():
        raise ValueError(f"Path is not a file: {p}")

    return p


def make_output_path(input_path: Path, output_path: str | None, label: str, ext: str | None = None) -> Path:
    """Resolve where a tool should write its output image.

    If output_path is given, use it as-is (creating parent dirs). Otherwise
    generate a unique path under output_dir, next to other temp results.
    """
    if output_path:
        p = Path(output_path).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    root = Path(CONFIG["output_dir"]).expanduser()
    root.mkdir(parents=True, exist_ok=True)

    safe_stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", input_path.stem).strip(" .") or "image"
    suffix = ext or input_path.suffix or ".png"
    if not suffix.startswith("."):
        suffix = "." + suffix

    return root / f"{safe_stem}_{label}_{int(time.time() * 1000)}{suffix}"


def build_preview(path: Path, max_dimension: int | None = None) -> Path | None:
    """Downscale path into a small JPEG preview under output_dir, for inline display.

    Previews are always JPEG (no alpha support), so any transparency is
    explicitly flattened onto white first — without "-background white
    -alpha remove", ImageMagick keeps the raw (usually black) RGB data
    behind transparent pixels instead of compositing them onto anything.
    """
    max_dim = int(max_dimension or CONFIG.get("inline_preview_max_dimension", 1024))

    preview_path = make_output_path(path, None, label="preview", ext=".jpg")
    proc = run_magick([
        str(path), "-auto-orient", "-resize", f"{max_dim}x{max_dim}>",
        "-background", "white", "-alpha", "remove", "-alpha", "off",
        "-strip", "-quality", "85", str(preview_path),
    ])

    if proc.returncode != 0 or not preview_path.is_file():
        return None

    max_bytes = int(CONFIG.get("inline_preview_max_bytes", 2 * 1024 * 1024))
    if preview_path.stat().st_size > max_bytes:
        # One more aggressive pass: half the dimension, lower quality.
        smaller = make_output_path(path, None, label="preview2", ext=".jpg")
        proc = run_magick([
            str(path), "-auto-orient", "-resize", f"{max_dim // 2}x{max_dim // 2}>",
            "-background", "white", "-alpha", "remove", "-alpha", "off",
            "-strip", "-quality", "60", str(smaller),
        ])
        preview_path.unlink(missing_ok=True)
        return smaller if proc.returncode == 0 and smaller.is_file() else None

    return preview_path


def with_preview(data: dict[str, Any], result_path: Path | None) -> Any:
    """Attach an inline image preview to a tool result when auto_show_after_edit is enabled."""
    if result_path is None or not bool(CONFIG.get("auto_show_after_edit", False)):
        return data

    preview = build_preview(result_path)
    if preview is None:
        return data

    return [data, Image(path=str(preview))]


def cleanup_stale_outputs() -> dict[str, Any]:
    """Remove leftover temp files older than cleanup_stale_after_seconds."""
    root = Path(CONFIG["output_dir"]).expanduser()
    if not root.exists():
        return {"ok": True, "removed": []}

    max_age = int(CONFIG.get("cleanup_stale_after_seconds", 3600))
    now = time.time()
    removed: list[str] = []

    for child in root.iterdir():
        if not child.is_file() or child.name == "README.md":
            continue
        try:
            age = now - child.stat().st_mtime
            if age >= max_age:
                child.unlink(missing_ok=True)
                removed.append(str(child))
        except OSError:
            continue

    return {"ok": True, "removed": removed}


def parse_identify_properties(verbose_output: str) -> dict[str, str]:
    """Extract the 'Properties:' block (EXIF/IPTC/XMP/...) from `identify -verbose` output."""
    props: dict[str, str] = {}
    in_properties = False

    for raw_line in verbose_output.splitlines():
        if raw_line.strip() == "Properties:":
            in_properties = True
            continue
        if not in_properties:
            continue
        if not raw_line.startswith(" "):
            break
        stripped = raw_line.strip()
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        props[key.strip()] = value.strip()

    return props


def get_dimensions(img: Path) -> tuple[int, int]:
    """Read an image's pixel width/height, for resolving relative draw coordinates."""
    proc = run_magick(["identify", "-format", "%w %h", str(img)])
    if proc.returncode != 0:
        raise RuntimeError(f"Could not read dimensions of {img}: {(proc.stderr or '').strip()}")

    w, h = proc.stdout.split()[:2]
    return int(w), int(h)


def resolve_coord(value: float, dimension: int) -> float:
    """Resolve a draw coordinate: values with abs() <= 1 are a fraction of
    `dimension` (e.g. 0.5 -> 50%); larger values are literal pixels."""
    return value * dimension if abs(value) <= 1 else value


def build_draw_args(color: str, thickness: int, fill_color: str | None) -> list[str]:
    return [
        "-strokewidth", str(thickness),
        "-stroke", color,
        "-fill", fill_color if fill_color else "none",
    ]


mcp = MCPServer("Image Tools")


# --- Analysis ---------------------------------------------------------

@mcp.tool()
def image_info(path: str) -> dict[str, Any]:
    """
    Inspect an image: format, dimensions, bit depth, colorspace, file size,
    and frame count (for animated GIF / multi-page formats).

    Flags corrupt/unreadable files instead of raising, so agents can check
    an image before doing anything else with it.
    """
    img = validate_image_path(path)

    proc = run_magick(["identify", "-format", "%m|%w|%h|%z|%[colorspace]|%B\n", str(img)])

    if proc.returncode != 0:
        return {
            "ok": False,
            "path": str(img),
            "message": "ImageMagick could not read this file (likely corrupt or unsupported).",
            "stderr": (proc.stderr or "").strip(),
            "return_code": proc.returncode,
        }

    lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
    fields = lines[0].split("|") if lines else []

    if len(fields) != 6:
        return {
            "ok": False,
            "path": str(img),
            "message": "Unexpected output from identify.",
            "stderr": (proc.stderr or "").strip(),
            "raw": proc.stdout,
        }

    fmt, width, height, depth, colorspace, size_bytes = fields

    return {
        "ok": True,
        "path": str(img),
        "format": fmt,
        "width": int(width),
        "height": int(height),
        "bit_depth": int(depth),
        "colorspace": colorspace,
        "file_size_bytes": int(size_bytes) if size_bytes.isdigit() else None,
        "frame_count": len(lines),
    }


@mcp.tool()
def image_metadata(path: str) -> dict[str, Any]:
    """Return EXIF / IPTC / XMP / format-specific metadata properties for an image."""
    img = validate_image_path(path)

    proc = run_magick(["identify", "-verbose", str(img)])

    return {
        "ok": proc.returncode == 0,
        "path": str(img),
        "properties": parse_identify_properties(proc.stdout or ""),
        "stderr": (proc.stderr or "").strip() if proc.returncode != 0 else "",
        "return_code": proc.returncode,
    }


@mcp.tool()
def image_compare(path_a: str, path_b: str, metric: str = "AE", output_path: str | None = None) -> dict[str, Any]:
    """
    Compare two images and return a distortion metric plus a visual diff image.

    Args:
        path_a: First image.
        path_b: Second image (ideally the same dimensions as path_a).
        metric: ImageMagick compare metric, e.g. "AE" (absolute error count,
            default), "RMSE", "PSNR", "SSIM", "MAE".
        output_path: Where to write the diff image. Defaults to a generated
            path under temp/.
    """
    img_a = validate_image_path(path_a)
    img_b = validate_image_path(path_b)
    out = make_output_path(img_a, output_path, label="diff", ext=".png")

    proc = run_magick(["compare", "-metric", metric, str(img_a), str(img_b), str(out)])

    # compare's exit code: 0 = images are similar, 1 = dissimilar (both are
    # a successful comparison), 2 = an actual error occurred.
    stderr = (proc.stderr or "").strip()
    match = re.match(r"^[\d.]+", stderr)

    return {
        "ok": proc.returncode in (0, 1),
        "path_a": str(img_a),
        "path_b": str(img_b),
        "metric": metric,
        "metric_value": float(match.group(0)) if match else None,
        "identical": proc.returncode == 0,
        "diff_path": str(out) if out.is_file() else None,
        "raw": stderr,
        "return_code": proc.returncode,
    }


# Formats with no alpha-channel support: writing transparency into them
# without an explicit flatten leaves the raw (usually black) RGB data
# behind transparent pixels instead of compositing it onto anything.
NON_ALPHA_FORMATS = {"jpg", "jpeg", "bmp"}


# --- Transform ----------------------------------------------------------

@mcp.tool(structured_output=False)
def image_convert(
    path: str,
    format: str,
    output_path: str | None = None,
    quality: int | None = None,
    background_color: str | None = None,
) -> Any:
    """
    Convert an image to a different format.

    Args:
        path: Source image.
        format: Target format/extension, e.g. "png", "jpg", "webp".
        output_path: Explicit output path. Defaults to a generated path
            under temp/ with the target extension. Can be the same path as
            `path` (e.g. to write a background-removed PNG back over the
            original .jpg) — the source is read fully into memory by
            ImageMagick before writing, so this is safe.
        quality: Optional save quality (format-dependent, roughly 1-100).
        background_color: Color to flatten any transparency onto (e.g.
            "white", "#ff0000"). When converting to a format that can't
            hold transparency at all (JPEG, BMP), this defaults to "white"
            if not given — pass a different color to override, or "none" is
            not a valid override, there is no way to skip flattening for
            these formats since they're incapable of storing alpha. Ignored
            (no flattening) for target formats that do support alpha, unless
            you explicitly pass a color.
    """
    img = validate_image_path(path)
    target_format = format.lstrip(".").lower()
    ext = "." + target_format
    out = make_output_path(img, output_path, label="convert", ext=ext)

    bg = background_color or ("white" if target_format in NON_ALPHA_FORMATS else None)

    args = [str(img)]
    if bg:
        args += ["-background", bg, "-alpha", "remove", "-alpha", "off"]
    if quality is not None:
        args += ["-quality", str(quality)]
    args.append(str(out))

    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "format": format,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_resize(
    path: str,
    width: int | None = None,
    height: int | None = None,
    percent: float | None = None,
    output_path: str | None = None,
) -> Any:
    """
    Resize an image, preserving aspect ratio unless both width and height are given.

    Args:
        path: Source image.
        width: Target width in pixels.
        height: Target height in pixels.
        percent: Resize to this percentage of the original size (overrides width/height).
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)

    if percent is not None:
        geometry = f"{percent}%"
    elif width is not None and height is not None:
        geometry = f"{width}x{height}"
    elif width is not None:
        geometry = f"{width}x"
    elif height is not None:
        geometry = f"x{height}"
    else:
        raise ValueError("Provide at least one of width, height or percent")

    out = make_output_path(img, output_path, label="resize")
    proc = run_magick([str(img), "-resize", geometry, str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "geometry": geometry,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_thumbnail(path: str, size: str, output_path: str | None = None) -> Any:
    """
    Generate a thumbnail (fast resize, strips metadata).

    Args:
        path: Source image.
        size: ImageMagick geometry, e.g. "200x200" (fit within box) or "200x200>" (never enlarge).
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="thumb")

    proc = run_magick([str(img), "-thumbnail", size, str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "size": size,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_crop(path: str, width: int, height: int, x: int = 0, y: int = 0, output_path: str | None = None) -> Any:
    """Crop a width x height region starting at (x, y) from the top-left."""
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="crop")

    geometry = f"{width}x{height}+{x}+{y}"
    proc = run_magick([str(img), "-crop", geometry, "+repage", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "geometry": geometry,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_trim(path: str, fuzz: float | None = None, output_path: str | None = None) -> Any:
    """
    Auto-crop uniform borders/whitespace around an image.

    Args:
        path: Source image.
        fuzz: Optional color-match tolerance percentage (0-100) for what counts as "border".
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="trim")

    args = [str(img)]
    if fuzz is not None:
        args += ["-fuzz", f"{fuzz}%"]
    args += ["-trim", "+repage", str(out)]

    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_rotate(path: str, angle: float, direction: str = "cw", output_path: str | None = None) -> Any:
    """
    Rotate an image — think of it as physically turning a printed photo,
    not as picking a sign for a math angle.

    Args:
        path: Source image.
        angle: How far to turn, in degrees, as a plain positive number
            (e.g. 90, 180, or 2.5 for a small deskew correction). A negative
            value is also accepted and just flips `direction` — but prefer
            giving a positive angle and picking direction explicitly.
        direction: "cw" (default) turns the photo clockwise — its top edge
            swings toward the right, like turning a clock hand from 12
            toward 3. "ccw" turns it counter-clockwise — top edge swings
            toward the left, 12 toward 9.
        output_path: Explicit output path. Defaults to a generated path under temp/.

    If you're correcting a sideways/upside-down image and aren't fully sure
    which way it's turned: rotate, then look at the result (or call
    show_image on the output). If it went the wrong way, call this again
    with the other direction — don't try to "undo" it by guessing a
    different angle or flipping the sign.
    """
    img = validate_image_path(path)
    direction = direction.lower()

    if direction not in ("cw", "ccw"):
        raise ValueError('direction must be "cw" or "ccw"')

    if angle < 0:
        direction = "ccw" if direction == "cw" else "cw"
        angle = -angle

    signed_degrees = angle if direction == "cw" else -angle
    out = make_output_path(img, output_path, label="rotate")

    proc = run_magick([str(img), "-rotate", str(signed_degrees), str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "angle": angle,
        "direction": direction,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_flip(path: str, direction: str, output_path: str | None = None) -> Any:
    """Mirror an image. direction: "horizontal" or "vertical"."""
    img = validate_image_path(path)
    direction = direction.lower()

    if direction not in ("horizontal", "vertical"):
        raise ValueError('direction must be "horizontal" or "vertical"')

    out = make_output_path(img, output_path, label="flip")
    op = "-flop" if direction == "horizontal" else "-flip"

    proc = run_magick([str(img), op, str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "direction": direction,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_auto_orient(path: str, output_path: str | None = None) -> Any:
    """
    Apply the image's EXIF orientation tag (rotate/flip pixels to match how
    it should actually be viewed) and clear the tag. Run this before other
    geometry operations on camera photos.
    """
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="oriented")

    proc = run_magick([str(img), "-auto-orient", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_compress(path: str, quality: int | None = None, output_path: str | None = None) -> Any:
    """
    Re-save an image at a lower quality/size in its current format, stripping metadata.

    Args:
        path: Source image.
        quality: Save quality, roughly 1-100. Defaults to config's default_quality.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="compressed")
    q = quality if quality is not None else int(CONFIG.get("default_quality", 85))

    proc = run_magick([str(img), "-strip", "-quality", str(q), str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "quality": q,
        "original_size_bytes": img.stat().st_size,
        "output_size_bytes": out.stat().st_size if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


# --- Color & filters ------------------------------------------------------

@mcp.tool(structured_output=False)
def image_grayscale(path: str, output_path: str | None = None) -> Any:
    """Convert an image to grayscale."""
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="grayscale")

    proc = run_magick([str(img), "-colorspace", "Gray", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_adjust(
    path: str,
    brightness: float | None = None,
    contrast: float | None = None,
    saturation: float | None = None,
    gamma: float | None = None,
    output_path: str | None = None,
) -> Any:
    """
    Adjust brightness, contrast, saturation and/or gamma in one pass.

    Args:
        path: Source image.
        brightness: Delta, -100 (darker) to 100 (brighter). 0/unset = unchanged.
        contrast: Delta, -100 (flatter) to 100 (punchier). 0/unset = unchanged.
        saturation: Delta, -100 (grayscale) to 100 (double saturation). 0/unset = unchanged.
        gamma: Multiplier, e.g. 1.0 = unchanged, >1 brighter midtones, <1 darker.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)

    if brightness is None and contrast is None and saturation is None and gamma is None:
        raise ValueError("Provide at least one of brightness, contrast, saturation or gamma")

    out = make_output_path(img, output_path, label="adjust")
    args = [str(img)]

    if brightness is not None or contrast is not None:
        args += ["-brightness-contrast", f"{brightness or 0}x{contrast or 0}"]
    if saturation is not None:
        args += ["-modulate", f"100,{100 + saturation},100"]
    if gamma is not None:
        args += ["-gamma", str(gamma)]

    args.append(str(out))
    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "brightness": brightness,
        "contrast": contrast,
        "saturation": saturation,
        "gamma": gamma,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_sharpen(path: str, amount: float | None = None, output_path: str | None = None) -> Any:
    """Sharpen an image. amount is the sigma of the sharpen kernel (default 1.0; higher = stronger)."""
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="sharpen")
    sigma = amount if amount is not None else 1.0

    proc = run_magick([str(img), "-sharpen", f"0x{sigma}", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "sigma": sigma,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_blur(path: str, radius: float | None = None, sigma: float | None = None, output_path: str | None = None) -> Any:
    """Apply a Gaussian blur. radius defaults to 0 (auto), sigma defaults to 2.0."""
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="blur")
    r = radius if radius is not None else 0
    s = sigma if sigma is not None else 2.0

    proc = run_magick([str(img), "-blur", f"{r}x{s}", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "radius": r,
        "sigma": s,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_strip_metadata(path: str, output_path: str | None = None) -> Any:
    """Remove EXIF/IPTC/XMP metadata (e.g. GPS location) from an image, keeping pixel data unchanged."""
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="stripped")

    proc = run_magick([str(img), "-strip", str(out)])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


# --- Compose --------------------------------------------------------------

@mcp.tool(structured_output=False)
def image_add_text(
    path: str,
    text: str,
    position: str = "south",
    font_size: int = 24,
    color: str = "white",
    output_path: str | None = None,
) -> Any:
    """
    Draw text onto an image.

    Args:
        path: Source image.
        text: Text to draw.
        position: ImageMagick gravity, e.g. "south", "north", "center", "southeast".
        font_size: Point size.
        color: Fill color, e.g. "white", "#ff0000".
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    out = make_output_path(img, output_path, label="text")

    proc = run_magick([
        str(img), "-gravity", position, "-pointsize", str(font_size),
        "-fill", color, "-annotate", "+0+10", text, str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "text": text,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_watermark(
    path: str,
    watermark_path: str,
    position: str = "southeast",
    opacity: int = 50,
    output_path: str | None = None,
) -> Any:
    """
    Overlay a watermark image.

    Args:
        path: Base image.
        watermark_path: Watermark image (e.g. a logo, ideally with transparency).
        position: ImageMagick gravity, e.g. "southeast", "center".
        opacity: 1-100, how visible the watermark is.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    wm = validate_image_path(watermark_path)
    out = make_output_path(img, output_path, label="watermarked")

    proc = run_magick([
        "composite", "-dissolve", str(opacity), "-gravity", position,
        str(wm), str(img), str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "watermark_path": str(wm),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_composite(
    base_path: str,
    overlay_path: str,
    gravity: str | None = None,
    x: int = 0,
    y: int = 0,
    output_path: str | None = None,
) -> Any:
    """
    Composite one image on top of another at an offset (or anchored by gravity).

    Args:
        base_path: Bottom image.
        overlay_path: Image to place on top.
        gravity: Optional ImageMagick gravity anchor, e.g. "center", "northwest". If omitted, x/y are relative to the top-left.
        x: Horizontal offset from the anchor.
        y: Vertical offset from the anchor.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    base = validate_image_path(base_path)
    overlay = validate_image_path(overlay_path)
    out = make_output_path(base, output_path, label="composite")

    args = ["composite", "-geometry", f"+{x}+{y}"]
    if gravity:
        args += ["-gravity", gravity]
    args += [str(overlay), str(base), str(out)]

    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "base_path": str(base),
        "overlay_path": str(overlay),
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_montage(
    paths: list[str],
    output_path: str | None = None,
    tile: str | None = None,
    geometry: str | None = None,
    label: bool = False,
) -> Any:
    """
    Build a contact sheet from multiple images.

    Args:
        paths: Image paths to include, in order.
        output_path: Explicit output path. Defaults to a generated path under temp/.
        tile: Grid layout, e.g. "4x3" (columns x rows). Auto if omitted.
        geometry: Per-tile size/spacing, e.g. "200x200+5+5". Defaults to "+5+5" (original size, 5px spacing).
        label: If true, print each image's filename under its tile.
    """
    if not paths:
        raise ValueError("paths must not be empty")

    imgs = [validate_image_path(p) for p in paths]
    out = make_output_path(imgs[0], output_path, label="montage")

    args = ["montage"]
    if label:
        args += ["-label", "%f"]
    args += [str(p) for p in imgs]
    if tile:
        args += ["-tile", tile]
    args += ["-geometry", geometry or "+5+5"]
    args.append(str(out))

    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "paths": [str(p) for p in imgs],
        "output_path": str(out) if ok else None,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


# --- Draw -------------------------------------------------------------
#
# All coordinates below accept either a literal pixel value or a relative
# fraction of the image's width/height: any coordinate whose absolute value
# is <= 1 is treated as relative (e.g. 0.4 -> 40% across/down), anything
# larger is a literal pixel. Mix and match freely on the same call.

@mcp.tool(structured_output=False)
def image_draw_line(
    path: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color: str = "black",
    thickness: int = 1,
    output_path: str | None = None,
) -> Any:
    """
    Draw a straight line from (x1, y1) to (x2, y2).

    Args:
        path: Source image.
        x1, y1: Start point.
        x2, y2: End point.
        color: Line color, e.g. "red", "#ff0000".
        thickness: Stroke width in pixels.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    w, h = get_dimensions(img)
    ax1, ay1 = resolve_coord(x1, w), resolve_coord(y1, h)
    ax2, ay2 = resolve_coord(x2, w), resolve_coord(y2, h)
    out = make_output_path(img, output_path, label="line")

    proc = run_magick([
        str(img), "-strokewidth", str(thickness), "-stroke", color,
        "-draw", f"line {ax1},{ay1} {ax2},{ay2}", str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "start": [ax1, ay1],
        "end": [ax2, ay2],
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_draw_rectangle(
    path: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color: str = "black",
    thickness: int = 1,
    fill_color: str | None = None,
    output_path: str | None = None,
) -> Any:
    """
    Draw a rectangle (a square is just a rectangle where width == height).

    Args:
        path: Source image.
        x1, y1: One corner.
        x2, y2: Opposite corner.
        color: Outline color.
        thickness: Outline width in pixels.
        fill_color: Optional fill color. Omit for a transparent/unfilled shape.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    w, h = get_dimensions(img)
    ax1, ay1 = resolve_coord(x1, w), resolve_coord(y1, h)
    ax2, ay2 = resolve_coord(x2, w), resolve_coord(y2, h)
    out = make_output_path(img, output_path, label="rectangle")

    proc = run_magick([
        str(img), *build_draw_args(color, thickness, fill_color),
        "-draw", f"rectangle {ax1},{ay1} {ax2},{ay2}", str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "corner1": [ax1, ay1],
        "corner2": [ax2, ay2],
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_draw_circle(
    path: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    color: str = "black",
    thickness: int = 1,
    fill_color: str | None = None,
    output_path: str | None = None,
) -> Any:
    """
    Draw a circle.

    Args:
        path: Source image.
        x1, y1: Center point.
        x2, y2: Any point on the circle's edge — together with the center this defines the radius.
        color: Outline color.
        thickness: Outline width in pixels.
        fill_color: Optional fill color. Omit for a transparent/unfilled shape.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    img = validate_image_path(path)
    w, h = get_dimensions(img)
    cx, cy = resolve_coord(x1, w), resolve_coord(y1, h)
    ex, ey = resolve_coord(x2, w), resolve_coord(y2, h)
    out = make_output_path(img, output_path, label="circle")

    proc = run_magick([
        str(img), *build_draw_args(color, thickness, fill_color),
        "-draw", f"circle {cx},{cy} {ex},{ey}", str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "center": [cx, cy],
        "edge_point": [ex, ey],
        "radius": ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_draw_polygon(
    path: str,
    points: list[list[float]],
    color: str = "black",
    thickness: int = 1,
    fill_color: str | None = None,
    output_path: str | None = None,
) -> Any:
    """
    Draw a closed polygon — pass exactly 3 points for a triangle, more for any other shape.

    Args:
        path: Source image.
        points: [x, y] pairs, in order, e.g. [[0.5, 0.1], [0.9, 0.9], [0.1, 0.9]] for a triangle.
        color: Outline color.
        thickness: Outline width in pixels.
        fill_color: Optional fill color. Omit for a transparent/unfilled shape.
        output_path: Explicit output path. Defaults to a generated path under temp/.
    """
    if len(points) < 3:
        raise ValueError("points needs at least 3 [x, y] pairs")

    img = validate_image_path(path)
    w, h = get_dimensions(img)
    resolved = [[resolve_coord(x, w), resolve_coord(y, h)] for x, y in points]
    out = make_output_path(img, output_path, label="polygon")

    point_str = " ".join(f"{x},{y}" for x, y in resolved)
    proc = run_magick([
        str(img), *build_draw_args(color, thickness, fill_color),
        "-draw", f"polygon {point_str}", str(out),
    ])
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "points": resolved,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


# --- Background removal -------------------------------------------------

@mcp.tool(structured_output=False)
def image_remove_background_chroma(
    path: str,
    color: str | None = None,
    fuzz: float = 10,
    output_path: str | None = None,
) -> Any:
    """
    Remove a fairly uniform background without any AI model — fast, zero
    extra dependencies. Works well for product shots, logos, and
    solid-color studio backdrops; not suited for busy/photographic
    backgrounds (hair, clutter, gradients, etc.) — that needs an AI-based
    segmentation tool instead.

    Args:
        path: Source image.
        color: If given, every pixel matching this color anywhere in the
            image becomes transparent (e.g. "white", "#00ff00") — simple and
            predictable, but can also erase matching-color regions inside
            the subject. If omitted, floods outward from the image's four
            corners instead, using each corner's own pixel color as the
            target — safer (only removes background actually touching an
            edge) but needs the background to reach the edges.
        fuzz: Color-match tolerance percentage (0-100). Higher tolerates
            more variation/noise in the background color, at the risk of
            eating into similarly-colored parts of the subject.
        output_path: Explicit output path. Defaults to a generated .png path
            under temp/ — needs an alpha-capable format (PNG/WebP/GIF/TIFF).
    """
    img = validate_image_path(path)
    ext = Path(output_path).suffix if output_path else ".png"
    out = make_output_path(img, output_path, label="nobg", ext=ext or ".png")

    args = [str(img), "-alpha", "set", "-fuzz", f"{fuzz}%"]

    if color:
        args += ["-transparent", color]
    else:
        w, h = get_dimensions(img)
        args += ["-fill", "none"]
        for cx, cy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
            args += ["-draw", f"color {cx},{cy} floodfill"]

    args.append(str(out))
    proc = run_magick(args)
    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "method": "global_transparent" if color else "flood_fill_corners",
        "color": color,
        "fuzz": fuzz,
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


@mcp.tool(structured_output=False)
def image_remove_background_ai(
    path: str,
    model: str | None = None,
    output_path: str | None = None,
    preview: bool | None = None,
    auto_confirm: bool | None = None,
) -> Any:
    """
    Remove the background with real AI segmentation — unlike
    image_remove_background_chroma, this works on busy/photographic
    backgrounds (hair, clutter, gradients, etc.). Powered by gowall
    (https://github.com/Achno/gowall), CPU-only.

    Args:
        path: Source image.
        model: "u2net" (default — Apache-licensed, balanced speed/quality),
            "bria-rmbg" (best quality but slow and resource-heavy — BRIA's
            own model license is restrictive for commercial use, so opt into
            this deliberately rather than making it the default), or
            "kmeans" (color clustering, not real AI segmentation, but needs
            no model download at all — fastest fallback). Defaults to
            config's gowall_bg_method.
        output_path: Explicit output path — always passed to gowall's own
            --output flag, so the exact requested filename is preserved and
            gowall never falls back to writing into its own default
            ~/Pictures/gowall folder. Defaults to a generated .png path
            under temp/ when omitted.
        preview: Whether to let gowall show its own terminal image preview
            (--preview true/false). Defaults to config's gowall_bg_preview
            (false) — there's no terminal attached to this MCP server, so
            leave this off unless you have a specific reason to enable it.
        auto_confirm: Whether to auto-accept gowall's y/n confirmation
            prompts (--yes). Defaults to config's gowall_bg_auto_confirm
            (true). Disabling this is risky: this server closes the
            subprocess's stdin like every other backend here, so an
            unanswered prompt (e.g. the first-run model download
            confirmation) hangs until gowall_timeout_seconds expires instead
            of failing fast.

    The first call for a given model triggers a one-time download (a few
    hundred MB for u2net/bria-rmbg) to gowall's own cache directory — this
    needs internet access and can take a while; later calls are offline.
    """
    img = validate_image_path(path)
    m = model or CONFIG.get("gowall_bg_method", "u2net")

    if m not in ("u2net", "bria-rmbg", "kmeans"):
        raise ValueError('model must be "u2net", "bria-rmbg" or "kmeans"')

    show_preview = CONFIG.get("gowall_bg_preview", False) if preview is None else preview
    confirm = CONFIG.get("gowall_bg_auto_confirm", True) if auto_confirm is None else auto_confirm

    out = make_output_path(img, output_path, label="nobg_ai", ext=".png")

    args = [
        "bg", str(img),
        "--method", m,
        "--output", str(out),
        "--preview", "true" if show_preview else "false",
    ]
    if confirm:
        args.append("--yes")

    try:
        proc = run_gowall(args)
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "path": str(img),
            "output_path": None,
            "model": m,
            "stdout": _decode_subprocess_output(exc.stdout),
            "stderr": _decode_subprocess_output(exc.stderr),
            "return_code": None,
            "message": f"gowall timed out after {exc.timeout}s",
        }

    ok = proc.returncode == 0 and out.is_file()

    return with_preview({
        "ok": ok,
        "path": str(img),
        "output_path": str(out) if ok else None,
        "model": m,
        "stdout": (proc.stdout or "").strip() if not ok else "",
        "stderr": (proc.stderr or "").strip() if not ok else "",
        "return_code": proc.returncode,
    }, out if ok else None)


# --- Display & utility ------------------------------------------------

@mcp.tool(structured_output=False)
def show_image(path: str, max_dimension: int | None = None) -> Any:
    """
    Return an image as inline content so it renders in the calling GUI.

    Always creates a downscaled preview (never the full-resolution file) to
    keep the response small; call image_info() for exact original dimensions.
    """
    img = validate_image_path(path)
    preview = build_preview(img, max_dimension=max_dimension)

    if preview is None:
        return {"ok": False, "path": str(img), "message": "Failed to build a preview for this image."}

    return [{"ok": True, "path": str(img), "preview_path": str(preview)}, Image(path=str(preview))]


@mcp.tool()
def list_supported_formats() -> dict[str, Any]:
    """List image formats this ImageMagick build supports (raw `magick -list format` output)."""
    proc = run_magick(["-list", "format"])

    return {
        "ok": proc.returncode == 0,
        "raw": proc.stdout,
        "stderr": (proc.stderr or "").strip() if proc.returncode != 0 else "",
    }


@mcp.tool()
def backend_status() -> dict[str, Any]:
    """Check whether magick.exe and gowall.exe are present and report their versions."""
    if MAGICK.is_file():
        proc = run_magick(["-version"])
        magick_status = {
            "found": True,
            "ok": proc.returncode == 0,
            "path": str(MAGICK),
            "version": (proc.stdout or "").strip().splitlines()[0] if proc.stdout else "",
        }
    else:
        magick_status = {"found": False, "ok": False, "path": str(MAGICK), "message": "magick.exe not found."}

    if GOWALL.is_file():
        proc = run_gowall(["-v"])
        gowall_status = {
            "found": True,
            "ok": proc.returncode == 0,
            "path": str(GOWALL),
            "version": (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else "",
        }
    else:
        gowall_status = {
            "found": False,
            "ok": False,
            "path": str(GOWALL),
            "message": "gowall.exe not found (only needed for image_remove_background_ai).",
        }

    return {"ok": magick_status["ok"], "magick": magick_status, "gowall": gowall_status}


@mcp.tool()
def cleanup_temp() -> dict[str, Any]:
    """Remove all files under temp/ (generated outputs and previews)."""
    root = Path(CONFIG["output_dir"]).expanduser()
    removed: list[str] = []

    if root.exists():
        for child in root.iterdir():
            if child.is_file() and child.name != "README.md":
                child.unlink(missing_ok=True)
                removed.append(str(child))

    return {"ok": True, "removed": removed, "output_dir": str(root)}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="mcp-image-tools MCP server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help='Transport to serve over. "stdio" (default) is what an MCP '
             'client (Goose, Claude Desktop, ...) uses when it launches this '
             'script itself. "streamable-http" runs a standalone HTTP server '
             'instead, for clients that connect over the network.',
    )
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind for --transport streamable-http (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind for --transport streamable-http (default: 8000)")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    # Remove leftovers from old sessions before starting.
    cleanup_stale_outputs()

    if args.transport == "stdio":
        mcp.run()
    else:
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
