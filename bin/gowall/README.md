# bin/gowall/

This directory holds [gowall](https://github.com/Achno/gowall)'s `gowall.exe`, used by [`mcp-image-tools.py`](../../mcp-image-tools.py)'s `image_remove_background_ai` for real AI background segmentation (`gowall bg`). It is not committed to git (see [.gitignore](../../.gitignore)) — download it yourself:

1. Go to the [gowall releases page](https://github.com/Achno/gowall/releases).
2. Download the latest Windows build for your architecture, e.g. `gowall-amd64-windows.tar.gz` (64-bit Intel/AMD) or `gowall-arm64-windows.tar.gz` (ARM64).
3. Extract the archive (Windows 10+ ships `tar` built in: `tar -xzf gowall-amd64-windows.tar.gz`, or use 7-Zip) and copy the extracted binary into this folder as:

   ```
   bin/gowall/
       gowall.exe
   ```

## Verify

```bash
bin\gowall\gowall.exe -v
```

If [`config.json`](../../config.json) points somewhere else, update `gowall_path` to match this file's actual location.

## Models

`image_remove_background_ai` supports three `-m`/`--method` models:

- `u2net` (default here — [Apache-2.0 licensed](https://github.com/xuebinqin/U-2-Net), balanced speed/quality)
- `bria-rmbg` (noticeably better quality, slower/heavier — **BRIA's own model
  license is restrictive for commercial use**, so this project does not
  default to it; only pass `model="bria-rmbg"` deliberately)
- `kmeans` (color clustering, not real AI segmentation — no model download
  needed at all, fastest fallback)

The first call for a given model triggers a one-time download (a few
hundred MB for `u2net`/`bria-rmbg`) into gowall's own cache directory
(`~/.u2net` by default) — this needs internet access and can take a while;
later calls with the same model are fully offline. This server always
passes `--yes` so that first-run confirmation prompt doesn't hang waiting
on input.

If you want the downloaded models stored under this project instead of the
default user-home cache, point gowall's own `config.yml`
(`OnnxRuntimeFolderPath` / `OnnxModelFolderPath` — see the
[gowall config docs](https://achno.github.io/gowall-docs/configYML)) at a
folder under `bin/gowall/`. This is optional; the default cache location
works fine as-is.
