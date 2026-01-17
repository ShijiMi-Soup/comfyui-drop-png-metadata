# PNG Metadata Inspector & Processor

A comprehensive tool for inspecting, analyzing, and processing PNG files with metadata management capabilities. Particularly useful for ComfyUI-generated images containing workflow/prompt metadata.

## Features

- **Metadata Inspection**: Examine all PNG chunks (tEXt, zTXt, iTXt, eXIf, etc.)
- **Metadata Stripping**: Remove ComfyUI workflow/prompt data and other embedded metadata
- **Format Conversion**: Convert to PNG, JPG, or WebP while stripping metadata
- **Batch Rename**: Organize and rename images by folder group with sequential numbering
- **JSON Export**: Save detailed metadata analysis to JSON files

## Installation

```bash
pip install pillow
```

## Quick Start

### Inspect PNG Metadata

View chunk types and metadata keys:

```bash
python resave_images.py Images --limit 1
```

View full decoded metadata (including ComfyUI prompt/workflow):

```bash
python resave_images.py Images --limit 1 --show-values
```

Export all metadata to JSON:

```bash
python resave_images.py Images --json metadata_export.json
```

### Strip Metadata

Remove all metadata and keep as PNG:

```bash
python resave_images.py Images --strip --out-dir Images_clean --out-format png --overwrite
```

Strip metadata and convert to JPG (recommended for distribution):

```bash
python resave_images.py Images --strip --out-dir Images_clean --out-format jpg --quality 92 --overwrite
```

Strip metadata and convert to WebP (smaller file size):

```bash
python resave_images.py Images --strip --out-dir Images_clean --out-format webp --quality 90 --overwrite
```

Preserve folder structure:

```bash
python resave_images.py Images --strip --out-dir Images_clean --keep-structure --overwrite
```

### Rename by Order (with Metadata Stripping)

Organize images from folders like `Images/color 1/` → `Images_processed/color/color-1-0001.png`:

```bash
python resave_images.py Images --rename-by-order --processed-dir Images_processed --out-format png --sort name --overwrite
```

Output to JPG with custom quality:

```bash
python resave_images.py Images --rename-by-order --processed-dir Images_processed --out-format jpg --quality 95 --sort name --overwrite
```

Sort by modification time instead of filename:

```bash
python resave_images.py Images --rename-by-order --processed-dir Images_processed --sort mtime --overwrite
```

## Usage

```
python resave_images.py [paths] [options]
```

### Positional Arguments

- `paths`: Files or folders to scan (default: `Images`)

### General Options

- `--limit N`: Process only N files (useful for testing)

### Inspection Mode

- `--show-values`: Print decoded text chunk values (prompt/workflow, etc.)
- `--json FILE`: Export full metadata to JSON file

### Strip Mode

- `--strip`: Enable metadata stripping and re-encoding
- `--out-dir DIR`: Output directory (default: `Images_stripped`)
- `--out-format {png,jpg,jpeg,webp}`: Output format (default: `png`)
- `--quality N`: JPEG/WebP quality 1-100 (default: 92)
- `--webp-lossless`: Use lossless WebP compression
- `--keep-structure`: Preserve folder structure
- `--overwrite`: Overwrite existing output files

### Rename-by-Order Mode

- `--rename-by-order`: Enable ordered renaming with metadata stripping
- `--processed-dir DIR`: Output directory (default: `Images_processed`)
- `--sort {name,mtime}`: Sort order within folders (default: `name`)
- Combined with: `--out-format`, `--quality`, `--webp-lossless`, `--overwrite`

## How It Works

### Metadata in PNGs

PNG files can contain various metadata types:

- **Text chunks** (`tEXt`, `zTXt`, `iTXt`): Key-value pairs (ComfyUI stores `prompt` and `workflow` here)
- **EXIF** (`eXIf`): Camera/image metadata
- **Color/display**: `gAMA`, `cHRM`, `sRGB`, `iCCP`
- **Other**: `pHYs` (physical dimensions), `tIME` (timestamp)

### ComfyUI Metadata

ComfyUI embeds two main keys in PNG text chunks:

- `prompt`: JSON containing the execution graph (nodes, inputs, settings)
- `workflow`: JSON containing the UI workflow (node positions, connections, IDs)

### What Gets Removed

When stripping metadata, this tool removes:

- All PNG text chunks (`tEXt`, `zTXt`, `iTXt`) including ComfyUI workflow/prompt
- EXIF data
- XMP metadata
- ICC color profiles
- All non-essential chunks

Only pixel data and basic image headers are preserved.

### Format Recommendations for Distribution

| Format   | Best For                       | Pros                                    | Cons                               |
| -------- | ------------------------------ | --------------------------------------- | ---------------------------------- |
| **JPG**  | General distribution, photos   | Maximum compatibility, small size       | No transparency, lossy compression |
| **WebP** | Modern web, maximum efficiency | Smaller than JPG, supports transparency | Some older viewers may not support |
| **PNG**  | Perfect quality needed         | Lossless, widely supported              | Larger file sizes                  |

## Folder Structure Support

The tool intelligently handles folder naming patterns:

- `Images/color 1/file.png` → `color-1-0001.png` (group: color, set: 1)
- `Images/color/1/file.png` → `color-1-0001.png` (group: color, set: 1)
- `Images/dark 2/file.png` → `dark-2-0001.png` (group: dark, set: 2)

## Examples

### Check if metadata exists

```bash
# Quick check on one file
python resave_images.py "Images/color 1/myimage.png" --show-values

# Look for ComfyUI workflow in output
# If you see 'tEXt: prompt' and 'workflow', metadata is present
```

### Verify metadata was removed

```bash
# Process a file
python resave_images.py Images/test.png --strip --out-dir cleaned --overwrite

# Inspect the output
python resave_images.py cleaned/test.png

# Should only show: IHDRx1, IDATx..., IENDx1 (no tEXt chunks)
```

### Full workflow: Inspect → Strip → Verify

```bash
# 1. Inspect originals
python resave_images.py Images --limit 3 --show-values

# 2. Strip to JPG for distribution
python resave_images.py Images --strip --out-dir Images_distribution --out-format jpg --quality 92 --overwrite

# 3. Verify stripped files
python resave_images.py Images_distribution --limit 1
```

### Organized output with renamed files

```bash
# Process all images: strip metadata, rename sequentially, output as WebP
python resave_images.py Images --rename-by-order --processed-dir Final_Images --out-format webp --quality 90 --overwrite

# Result structure:
# Final_Images/
#   color/
#     color-1-0001.webp
#     color-1-0002.webp
#   dark/
#     dark-1-0001.webp
#     dark-2-0001.webp
```

## Technical Details

### PNG Chunk Reading

The tool reads PNG files at the binary level to inspect all chunks, not just those exposed by Pillow's API. This ensures complete metadata visibility.

### Metadata Stripping Process

1. Load image pixels with Pillow
2. Create a clean copy (no metadata references)
3. For PNG: save with empty `PngInfo` (no text chunks)
4. For JPG: convert to RGB, explicitly set `exif=b""`
5. For WebP: save without passing any metadata parameters

### File Processing Safety

- Creates parent directories automatically
- Skips existing files unless `--overwrite` is specified
- Reports errors per-file without stopping batch processing
- Uses 4-digit zero-padded sequential numbering

## FAQ

**Q: Will this affect image quality?**  
A: For PNG→PNG with `--strip`: no quality loss (lossless re-encoding). For JPG/WebP: quality depends on `--quality` setting (92+ is high quality).

**Q: Can I get the metadata back after stripping?**  
A: No, metadata removal is permanent. Export to JSON first if you need to preserve it: `--json backup.json`

**Q: Does this work with files from other tools besides ComfyUI?**  
A: Yes, it works with any PNG file. It will remove all embedded metadata regardless of source.

**Q: What if I want to keep some metadata but remove only ComfyUI workflow?**  
A: This tool removes all metadata. For selective removal, you'd need to modify the code or use specialized tools like `exiftool`.

## License

Public domain / Use freely

## Contributing

This is a single-file utility script. Modify as needed for your use case.
