# imgpack

`imgpack` is an offline CLI for local static raster images. The executable uses the active `python3` and requires Pillow with the relevant codecs already available. All processing happens locally.

```sh
./imgpack capabilities
./imgpack compress photo.jpg scan.png --out-dir packed
./imgpack convert scan.tiff photo.png --to webp --quality 90 --out-dir webp
./imgpack convert logo.png --to jpeg --matte '#ffffff' --out-dir jpeg
./imgpack convert photo.png --to avif --out-dir avif --dry-run
./imgpack --help
```

## Formats and output

- Input formats are PNG, JPEG, WebP, AVIF, BMP, TIFF, and GIF. Pillow detects the format from the file contents.
- Output formats are PNG, JPEG, WebP, AVIF, and TIFF. `capabilities` lists the available formats for the running Pillow build. BMP and GIF are conversion inputs only.
- `compress` uses the input basename and format. It writes the encoded candidate only when it is strictly smaller. Otherwise it writes a byte-for-byte copy of the source. JPEG, WebP, and AVIF compression use quality 85 and may be lossy.
- `convert` writes the input stem with the target extension (`.png`, `.jpg`, `.webp`, `.avif`, or `.tiff`). Quality accepts integers from 0 to 100 and defaults to 90. It applies to JPEG, WebP, and AVIF. WebP uses method 6. PNG uses Pillow's optimizer, and TIFF uses Deflate if libtiff is available.
- Real runs create the output directory as needed and publish each complete file using an atomic hard link. The output filesystem must support hard links. Existing files, directories, and symlinks are protected. Inputs are opened read-only. If destinations collide, the first successful publish wins.
- `--dry-run` validates and encodes each input, reports the selected output and the byte count, and creates nothing. Collision checks use the filesystem at the time of the run. A dry run does not reserve paths or verify future write permissions.

## Image handling and limits

- Animated and multipage images are refused. Pillow's decompression-bomb threshold applies. Processing is serial and holds one decoded image and its encoded candidate in memory at a time, plus temporary pixel buffers during transformation.
- Unsigned 16-bit grayscale is preserved in PNG or TIFF where supported, except when a transparency key would be lost. Other detected high-depth inputs are refused when preserving the source samples is unsupported. Pillow's AVIF decoder exposes 8-bit pixels, so imgpack requires verifiable 8-bit AV1 configuration in the AVIF container. Inputs the codec cannot parse may report `invalid_image` before their depth can be inspected.
- JPEG output from an image with any nonopaque pixel requires an explicit `--matte` in six-digit hex RGB, with an optional `#`. Other output formats retain alpha where supported. For JPEG, the matte is applied before encoding.
- Re-encoded files apply EXIF orientation to the pixels and discard source metadata, including EXIF, ICC color profiles, XMP, comments, and DPI. Color can shift when dropping a source profile or converting color modes. The byte-for-byte compression fallback preserves all original bytes, including metadata and orientation tags.

## JSON and exit codes

Standard output is one JSON object per invocation. Help is plain text. Pillow may emit diagnostics on standard error.

- `schema_version` is `1`. `command` is included after argument parsing succeeds. `results` is an array in input order, including for mixed batches.
- A successful per-file result contains `input`, `output`, `input_format`, `output_format`, `input_bytes`, `output_bytes`, `dry_run`, and `status`. The status is `converted`, `compressed`, or `copied_original`. A dry run reports the same statuses for planned outcomes.
- A failed per-file result has `status: "error"` and `error` with `code` and `message`. Fields established before the failure may also be present. Use `code` for programmatic handling.
- `capabilities` adds `formats.input` and `formats.output`, both arrays of lowercase format names. Its `results` is empty.
- Exit `0` means all requested work succeeded. Exit `1` means at least one file failed. Exit `2` means a command-level error such as invalid arguments or missing Pillow. A command-level failure puts `error` on the top-level object.

| Error code | Meaning |
| --- | --- |
| `usage_error`, `pillow_unavailable` | Invalid invocation or Pillow import failure |
| `input_not_found`, `input_io_error` | Missing input or an input access error |
| `invalid_image`, `image_too_large` | Pillow could not read the image or refused it based on dimensions |
| `unsupported_input`, `unsupported_output`, `codec_unavailable` | Format outside the contract or unavailable codec |
| `multiframe_input`, `unsupported_bit_depth`, `matte_required` | Input requires handling the requested operation cannot provide |
| `encode_error`, `output_exists`, `output_io_error` | Encoding or publication failed |

Run the stdlib test suite with the AVIF-enabled interpreter.

```sh
python3 -B -m unittest -v
```
