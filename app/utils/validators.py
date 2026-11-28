import io
import os
import re
import uuid
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG"}
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def normalize_email(email: str | None) -> str:
    return (email or "").strip().lower()


def is_valid_email(email: str | None) -> bool:
    return bool(EMAIL_REGEX.match(normalize_email(email)))


def validate_password_strength(password: str | None) -> tuple[bool, str | None]:
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return False, "Password must contain at least one letter and one number."
    return True, None


def validate_and_save_image(
    file_storage, upload_folder: str, max_bytes: int = 2 * 1024 * 1024
) -> str:
    """
    Validate an uploaded image strictly by extension, size, magic bytes,
    and Pillow decoding, then re-encode and store under a random UUID filename.

    Raises ValueError with a user-friendly message on invalid uploads.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("No file provided.")

    safe_original = secure_filename(file_storage.filename)
    if "." not in safe_original:
        raise ValueError("Uploaded file must have a valid .jpg, .jpeg, or .png extension.")

    ext = safe_original.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("Only JPG, JPEG, and PNG image files are allowed.")

    data = file_storage.read()
    if not data:
        raise ValueError("Uploaded image file is empty.")
    if len(data) > max_bytes:
        raise ValueError("Image size must not exceed 2 MB.")

    # Verify magic bytes match expected image signature
    if ext in {"jpg", "jpeg"} and not data.startswith(JPEG_MAGIC):
        raise ValueError("File content does not match a valid JPEG image.")
    if ext == "png" and not data.startswith(PNG_MAGIC):
        raise ValueError("File content does not match a valid PNG image.")

    # Verify full image decode with Pillow and re-save safely to strip metadata/payloads
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ALLOWED_PIL_FORMATS:
                raise ValueError("Unsupported image format.")
            target_ext = "jpg" if img.format == "JPEG" else "png"
            os.makedirs(upload_folder, exist_ok=True)
            random_name = f"{uuid.uuid4().hex}.{target_ext}"
            dest_path = os.path.join(upload_folder, random_name)
            if img.format == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            img.save(dest_path, format=img.format)
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("Uploaded file is corrupted or not a valid image.") from exc

    return random_name
