from __future__ import annotations

import argparse
import base64
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from PIL import Image
from PIL.PngImagePlugin import PngInfo


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def iter_png_chunks(file_path: Path) -> Iterator[Tuple[str, int]]:
    """Yield (chunk_type, data_length) for each chunk in a PNG.

    This reads the PNG container directly, so it can reveal metadata chunks that
    Pillow may not expose via Image.info / Image.text.
    """
    with file_path.open("rb") as f:
        sig = f.read(8)
        if sig != PNG_SIGNATURE:
            raise ValueError("Not a PNG file (bad signature)")

        while True:
            length_bytes = f.read(4)
            if not length_bytes:
                break
            if len(length_bytes) != 4:
                raise ValueError("Truncated PNG chunk length")

            (length,) = struct.unpack(">I", length_bytes)
            chunk_type_bytes = f.read(4)
            if len(chunk_type_bytes) != 4:
                raise ValueError("Truncated PNG chunk type")
            chunk_type = chunk_type_bytes.decode("ascii", errors="replace")

            # Skip data + CRC
            f.seek(length + 4, os.SEEK_CUR)
            yield (chunk_type, length)

            if chunk_type == "IEND":
                break


def _read_png_chunk_data(file_path: Path, wanted_types: set[str]) -> Dict[str, List[bytes]]:
    """Read raw data bytes for the specified chunk types."""
    found: Dict[str, List[bytes]] = {}
    with file_path.open("rb") as f:
        sig = f.read(8)
        if sig != PNG_SIGNATURE:
            raise ValueError("Not a PNG file (bad signature)")

        while True:
            length_bytes = f.read(4)
            if not length_bytes:
                break
            (length,) = struct.unpack(">I", length_bytes)
            ctype = f.read(4)
            if len(ctype) != 4:
                raise ValueError("Truncated PNG chunk type")
            ctype_str = ctype.decode("ascii", errors="replace")
            data = f.read(length)
            if len(data) != length:
                raise ValueError(f"Truncated PNG chunk data for {ctype_str}")
            f.read(4)  # CRC

            if ctype_str in wanted_types:
                found.setdefault(ctype_str, []).append(data)

            if ctype_str == "IEND":
                break
    return found


def _decode_text_chunks(raw_chunks: Dict[str, List[bytes]]) -> Dict[str, Any]:
    """Decode tEXt/zTXt/iTXt into a friendly structure (best-effort)."""

    def decode_text_like(value: bytes) -> str:
        # PNG text chunks are typically Latin-1 for tEXt/zTXt, UTF-8 for iTXt.
        # Use forgiving decode; callers can still inspect raw via base64.
        return value.decode("utf-8", errors="replace")

    result: Dict[str, Any] = {}

    # tEXt: keyword\0text (Latin-1)
    if "tEXt" in raw_chunks:
        entries = []
        for data in raw_chunks["tEXt"]:
            try:
                keyword, text = data.split(b"\x00", 1)
            except ValueError:
                keyword, text = b"", data
            entries.append({"keyword": keyword.decode("latin-1", "replace"), "text": text.decode("latin-1", "replace")})
        result["tEXt"] = entries

    # zTXt: keyword\0compression_method(1 byte)compressed_text
    if "zTXt" in raw_chunks:
        entries = []
        for data in raw_chunks["zTXt"]:
            try:
                keyword, rest = data.split(b"\x00", 1)
                compression_method = rest[0]
                compressed = rest[1:]
                if compression_method == 0:
                    uncompressed = zlib.decompress(compressed)
                    text = uncompressed.decode("latin-1", "replace")
                else:
                    text = "<unsupported compression method>"
            except Exception:
                keyword = b""
                compression_method = None
                text = "<decode failed>"
            entries.append(
                {
                    "keyword": keyword.decode("latin-1", "replace"),
                    "compression_method": compression_method,
                    "text": text,
                }
            )
        result["zTXt"] = entries

    # iTXt:
    # keyword\0 compression_flag(1) compression_method(1) language_tag\0 translated_keyword\0 text
    if "iTXt" in raw_chunks:
        entries = []
        for data in raw_chunks["iTXt"]:
            try:
                keyword, rest = data.split(b"\x00", 1)
                compression_flag = rest[0]
                compression_method = rest[1]
                rest = rest[2:]
                language_tag, rest = rest.split(b"\x00", 1)
                translated_keyword, rest = rest.split(b"\x00", 1)

                text_bytes = rest
                if compression_flag == 1 and compression_method == 0:
                    text_bytes = zlib.decompress(text_bytes)
                text = decode_text_like(text_bytes)
            except Exception:
                keyword = b""
                compression_flag = None
                compression_method = None
                language_tag = b""
                translated_keyword = b""
                text = "<decode failed>"

            entries.append(
                {
                    "keyword": keyword.decode("utf-8", "replace"),
                    "compression_flag": compression_flag,
                    "compression_method": compression_method,
                    "language_tag": language_tag.decode("utf-8", "replace"),
                    "translated_keyword": translated_keyword.decode("utf-8", "replace"),
                    "text": text,
                }
            )
        result["iTXt"] = entries

    # eXIf: EXIF payload (often TIFF header). We store base64 for portability.
    if "eXIf" in raw_chunks:
        result["eXIf_base64"] = [base64.b64encode(b).decode("ascii") for b in raw_chunks["eXIf"]]

    return result


def extract_pillow_metadata(file_path: Path) -> Dict[str, Any]:
    """Extract metadata via Pillow's PNG support (best-effort)."""
    with Image.open(file_path) as im:
        info = dict(getattr(im, "info", {}) or {})
        text = dict(getattr(im, "text", {}) or {})

        # Pillow sometimes stores bytes in info; make JSON-safe.
        def normalize(value: Any) -> Any:
            if isinstance(value, bytes):
                return {"base64": base64.b64encode(value).decode("ascii")}
            if isinstance(value, (str, int, float, bool)) or value is None:
                return value
            if isinstance(value, (list, tuple)):
                return [normalize(v) for v in value]
            if isinstance(value, dict):
                return {str(k): normalize(v) for k, v in value.items()}
            return str(value)

        # Optional: try EXIF extraction if present
        exif: Optional[Dict[str, Any]] = None
        try:
            exif_obj = im.getexif()
            if exif_obj:
                exif = {str(k): str(v) for k, v in dict(exif_obj).items()}
        except Exception:
            exif = None

        return {
            "format": im.format,
            "mode": im.mode,
            "size": list(im.size),
            "info": normalize(info),
            "text": normalize(text),
            "exif": exif,
        }


def find_pngs(paths: List[Path]) -> List[Path]:
    found: List[Path] = []
    for p in paths:
        if p.is_dir():
            found.extend(sorted(p.rglob("*.png")))
        elif p.is_file() and p.suffix.lower() == ".png":
            found.append(p)
    # Deduplicate
    unique = list(dict.fromkeys(found))
    return unique


def _safe_relpath(file_path: Path, root: Path) -> Optional[Path]:
    try:
        return file_path.relative_to(root)
    except ValueError:
        return None


def strip_and_save_image(
    src_path: Path,
    dst_path: Path,
    out_format: str,
    quality: int,
    webp_lossless: bool,
) -> None:
    """Re-encode an image while intentionally dropping metadata.

    - Drops PNG text chunks (tEXt/zTXt/iTXt), EXIF, XMP, and ICC profiles.
    - Keeps only pixels.
    """
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    out_format_norm = out_format.lower()
    if out_format_norm in {"jpeg", "jpg"}:
        out_format_norm = "jpeg"
    elif out_format_norm == "png":
        out_format_norm = "png"
    elif out_format_norm == "webp":
        out_format_norm = "webp"
    else:
        raise ValueError(f"Unsupported output format: {out_format}")

    with Image.open(src_path) as im:
        # Force pixel load, then work with a clean copy.
        im.load()
        clean = im.copy()

        save_kwargs: Dict[str, Any] = {}

        if out_format_norm == "png":
            # Use an empty PngInfo to ensure we don't write text chunks.
            save_kwargs["pnginfo"] = PngInfo()
            # Don't pass exif/icc_profile.
            clean.save(dst_path, format="PNG", **save_kwargs)
            return

        if out_format_norm == "jpeg":
            # JPEG doesn't support alpha. If present, flatten to white.
            if clean.mode in {"RGBA", "LA"} or (clean.mode == "P" and "transparency" in getattr(im, "info", {})):
                background = Image.new("RGB", clean.size, (255, 255, 255))
                background.paste(clean.convert("RGBA"), mask=clean.convert("RGBA").split()[-1])
                clean = background
            else:
                clean = clean.convert("RGB")

            save_kwargs.update(
                {
                    "quality": int(quality),
                    "optimize": True,
                    "progressive": True,
                    # Explicitly clear EXIF if Pillow would otherwise carry it.
                    "exif": b"",
                }
            )
            clean.save(dst_path, format="JPEG", **save_kwargs)
            return

        if out_format_norm == "webp":
            # WebP supports alpha; keep mode as-is.
            save_kwargs.update(
                {
                    "quality": int(quality),
                    "lossless": bool(webp_lossless),
                    "method": 6,
                }
            )
            # Do NOT pass exif/xmp/icc_profile.
            clean.save(dst_path, format="WEBP", **save_kwargs)
            return


_TRAILING_NUMBER_RE = re.compile(r"^(.*?)(?:[ _-]+)?(\d+)$")


def infer_group_and_set(src_path: Path, root_dir: Optional[Path]) -> Tuple[str, str]:
    """Infer (group, set_number) from path.

    Supports:
    - Images/color 1/file.png -> ("color", "1")
    - Images/color/1/file.png -> ("color", "1")
    """
    parts: List[str]
    if root_dir is not None:
        rel = _safe_relpath(src_path, root_dir)
        if rel is not None:
            parts = list(rel.parts)
        else:
            parts = list(src_path.parts)
    else:
        parts = list(src_path.parts)

    parent = src_path.parent

    # Pattern: .../<group>/<set>/file.png (set is digits)
    if parent.name.isdigit():
        return (parent.parent.name, parent.name)

    # Pattern: .../<group set>/file.png (like 'color 1', 'dark_2')
    m = _TRAILING_NUMBER_RE.match(parent.name)
    if m:
        group = (m.group(1) or parent.name).strip()
        set_number = m.group(2)
        group = group.replace("_", " ").strip()
        # Use hyphen-friendly group in filenames; directory uses original group token.
        return (group, set_number)

    # Fallback: single bucket
    return (parent.name, "0")


def process_rename_by_order(
    src_paths: List[Path],
    out_dir: Path,
    out_format: str,
    quality: int,
    webp_lossless: bool,
    keep_structure_root: Optional[Path],
    sort_mode: str,
    overwrite: bool,
) -> int:
    """Strip metadata + write files into Images_processed/<group>/<group>-<set>-NNNN.ext."""

    def sort_key(p: Path):
        if sort_mode == "mtime":
            try:
                return (p.stat().st_mtime, p.name.lower())
            except OSError:
                return (0, p.name.lower())
        # default: name
        return p.name.lower()

    buckets: Dict[Tuple[str, str], List[Path]] = {}
    for p in src_paths:
        group, set_number = infer_group_and_set(p, keep_structure_root)
        # Make group safe for filenames/dirs
        group_clean = re.sub(r"\s+", "-", group.strip().lower())
        set_clean = str(int(set_number)) if str(set_number).isdigit() else set_number
        buckets.setdefault((group_clean, set_clean), []).append(p)

    written = 0
    for (group, set_number), files in sorted(buckets.items()):
        files_sorted = sorted(files, key=sort_key)
        for idx, src in enumerate(files_sorted, start=1):
            ext = out_format.lower().replace("jpeg", "jpg")
            dst_name = f"{group}-{set_number}-{idx:04d}.{ext}"
            dst_path = out_dir / group / dst_name
            if dst_path.exists() and not overwrite:
                continue
            try:
                strip_and_save_image(
                    src_path=src,
                    dst_path=dst_path,
                    out_format=out_format,
                    quality=quality,
                    webp_lossless=webp_lossless,
                )
                written += 1
            except Exception as e:
                print(f"ERROR: {src}: {e}", file=sys.stderr)
    return written


def inspect_png(file_path: Path) -> Dict[str, Any]:
    chunks = list(iter_png_chunks(file_path))
    chunk_types = [t for (t, _n) in chunks]
    chunk_counts: Dict[str, int] = {}
    for t in chunk_types:
        chunk_counts[t] = chunk_counts.get(t, 0) + 1

    raw = _read_png_chunk_data(file_path, {"tEXt", "zTXt", "iTXt", "eXIf"})
    decoded = _decode_text_chunks(raw)
    pillow = extract_pillow_metadata(file_path)

    return {
        "path": str(file_path),
        "chunks": [{"type": t, "length": n} for (t, n) in chunks],
        "chunk_counts": chunk_counts,
        "decoded_text_chunks": decoded,
        "pillow": pillow,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect PNG metadata: list raw chunks + decode text chunks (tEXt/zTXt/iTXt/eXIf) and include Pillow info/text.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=["Images"],
        help="Files/folders to scan (default: Images)",
    )
    parser.add_argument(
        "--json",
        dest="json_path",
        default=None,
        help="Write full results to a JSON file",
    )
    parser.add_argument(
        "--show-values",
        action="store_true",
        help="Print decoded text chunk values (may be long)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Limit number of PNGs processed (0 = no limit)",
    )
    parser.add_argument(
        "--strip",
        action="store_true",
        help="Re-encode images while dropping metadata (writes to --out-dir)",
    )
    parser.add_argument(
        "--out-dir",
        default="Images_stripped",
        help="Output directory for --strip (default: Images_stripped)",
    )
    parser.add_argument(
        "--out-format",
        default="png",
        choices=["png", "jpg", "jpeg", "webp"],
        help="Output format for --strip (default: png)",
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=92,
        help="Quality for jpg/webp (default: 92)",
    )
    parser.add_argument(
        "--webp-lossless",
        action="store_true",
        help="Use lossless WebP when --out-format=webp",
    )
    parser.add_argument(
        "--keep-structure",
        action="store_true",
        help="Preserve folder structure under the first directory path provided",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing outputs in --out-dir",
    )

    parser.add_argument(
        "--rename-by-order",
        action="store_true",
        help="Write Images_processed/<group>/<group>-<set>-NNNN.ext (strips metadata)",
    )
    parser.add_argument(
        "--processed-dir",
        default="Images_processed",
        help="Output directory for --rename-by-order (default: Images_processed)",
    )
    parser.add_argument(
        "--sort",
        default="name",
        choices=["name", "mtime"],
        help="Ordering within each folder bucket (default: name)",
    )
    args = parser.parse_args(argv)

    input_paths = [Path(p) for p in args.paths]
    pngs = find_pngs(input_paths)
    if args.limit and args.limit > 0:
        pngs = pngs[: args.limit]

    if not pngs:
        print("No PNGs found.", file=sys.stderr)
        return 2

    # Ordered rename + strip mode
    if args.rename_by_order:
        processed_dir = Path(args.processed_dir)
        root_dir: Optional[Path] = None
        # For grouping inference, default root is first directory path if provided
        first = Path(args.paths[0]) if args.paths else Path("Images")
        if first.is_dir():
            root_dir = first
        else:
            # If a file path is provided, use its parent as root for inference.
            root_dir = first.parent

        written = process_rename_by_order(
            src_paths=pngs,
            out_dir=processed_dir,
            out_format=args.out_format,
            quality=args.quality,
            webp_lossless=args.webp_lossless,
            keep_structure_root=root_dir,
            sort_mode=args.sort,
            overwrite=args.overwrite,
        )
        print(f"Wrote {written} file(s) to: {processed_dir}")
        return 0

    # Strip/re-encode mode
    if args.strip:
        out_dir = Path(args.out_dir)
        root_dir: Optional[Path] = None
        if args.keep_structure:
            first = Path(args.paths[0]) if args.paths else Path("Images")
            if first.is_dir():
                root_dir = first

        written = 0
        for src in pngs:
            rel = _safe_relpath(src, root_dir) if root_dir else None
            if rel is None:
                rel = Path(src.name)

            dst_rel = rel.with_suffix("." + args.out_format.lower().replace("jpeg", "jpg"))
            dst = out_dir / dst_rel

            if dst.exists() and not args.overwrite:
                continue

            try:
                strip_and_save_image(
                    src_path=src,
                    dst_path=dst,
                    out_format=args.out_format,
                    quality=args.quality,
                    webp_lossless=args.webp_lossless,
                )
                written += 1
            except Exception as e:
                print(f"ERROR: {src}: {e}", file=sys.stderr)

        print(f"Wrote {written} file(s) to: {out_dir}")
        return 0

    results: List[Dict[str, Any]] = []
    for p in pngs:
        try:
            results.append(inspect_png(p))
        except Exception as e:
            results.append({"path": str(p), "error": str(e)})

    # Console summary
    for r in results:
        print(r["path"])
        if "error" in r:
            print(f"  ERROR: {r['error']}")
            continue
        counts = r.get("chunk_counts", {})
        print("  chunks:", ", ".join([f"{k}x{v}" for k, v in sorted(counts.items())]))

        if args.show_values:
            decoded = r.get("decoded_text_chunks", {})
            for chunk_kind in ("tEXt", "zTXt", "iTXt"):
                entries = decoded.get(chunk_kind) or []
                if not entries:
                    continue
                print(f"  {chunk_kind}:")
                for entry in entries:
                    keyword = entry.get("keyword", "")
                    text = entry.get("text", "")
                    preview = text if len(text) <= 500 else text[:500] + "…"
                    print(f"    - {keyword}: {preview}")

    if args.json_path:
        out_path = Path(args.json_path)
        out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nWrote JSON: {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
from glob import glob
from PIL import Image
import os

if __name__ == "__main__":
    image_paths = glob("images/**/*.png")
    os.makedirs("resaved_images", exist_ok=True)

    for img_path in image_paths:
        with Image.open(img_path) as img:
            # Get metadata
            

            # Resave
            base_name = os.path.basename(img_path)
            new_path = os.path.join("resaved_images", base_name)
            img.save(new_path)
            print(f"Resaved {img_path} to {new_path}")
