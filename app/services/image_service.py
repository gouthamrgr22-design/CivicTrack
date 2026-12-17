"""CivicTrack complaint evidence images.

Validates image bytes with Pillow, re-encodes them to strip metadata
(including EXIF/GPS), and stores them under random server-side names.
"""

import base64
import binascii
import os
import secrets
import warnings

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

import core.database as database


ALLOWED_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}


def _env_int(name, default):
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


MAX_IMAGES = _env_int("CIVICTRACK_MAX_COMPLAINT_IMAGES", 5)
MAX_IMAGE_BYTES = _env_int(
    "CIVICTRACK_MAX_IMAGE_BYTES", 5 * 1024 * 1024
)
MAX_IMAGE_PIXELS = _env_int(
    "CIVICTRACK_MAX_IMAGE_PIXELS", 40_000_000
)


def upload_directory():
    """Upload folder beside the active database (isolated in tests)."""
    return database.DATABASE_PATH.parent / "uploads" / "complaints"


def _clean_display_filename(value):
    name = str(value or "photo").replace("\\", "/").split("/")[-1]
    name = "".join(
        character for character in name
        if character.isprintable() and character not in "\r\n\t"
    ).strip()
    return name[:120] or "photo"


def _decode_photo_data(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid image data.")

    payload = value.strip()

    if payload.startswith("data:"):
        header, separator, payload = payload.partition(",")
        if not separator or ";base64" not in header.lower():
            raise ValueError("Invalid image data.")

    # FileReader output has no whitespace, but tolerate wrapped base64.
    payload = "".join(payload.split())

    if not payload:
        raise ValueError("Invalid image data.")

    # Reject obviously oversized payloads before allocating the bytes.
    if len(payload) > ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 4:
        raise ValueError(
            f"Each photo must be {MAX_IMAGE_BYTES // (1024 * 1024)} MB or smaller."
        )

    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("Invalid image data.") from error

    if not raw:
        raise ValueError("Invalid image data.")

    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(
            f"Each photo must be {MAX_IMAGE_BYTES // (1024 * 1024)} MB or smaller."
        )

    return raw


def _normalize_image(raw):
    """Validate real image content and return clean (bytes, mime, ext)."""

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as probe:
                image_format = (probe.format or "").upper()
                if image_format not in ALLOWED_FORMATS:
                    raise ValueError(
                        "Only JPEG, PNG and WebP images are allowed."
                    )
                probe.verify()

    except ValueError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise ValueError(
            "The uploaded file is not a valid image."
        ) from error

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as image:
                image_format = (image.format or "").upper()
                if image_format not in ALLOWED_FORMATS:
                    raise ValueError(
                        "Only JPEG, PNG and WebP images are allowed."
                    )

                width, height = image.size
                if (
                    width <= 0
                    or height <= 0
                    or width * height > MAX_IMAGE_PIXELS
                ):
                    raise ValueError("Image dimensions are too large.")

                image.load()
                image = ImageOps.exif_transpose(image)

                if image.mode == "P":
                    image = image.convert(
                        "RGBA" if "transparency" in image.info else "RGB"
                    )
                elif image.mode not in ("1", "L", "LA", "RGB", "RGBA"):
                    image = image.convert("RGB")

                # Rebuild from pixels so EXIF, GPS, text chunks and other
                # metadata are not carried into the saved file.
                clean = Image.frombytes(
                    image.mode,
                    image.size,
                    image.tobytes(),
                )

    except ValueError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise ValueError(
            "The uploaded file is not a valid image."
        ) from error

    mime_type, extension = ALLOWED_FORMATS[image_format]
    output = BytesIO()

    if image_format == "JPEG":
        if clean.mode not in ("RGB", "L"):
            clean = clean.convert("RGB")
        clean.save(output, "JPEG", quality=85, optimize=True)

    elif image_format == "PNG":
        if clean.mode not in ("1", "L", "LA", "RGB", "RGBA"):
            clean = clean.convert("RGBA")
        clean.save(output, "PNG", optimize=True)

    else:  # WEBP
        if clean.mode not in ("RGB", "RGBA"):
            clean = clean.convert("RGBA")
        clean.save(output, "WEBP", quality=85, method=4)

    data = output.getvalue()

    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(
            f"Each photo must be {MAX_IMAGE_BYTES // (1024 * 1024)} MB or smaller."
        )

    return data, mime_type, extension


def process_photos(photos):
    """Validate/normalize submitted photos.

    Returns metadata plus normalized bytes. Nothing is written to disk
    or the database here.
    """

    if photos is None:
        return []

    if not isinstance(photos, list):
        raise ValueError("Photos must be a list.")

    if len(photos) > MAX_IMAGES:
        raise ValueError(
            f"At most {MAX_IMAGES} photos can be attached to one complaint."
        )

    processed = []

    for photo in photos:
        if not isinstance(photo, dict):
            raise ValueError("Invalid photo entry.")

        raw = _decode_photo_data(photo.get("data"))
        data, mime_type, extension = _normalize_image(raw)

        processed.append({
            "data": data,
            "mime_type": mime_type,
            "file_size": len(data),
            "stored_filename": secrets.token_hex(16) + extension,
            "original_filename": _clean_display_filename(
                photo.get("filename")
            ),
        })

    return processed


def store_images(images, directory=None):
    """Write processed images with exclusive-create random names."""

    target_directory = Path(directory) if directory else upload_directory()
    target_directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    written = []

    try:
        for image in images:
            filename = image["stored_filename"]

            # Storage names are generated by us, but never allow one to
            # escape the upload directory even if that changes later.
            if Path(filename).name != filename:
                raise ValueError("Invalid storage filename.")

            target = target_directory / filename

            descriptor = os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )

            with os.fdopen(descriptor, "wb") as handle:
                handle.write(image["data"])

            written.append(target)

    except Exception:
        remove_images(written)
        raise

    return written


def remove_images(paths):
    for path in paths:
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass


def metadata_for_database(images):
    """Rows for complaint_images (never includes file bytes)."""
    return [
        {
            "stored_filename": image["stored_filename"],
            "original_filename": image["original_filename"],
            "mime_type": image["mime_type"],
            "file_size": image["file_size"],
        }
        for image in images
    ]
