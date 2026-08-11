# bin/imagemagick/

This directory holds the [ImageMagick](https://imagemagick.org/) CLI tools used by [`mcp-image-tools.py`](../../mcp-image-tools.py), primarily `magick.exe`. The binaries are not committed to git (see [.gitignore](../../.gitignore)) — download them yourself:

1. Go to the [ImageMagick downloads page](https://imagemagick.org/download/#gsc.tab=0).
2. Pick the **portable** Windows build matching your architecture (no installer, no admin rights, no registry/PATH changes) — e.g.:

   ```
   ImageMagick-7.1.2-29-portable-Q16-x86.7z
   ```

   `Q16` (16-bit quantum depth) is the standard build and what this project assumes. Use `x64` instead of `x86` if you prefer/need the 64-bit build.
3. Extract the archive and copy its contents directly into this folder, so you end up with:

   ```
   bin/imagemagick/
       magick.exe
       identify.exe
       compare.exe
       composite.exe
       conjure.exe
       mogrify.exe
       montage.exe
       stream.exe
       *.xml / *.icc / ...   (delegate & config files, keep alongside the exe)
   ```

`magick.exe` is a multi-call binary — it can act as `identify`, `compare`, `composite`, `mogrify`, `montage`, etc. via `magick <command> ...`, so the separate `*.exe` files above are optional companions, not hard requirements. The config/delegate files (`*.xml`, `sRGB.icc`, ...) should stay next to `magick.exe` — ImageMagick reads them relative to the executable.

## Verify

```bash
bin\imagemagick\magick.exe -version
```

If [`config.json`](../../config.json) points somewhere else, update `imagemagick_path` (or equivalent key) to match this file's actual location.
