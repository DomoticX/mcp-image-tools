# mcp-image-tools

An MCP (Model Context Protocol) server for inspecting and manipulating images
— resize, crop, convert, filter, annotate, compose, compare and remove
backgrounds — powered by [ImageMagick](https://imagemagick.org/)'s
`magick.exe` for classic processing and [gowall](https://github.com/Achno/gowall)'s
`gowall.exe` for AI background segmentation.

## Why ImageMagick + gowall

ImageMagick is a scriptable, cross-platform image-processing engine that
covers 200+ formats and essentially everything classic image editing needs
— resize, crop, rotate, flip, blur/sharpen, color adjustment, text/
watermarks, compositing, format conversion, thumbnails, contact sheets,
metadata and image comparison — all from one CLI (`magick.exe`) with no GUI/
viewer dependency. That's a better fit for a programmatic MCP toolbox than a
viewer-oriented tool (e.g. IrfanView), which is Windows-only, primarily an
interactive viewer rather than a processing engine, and freeware-only for
non-commercial use. IrfanView is intentionally **not** a dependency here.

ImageMagick can't do real background *segmentation* though — only
color-based keying. For that, gowall was picked over the better-known
[rembg](https://github.com/danielgatis/rembg): both wrap the same AI models
(u2net, BRIA's RMBG), but rembg is a Python package with a heavy dependency
chain (`onnxruntime`, `opencv-python-headless`, `scikit-image`, `pymatting`,
...), while gowall is a single MIT-licensed compiled Go binary — the same
shape of dependency as `magick.exe`, and every other backend in this
project's sibling MCP servers.

## Directory layout

```
mcp-image-tools/
├── mcp-image-tools.py     # server entry point
├── config.json             # runtime configuration
├── bin/
│   ├── imagemagick/
│   │   ├── magick.exe       # not committed, see bin/imagemagick/README.md
│   │   └── ...               # companion exes + delegate/config files
│   └── gowall/
│       └── gowall.exe       # not committed, see bin/gowall/README.md
└── temp/                     # generated/output images (created at runtime)
```

## Requirements

- Python 3.10+
- The [`mcp`](https://modelcontextprotocol.io) Python SDK (`pip install mcp`)
- `bin/imagemagick/magick.exe` — see
  [bin/imagemagick/README.md](bin/imagemagick/README.md) for the download
  link and portable build to use.
- `bin/gowall/gowall.exe` — only needed for `image_remove_background_ai`;
  see [bin/gowall/README.md](bin/gowall/README.md) for the download link and
  model notes.

## Configuration

Settings are read from [config.json](config.json) at startup, falling back to built-in defaults for any key that's missing, then overridden by matching environment variables if set:

| Key | Env var | Default | Description |
| --- | --- | --- | --- |
| `magick_path` | `MAGICK_PATH` | `bin/imagemagick/magick.exe` | Path to the ImageMagick CLI binary |
| `gowall_path` | `GOWALL_PATH` | `bin/gowall/gowall.exe` | Path to the gowall CLI binary |
| `gowall_bg_method` | `GOWALL_BG_METHOD` | `u2net` | Default model for `image_remove_background_ai` when `model` isn't given |
| `gowall_bg_preview` | `GOWALL_BG_PREVIEW` | `false` | Default for `image_remove_background_ai`'s `preview` (gowall's own terminal preview — no terminal is attached to this server, leave off unless you have a reason) |
| `gowall_bg_auto_confirm` | `GOWALL_BG_AUTO_CONFIRM` | `true` | Default for `image_remove_background_ai`'s `auto_confirm` (`--yes`, auto-accepts gowall's y/n prompts). Disabling risks a hang on the first-run model download prompt, since this server's subprocess calls close stdin |
| `gowall_timeout_seconds` | `GOWALL_TIMEOUT_SECONDS` | `600` | Timeout for each `gowall` invocation (higher than ImageMagick's — a first-run model download can take a while) |
| `output_dir` | `OUTPUT_DIR` | `temp/` | Where generated images and previews are written by default |
| `command_timeout_seconds` | `COMMAND_TIMEOUT_SECONDS` | `120` | Timeout for each `magick` invocation |
| `default_quality` | `DEFAULT_QUALITY` | `85` | Fallback save quality for `image_compress` when `quality` isn't given |
| `auto_show_after_edit` | `AUTO_SHOW_AFTER_EDIT` | `false` | If `true`, transform/compose tools also embed a downscaled inline preview in their own response (see "Design note" below) |
| `inline_preview_max_dimension` | `INLINE_PREVIEW_MAX_DIMENSION` | `1024` | Max width/height (px) of any inline preview |
| `inline_preview_max_bytes` | `INLINE_PREVIEW_MAX_BYTES` | `2097152` (2MB) | Max size of any inline preview; a second, more aggressive downscale pass is tried if exceeded |
| `cleanup_stale_after_seconds` | `CLEANUP_STALE_AFTER_SECONDS` | `3600` | Age after which leftover files in `temp/` are removed on startup |

**Precedence:** built-in default → `config.json` → environment variable (highest). This is what makes the project deployable without editing the checked-in `config.json`: e.g. a Docker/Portainer stack sets

```
MAGICK_PATH=/usr/bin/magick
OUTPUT_DIR=/workspace
```

as container environment variables, and those win regardless of whatever
Windows paths `config.json` happens to have committed. Every config.json key
has a matching env var — its name upper-cased, no other renaming. Booleans
accept `true`/`false`/`1`/`0`/`yes`/`no`; numeric keys are parsed as int/float
to match their default's type.

**Note:** `magick_path`, `gowall_path` and `output_dir` — wherever they end up
coming from — must point at paths that actually exist in that environment.

**Linux/Docker note — verify before relying on `magick_path` there:** the
code always invokes ImageMagick as a single multi-call binary (`magick
identify ...`, `magick compare ...`, or bare `magick <ops> output` for
convert-style operations) — the IM7 interface. Debian/Ubuntu's stock
`imagemagick` apt package is still commonly IM6, which ships `convert`,
`identify`, `compare`, `composite`, `montage` as **separate** binaries with
no unified `magick` command at all. `MAGICK_PATH=/usr/bin/magick` only works
if the container actually has IM7 installed; check `magick -version` in the
target image before deploying. Making this codebase work against a
separate-binaries IM6 install would need every `run_magick()` call site
changed to dispatch to the right binary — not done here, since it's only
worth it if the deployment target truly can't get IM7.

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
| `image_convert(path, format, output_path=None, quality=None, background_color=None)` | Convert between formats. `output_path` may equal `path` (safe overwrite-in-place). Converting to a non-alpha format (JPEG/BMP) auto-flattens transparency onto white unless `background_color` overrides it — see "Round-tripping a background removal" below. |
| `image_resize(path, width=None, height=None, percent=None, output_path=None)` | Resize (aspect ratio kept unless both dimensions given) |
| `image_thumbnail(path, size, output_path=None)` | Fast thumbnail generation (`-thumbnail`, strips metadata — distinct from `image_resize`) |
| `image_crop(path, width, height, x=0, y=0, output_path=None)` | Crop to a region |
| `image_trim(path, fuzz=None, output_path=None)` | Auto-crop uniform borders/whitespace |
| `image_rotate(path, angle, direction="cw", output_path=None)` | Rotate `angle` degrees (a plain positive number) in `"cw"` or `"ccw"` — see "Design note: rotation direction" below for why it's not a signed `degrees` value |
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

### Background removal

| Tool | Description |
| --- | --- |
| `image_remove_background_chroma(path, color=None, fuzz=10, output_path=None)` | Color-based background removal (no AI model, ImageMagick only). With `color`, keys that color out everywhere in the image; without it, floods transparent outward from the four corners using each corner's own pixel color. Fast, zero extra dependencies — good for product/logo shots on a uniform backdrop, not for busy/photographic backgrounds. |
| `image_remove_background_ai(path, model=None, output_path=None, preview=None, auto_confirm=None)` | AI segmentation via gowall — works on any background. `model`: `"u2net"` (default), `"bria-rmbg"` (best quality, opt-in due to its license), or `"kmeans"` (no model download). `preview`/`auto_confirm` default to `gowall_bg_preview`/`gowall_bg_auto_confirm` and override them per call when given. First use per model downloads it (see [bin/gowall/README.md](bin/gowall/README.md)). On failure (including a timeout), returns `stdout`/`stderr` from gowall instead of raising, so the actual error reaches the caller. |

Both tools always produce an alpha PNG, regardless of the source format —
that's the only way to represent "no background" at all. **Round-tripping
back to the source format** (e.g. writing the result back over the original
`.jpg`) is a separate, explicit step with `image_convert`, not something
either removal tool does automatically:

```
image_remove_background_ai("photo.jpg")
  -> temp/photo_nobg_ai_....png   (transparent)

image_convert("temp/photo_nobg_ai_....png", format="jpg",
              output_path="photo.jpg")
  -> photo.jpg overwritten, transparency flattened onto white
```

`background_color` defaults to `"white"` automatically whenever the target
format can't hold transparency (JPEG/BMP) — pass a different color only if
white isn't what you want. For a source format that already supports alpha
(PNG/WebP/TIFF), no flattening happens by default; convert/overwrite
directly. This is deliberately two composable tool calls rather than an
"overwrite the source in its original format" flag on the removal tools
themselves — keeps each tool single-purpose, and leaves format-matching
policy (e.g. what background color to flatten onto) to the caller.

Earlier versions of `image_convert` and the inline-preview generator left
this flattening step out entirely when no `background_color` was given —
ImageMagick's actual default in that case isn't a clean white background,
it's whatever raw RGB happens to sit behind the transparent pixels (usually
black), so previews and un-flattened conversions could come out with a
black background instead of the removed one. Confirmed with a test image
and fixed by always flattening (verified against the real binary, not
assumed).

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

## Design note: AI background removal

`image_remove_background_chroma` handles uniform backgrounds well, but real
segmentation (busy backgrounds, hair, etc.) needs an AI model. Three options
were evaluated for a second `image_remove_background_ai` tool:

- **[rembg](https://github.com/danielgatis/rembg)** (Python package): the
  best-known open-source option (MIT), but pulls in a heavy dependency
  chain (`onnxruntime`, `opencv-python-headless`, `scikit-image`,
  `pymatting`, `numpy`, ...) — a different shape of dependency than every
  other backend here, which is always one portable compiled binary in
  `bin/`.
- **[gowall](https://github.com/Achno/gowall)** (Go CLI, `gowall bg`):
  verified against its actual docs and GitHub releases (not just taken on
  faith) — MIT-licensed, ships a prebuilt `gowall-amd64-windows.tar.gz`,
  and supports the `u2net`, `bria-rmbg` and `kmeans` methods. This is a
  single compiled binary like every other backend, so it fits the existing
  `bin/<tool>/` pattern far better than rembg. It still needs a one-time
  model download (to `~/.u2net` by default, redirectable into `bin/gowall/`
  via its own `config.yml`), and a `--yes` flag is required to skip its
  interactive download confirmation prompt (this server's subprocess calls
  close stdin, like every other backend here, so an unanswered prompt would
  otherwise hang).
- **Plain ImageMagick** (what `image_remove_background_chroma` already
  uses): instant, no model, only works on uniform backgrounds.

**Chosen: gowall**, defaulting to `u2net` (Apache-licensed, decent quality,
moderate resource use) — implemented as `image_remove_background_ai`.
`bria-rmbg` gives noticeably better results but BRIA's own model license is
restrictive for commercial use, so it's opt-in (`model="bria-rmbg"`) rather
than the default. `kmeans` needs no model download at all, closer in spirit
to the chroma tool than true segmentation.

## Design note: rotation direction

`image_rotate` originally took a single signed `degrees` value (ImageMagick's
own convention: positive = clockwise). That's unambiguous in the code, but
in practice a model correcting a sideways/upside-down image has to mentally
rotate the picture, decide "clockwise" or "counter-clockwise" fixes it, and
then translate that into the right *sign* — an extra translation step where
sign-flip mistakes happen even when the model's visual judgement about which
way to turn was already correct. This wasn't a bug in the tool (verified
`-rotate 90` really does rotate clockwise, by rendering a test image with an
asymmetric marker and checking where it ended up) — it was an interface that
made an easy mistake easy to make.

`image_rotate(path, angle, direction="cw"|"ccw")` replaces it: `angle` is
always a plain positive number (and still supports arbitrary values like
`2.5` for deskewing a scanned document — not just 90°/180° turns), and
`direction` is a named choice instead of a sign to compute. This removes the
sign-translation step, though it doesn't fully eliminate the underlying
issue — a model can still misjudge *which* named direction fixes the image.
That's a visual-reasoning limitation no parameter shape fully solves; the
docstring instead tells the model to look at the result (`auto_show_after_edit`
or `show_image`) and call it again with the other direction if it guessed
wrong, rather than trying to "undo" a bad guess by picking a different angle.

## Running

Two transports are supported, picked with `--transport`:

- **`stdio`** (default) — the client launches this script itself and talks
  to it over stdin/stdout. This is what Goose/Claude Desktop use below.
- **`streamable-http`** — runs a standalone HTTP server instead, for a
  client that connects over the network rather than spawning the process.

```bash
python K:\mcp-tools\mcp-image-tools\mcp-image-tools.py --transport stdio
```

```bash
python K:\mcp-tools\mcp-image-tools\mcp-image-tools.py --transport streamable-http --host 0.0.0.0 --port 8000
```

`--host`/`--port` are only used for `streamable-http` (defaults:
`127.0.0.1:8000`); the HTTP endpoint is `POST /mcp`. `uvicorn`, which serves
it, is already a hard dependency of the `mcp` package — nothing extra to
install.

**Claude Desktop** — add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "image-tools": {
      "command": "python",
      "args": ["K:\\mcp-tools\\mcp-image-tools\\mcp-image-tools.py", "--transport", "stdio"]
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
    args: ["K:\\mcp-tools\\mcp-image-tools\\mcp-image-tools.py", "--transport", "stdio"]
    enabled: true
```

**Goose (or any client) over HTTP** — start the server separately:

```bash
python K:\mcp-tools\mcp-image-tools\mcp-image-tools.py --transport streamable-http --host 0.0.0.0 --port 8000
```

then point the client at an HTTP-type extension/server pointing to
`http://<host>:8000/mcp` instead of a `command`/`cmd` entry.
