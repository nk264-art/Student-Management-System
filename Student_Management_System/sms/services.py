"""Private file storage, outbound email, and server-side Razorpay requests."""

import base64
import json
import os
import re
import smtplib
import uuid
import warnings
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

from flask import current_app
from werkzeug.utils import secure_filename


ASSIGNMENT_EXTENSIONS = {"pdf", "docx", "txt"}
MAX_ASSIGNMENT_BYTES = 5 * 1024 * 1024
MAX_PHOTO_BYTES = 4 * 1024 * 1024
_KEY_RE = re.compile(r"^[a-f0-9]{32}\.(?:jpg|pdf|docx|txt)$")


def uploads_enabled():
    return bool(current_app.config.get("UPLOADS_S3_BUCKET")) or not (
        os.getenv("VERCEL") and not current_app.config.get("UPLOADS_LOCAL_ON_VERCEL")
    )


def _s3_client():
    import boto3

    options = {"region_name": current_app.config.get("AWS_REGION") or None}
    if current_app.config.get("AWS_ENDPOINT_URL"):
        options["endpoint_url"] = current_app.config["AWS_ENDPOINT_URL"]
    return boto3.client("s3", **options)


def _store(key, data, content_type):
    bucket = current_app.config.get("UPLOADS_S3_BUCKET")
    if bucket:
        try:
            _s3_client().upload_fileobj(BytesIO(data), bucket, key, ExtraArgs={"ContentType": content_type})
        except Exception as exc:
            raise RuntimeError("Private file storage is temporarily unavailable.") from exc
        return
    if not uploads_enabled():
        raise RuntimeError("Configure private object storage before enabling uploads on Vercel.")
    root = Path(current_app.config["PRIVATE_UPLOAD_FOLDER"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = (root / key).resolve()
    if target.parent != root:
        raise ValueError("Invalid private upload key.")
    try:
        target.write_bytes(data)
    except OSError as exc:
        raise RuntimeError("Private file storage is temporarily unavailable.") from exc


def save_student_photo(upload):
    if not upload or not upload.filename:
        return None
    data = upload.stream.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise ValueError("Photo must be no larger than 4 MB.")
    try:
        from PIL import Image, ImageOps

        Image.MAX_IMAGE_PIXELS = 20_000_000
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError("Upload a JPG, PNG or WEBP photo.")
                image.verify()
            with Image.open(BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image).convert("RGB")
                image.thumbnail((1200, 1200))
                output = BytesIO()
                image.save(output, format="JPEG", quality=88, optimize=True)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("That file is not a valid image.") from exc
    key = f"{uuid.uuid4().hex}.jpg"
    _store(key, output.getvalue(), "image/jpeg")
    return key


def save_assignment_file(upload):
    if not upload or not upload.filename:
        return None, None
    original_name = secure_filename(upload.filename)[:255]
    ext = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    if ext not in ASSIGNMENT_EXTENSIONS:
        raise ValueError("Assignment files must be PDF, DOCX or TXT.")
    data = upload.stream.read(MAX_ASSIGNMENT_BYTES + 1)
    if len(data) > MAX_ASSIGNMENT_BYTES:
        raise ValueError("Assignment files must be no larger than 5 MB.")
    content_type = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "txt": "text/plain"}[ext]
    if ext == "pdf" and not data.startswith(b"%PDF-"):
        raise ValueError("The selected file is not a valid PDF.")
    if ext == "docx":
        try:
            with ZipFile(BytesIO(data)) as archive:
                if "[Content_Types].xml" not in archive.namelist() or "word/document.xml" not in archive.namelist():
                    raise ValueError("The selected file is not a valid DOCX document.")
        except BadZipFile as exc:
            raise ValueError("The selected file is not a valid DOCX document.") from exc
    if ext == "txt":
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Text submissions must use UTF-8 encoding.") from exc
    key = f"{uuid.uuid4().hex}.{ext}"
    _store(key, data, content_type)
    return key, original_name or f"submission.{ext}"


def download_private_file(key, download_name, content_type="application/octet-stream", as_attachment=True):
    if not key or not _KEY_RE.fullmatch(key):
        return None
    bucket = current_app.config.get("UPLOADS_S3_BUCKET")
    if bucket:
        disposition = "attachment" if as_attachment else "inline"
        try:
            url = _s3_client().generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key, "ResponseContentDisposition": f'{disposition}; filename="{secure_filename(download_name) or "download"}"', "ResponseContentType": content_type, "ResponseCacheControl": "private, no-store"},
                ExpiresIn=180,
            )
        except Exception:
            current_app.logger.exception("Could not generate a private object download URL.")
            return None
        from flask import redirect

        return redirect(url)
    path = Path(current_app.config["PRIVATE_UPLOAD_FOLDER"]).resolve() / key
    if path.parent != Path(current_app.config["PRIVATE_UPLOAD_FOLDER"]).resolve() or not path.is_file():
        return None
    from flask import send_file

    response = send_file(path, mimetype=content_type, as_attachment=as_attachment, download_name=secure_filename(download_name) or "download", conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def send_email(to_address, subject, body):
    host = current_app.config.get("SMTP_HOST")
    if not host or not to_address:
        return False
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = current_app.config.get("MAIL_FROM") or current_app.config.get("SMTP_USER") or "noreply@localhost"
    message["To"] = to_address
    message.set_content(body)
    port = int(current_app.config.get("SMTP_PORT") or 587)
    timeout = int(current_app.config.get("SMTP_TIMEOUT") or 10)
    with smtplib.SMTP(host, port, timeout=timeout) as client:
        client.ehlo()
        client.starttls()
        client.ehlo()
        username = current_app.config.get("SMTP_USER")
        password = current_app.config.get("SMTP_PASSWORD")
        if username and password:
            client.login(username, password)
        client.send_message(message)
    return True


def razorpay_configured():
    return bool(current_app.config.get("RAZORPAY_KEY_ID") and current_app.config.get("RAZORPAY_KEY_SECRET"))


def razorpay_request(method, path, payload=None):
    key_id = current_app.config.get("RAZORPAY_KEY_ID")
    secret = current_app.config.get("RAZORPAY_KEY_SECRET")
    if not key_id or not secret:
        raise RuntimeError("Razorpay is not configured.")
    credentials = base64.b64encode(f"{key_id}:{secret}".encode()).decode()
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(
        f"https://api.razorpay.com/v1/{path.lstrip('/')}",
        data=data,
        method=method,
        headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(req, timeout=12) as response:
            return json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise RuntimeError("The payment provider did not confirm the request.") from exc
