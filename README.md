# mcp-image-tools

An MCP (Model Context Protocol) server for inspecting and manipulating images
— resize, crop, convert, filter, annotate, compose and compare — powered by
[ImageMagick](https://imagemagick.org/)'s `magick.exe`.

## Why ImageMagick

ImageMagick is a scriptable, cross-platform image-processing engine that
covers 200+ formats and essentially everything this server needs — resize,
crop, rotate, flip, blur/sharpen, color adjustment, text/watermarks,
compositing, format conversion, thumbnails, contact sheets, metadata and
image comparison — all from one CLI (`magick.exe`) with no GUI/viewer
dependency. That's a better fit for a programmatic MCP toolbox than a
viewer-oriented tool (e.g. IrfanView), which is Windows-only, primarily an
interactive viewer rather than a processing engine, and freeware-only for
non-commercial use. IrfanView is intentionally **not** a dependency here.

## Directory layout

```
mcp-image-tools/
├── mcp-image-tools.py     # server entry point
├── config.json             # runtime configuration
├── bin/
│   └── imagemagick/
│       ├── magick.exe       # not committed, see bin/imagemagick/README.md
│       └── ...               # companion exes + delegate/config files
└── temp/                     # generated/output images (created at runtime)
```

## Requirements

- Python 3.10+
- The [`mcp`](https://modelcontextprotocol.io) Python SDK (`pip install mcp`)
- `bin/imagemagick/magick.exe` — see
  [bin/imagemagick/README.md](bin/imagemagick/README.md) for the download
  link and portable build to use.

## Configuration

Settings are read from [config.json](config.json) at startup, falling back to built-in defaults for any key that's missing:

| Key | Default | Description |
| --- | --- | --- |
| `magick_path` | `bin/imagemagick/magick.exe` | Path to the ImageMagick CLI binary |
| `output_dir` | `temp/` | Where generated images and previews are written by default |
| `command_timeout_seconds` | `120` | Timeout for each `magick` invocation |
| `default_quality` | `85` | Fallback save quality for `image_compress` when `quality` isn't given |
| `auto_show_after_edit` | `false` | If `true`, transform/compose tools also embed a downscaled inline preview in their own response (see "Design note" below) |
| `inline_preview_max_dimension` | `1024` | Max width/height (px) of any inline preview |
| `inline_preview_max_bytes` | `2097152` (2MB) | Max size of any inline preview; a second, more aggressive downscale pass is tried if exceeded |
| `cleanup_stale_after_seconds` | `3600` | Age after which leftover files in `temp/` are removed on startup |

**Note:** `magick_path` and `output_dir` in `config.json` must point at paths that actually exist on your machine — update them if you move or rename this project folder.

## MCP tools

### Analysis

| Tool | Description |
| --- | --- |
| `image_info(path)` | Format, dimensions, colorspace, bit depth, file size; flags corrupt/unreadable files (`magick identify`) |
| `image_metadata(path)` | EXIF / IPTC / XMP metadata |
| `image_compare(path_a, path_b, metric="AE")` | Similarity score between two images, optional diff image (`magick compare`) |

### Transform

| Tool | Description |
| --- | --- |
| `image_convert(path, format, output_path=None, quality=None)` | Convert between formats |
| `image_resize(path, width=None, height=None, percent=None, output_path=None)` | Resize (aspect ratio kept unless both dimensions given) |
| `image_thumbnail(path, size, output_path=None)` | Fast thumbnail generation (`-thumbnail`, strips metadata — distinct from `image_resize`) |
| `image_crop(path, width, height, x=0, y=0, output_path=None)` | Crop to a region |
| `image_trim(path, fuzz=None, output_path=None)` | Auto-crop uniform borders/whitespace |
| `image_rotate(path, degrees, output_path=None)` | Rotate by degrees |
| `image_flip(path, direction, output_path=None)` | Mirror `horizontal` or `vertical` |
| `image_auto_orient(path, output_path=None)` | Apply EXIF orientation, then strip the tag — run before other geometry ops on camera photos |
| `image_compress(path, quality, output_path=None)` | Re-save at lower quality/size |

### Color & filters

| Tool | Description |
| --- | --- |
| `image_grayscale(path, output_path=None)` | Convert to grayscale |
| `image_adjust(path, brightness=None, contrast=None, saturation=None, gamma=None, output_path=None)` | Combined brightness/contrast/saturation/gamma adjustment |
| `image_sharpen(path, amount=None, output_path=None)` | Sharpen |
| `image_blur(path, radius=None, sigma=None, output_path=None)` | Gaussian blur |
| `image_strip_metadata(path, output_path=None)` | Remove EXIF/IPTC/XMP (e.g. GPS) before sharing an image |

### Compose

| Tool | Description |
| --- | --- |
| `image_add_text(path, text, position="south", font_size=None, color=None, output_path=None)` | Draw text onto an image |
| `image_watermark(path, watermark_path, position="southeast", opacity=None, output_path=None)` | Overlay a watermark image |
| `image_composite(base_path, overlay_path, gravity=None, x=0, y=0, output_path=None)` | General layer compositing |
| `image_montage(paths, output_path, tile=None, geometry=None, label=False)` | Contact sheet from multiple images |

### Draw

Basic vector shapes drawn onto an existing image. Every coordinate accepts
either a literal pixel value or a **relative fraction**: any value whose
absolute value is `<= 1` is treated as a fraction of the image's
width/height (e.g. `0.4` → 40% across), anything larger is a literal pixel —
so `x1=0.40, y1=0.35, x2=0.80, y2=0.85` and `x1=160, y1=105, x2=320, y2=255`
can both describe the same rectangle on a 400×300 image. Mix relative and
absolute freely on the same call.

| Tool | Description |
| --- | --- |
| `image_draw_line(path, x1, y1, x2, y2, color="black", thickness=1, output_path=None)` | Straight line |
| `image_draw_rectangle(path, x1, y1, x2, y2, color="black", thickness=1, fill_color=None, output_path=None)` | Rectangle/square (opposite corners); unfilled unless `fill_color` is given |
| `image_draw_circle(path, x1, y1, x2, y2, color="black", thickness=1, fill_color=None, output_path=None)` | Circle — `(x1,y1)` is the center, `(x2,y2)` any point on the edge (defines the radius) |
| `image_draw_polygon(path, points, color="black", thickness=1, fill_color=None, output_path=None)` | Closed polygon from `[[x,y], ...]`; pass exactly 3 points for a triangle |

There's no separate triangle tool — `image_draw_polygon` covers it with 3
points, and scales to any other shape without adding near-duplicate tools.

### Display & utility

| Tool | Description |
| --- | --- |
| `show_image(path, max_dimension=None)` | Return the image as inline MCP image content, for on-demand GUI display |
| `list_supported_formats()` | Formats ImageMagick was built with (`magick -list format`) |
| `backend_status()` | Whether `magick.exe` is present and its reported version |
| `cleanup_temp()` | Remove generated files under `temp/` |

Every transform/compose/draw tool returns a plain JSON result (`ok`, output
`path`, dimensions, ...) — same as this project's other MCP servers — so it
works regardless of whether the calling client can render images at all.

## Design note: returning images to the GUI

Not every MCP client can render an `ImageContent` block inline (some show
raw base64, some ignore it, some display it fine — e.g. Claude Desktop and
Goose generally do). Rather than a single global "does this client support
images" flag we can't reliably detect, the design uses two layers:

1. **Always available on demand:** `show_image()` explicitly returns inline
   image content. The calling model decides when to call it — no
   configuration needed, works the same everywhere, and never surprises a
   client that can't render images.
2. **Optional automatic preview:** the `auto_show_after_edit` config toggle
   (default `false`). When enabled, transform/compose tools additionally
   embed a downscaled inline preview in their own response (a mixed
   `[result_dict, Image(...)]` return), so an edit shows up in the GUI
   without a second tool call. Default-off keeps behavior safe on clients
   that render image content poorly or not at all; users on a client that
   handles it well can flip it on.

Either way, inline previews are always capped (`inline_preview_max_dimension`
/ `inline_preview_max_bytes`, default 1024px / 2MB, with an automatic second
downscale pass if the first is still too big) — the full-resolution working
file is never embedded as base64, only a downscaled JPEG copy, to avoid
bloating context/token usage on large images.

## Running

The server communicates over stdio, the standard transport when started as
an MCP extension (e.g. by Goose or Claude Desktop):

```bash
python K:\mcp-tools\mcp-image-tools\mcp-image-tools.py
```

**Claude Desktop** — add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "image-tools": {
      "command": "python",
      "args": ["K:\\mcp-tools\\mcp-image-tools\\mcp-image-tools.py"]
    }
  }
}
```

**Goose** — add to `~/.config/goose/config.yaml`:

```yaml
extensions:
  image-tools:
    type: stdio
    cmd: python
    args: ["K:\\mcp-tools\\mcp-image-tools\\mcp-image-tools.py"]
    enabled: true
```
