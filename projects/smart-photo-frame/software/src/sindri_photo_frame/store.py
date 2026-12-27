from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError


SUPPORTED_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
MAX_IMAGE_PIXELS = 100_000_000


@dataclass(frozen=True)
class Photo:
    id: str
    original_name: str
    media_type: str
    width: int
    height: int
    bytes: int
    stored_path: str
    created_at: str


class InvalidPhoto(ValueError):
    pass


class StorageQuotaExceeded(ValueError):
    pass


class PhotoStore:
    def __init__(self, root: Path, quota_bytes: int = 24 * 1024**3):
        self.root = root.resolve()
        self.quota_bytes = quota_bytes
        self.photos_dir = self.root / "photos"
        self.preview_dir = self.root / "previews"
        self.incoming_dir = self.root / ".incoming"
        for directory in (self.root, self.photos_dir, self.preview_dir, self.incoming_dir):
            directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except PermissionError:
            pass
        self.db_path = self.root / "frame.sqlite3"
        self._initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def _initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS photos (
                    id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    bytes INTEGER NOT NULL,
                    stored_path TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    interval_seconds INTEGER NOT NULL,
                    rotation INTEGER NOT NULL,
                    fit TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO settings(singleton, interval_seconds, rotation, fit)
                VALUES (1, 15, 0, 'contain');
                """
            )

    def used_bytes(self) -> int:
        with self.connect() as connection:
            row = connection.execute("SELECT COALESCE(SUM(bytes), 0) AS value FROM photos").fetchone()
        return int(row["value"])

    def list_photos(self) -> list[Photo]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM photos ORDER BY created_at, id").fetchall()
        return [Photo(**dict(row)) for row in rows]

    def photo_path(self, photo: Photo) -> Path:
        candidate = (self.root / photo.stored_path).resolve()
        if not candidate.is_relative_to(self.photos_dir):
            raise InvalidPhoto("stored photo path escapes the library")
        return candidate

    def add_temp_file(self, temporary: Path, original_name: str) -> tuple[Photo, bool]:
        size = temporary.stat().st_size
        if self.used_bytes() + size > self.quota_bytes:
            raise StorageQuotaExceeded("photo library quota exceeded")
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        with self.connect() as connection:
            existing = connection.execute("SELECT * FROM photos WHERE id = ?", (digest,)).fetchone()
        if existing:
            temporary.unlink(missing_ok=True)
            return Photo(**dict(existing)), False

        try:
            with Image.open(temporary) as probe:
                image_format = probe.format
                probe.verify()
            if image_format not in SUPPORTED_FORMATS:
                raise InvalidPhoto("only JPEG, PNG and WebP are accepted")
            with Image.open(temporary) as loaded:
                if loaded.width * loaded.height > MAX_IMAGE_PIXELS:
                    raise InvalidPhoto("image exceeds the 100 megapixel safety limit")
                normalized = ImageOps.exif_transpose(loaded)
                width, height = normalized.size
                preview = normalized.convert("RGB")
                preview.thumbnail((1280, 800), Image.Resampling.LANCZOS)
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise InvalidPhoto("uploaded file is not a valid supported image") from error

        suffix = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[image_format]
        destination = self.photos_dir / f"{digest}{suffix}"
        preview_path = self.preview_dir / f"{digest}.jpg"
        normalized_temp = self.incoming_dir / f"{digest}.preview.tmp"
        preview.save(normalized_temp, "JPEG", quality=88, optimize=True)
        os.replace(temporary, destination)
        os.replace(normalized_temp, preview_path)
        created_at = datetime.now(UTC).isoformat()
        photo = Photo(
            id=digest,
            original_name=(Path(original_name).name or "photo")[:255],
            media_type=SUPPORTED_FORMATS[image_format],
            width=width,
            height=height,
            bytes=size,
            stored_path=destination.relative_to(self.root).as_posix(),
            created_at=created_at,
        )
        try:
            with self.connect() as connection:
                connection.execute(
                    "INSERT INTO photos(id, original_name, media_type, width, height, bytes, stored_path, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    tuple(asdict(photo).values()),
                )
        except Exception:
            destination.unlink(missing_ok=True)
            preview_path.unlink(missing_ok=True)
            raise
        return photo, True

    def delete_photo(self, photo_id: str) -> bool:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
            if not row:
                return False
            photo = Photo(**dict(row))
            connection.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        self.photo_path(photo).unlink(missing_ok=True)
        (self.preview_dir / f"{photo_id}.jpg").unlink(missing_ok=True)
        return True

    def get_settings(self) -> dict[str, object]:
        with self.connect() as connection:
            row = connection.execute("SELECT interval_seconds, rotation, fit FROM settings WHERE singleton = 1").fetchone()
        return dict(row)

    def update_settings(self, *, interval_seconds: int | None = None, rotation: int | None = None, fit: str | None = None) -> dict[str, object]:
        current = self.get_settings()
        interval = int(current["interval_seconds"] if interval_seconds is None else interval_seconds)
        angle = int(current["rotation"] if rotation is None else rotation)
        fit_mode = str(current["fit"] if fit is None else fit)
        if not 15 <= interval <= 300:
            raise ValueError("interval_seconds must be between 15 and 300")
        if angle not in {0, 90, 180, 270}:
            raise ValueError("rotation must be 0, 90, 180 or 270")
        if fit_mode not in {"contain", "cover"}:
            raise ValueError("fit must be contain or cover")
        with self.connect() as connection:
            connection.execute(
                "UPDATE settings SET interval_seconds = ?, rotation = ?, fit = ? WHERE singleton = 1",
                (interval, angle, fit_mode),
            )
        return self.get_settings()

    @staticmethod
    def token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_session(self) -> str:
        token = secrets.token_urlsafe(32)
        created_at = datetime.now(UTC).isoformat()
        cutoff = (datetime.now(UTC) - timedelta(days=30)).isoformat()
        with self.connect() as connection:
            connection.execute("DELETE FROM sessions WHERE created_at < ?", (cutoff,))
            connection.execute("INSERT INTO sessions(token_hash, created_at) VALUES (?, ?)", (self.token_hash(token), created_at))
        return token

    def authenticate(self, token: str | None) -> bool:
        if not token:
            return False
        with self.connect() as connection:
            row = connection.execute("SELECT 1 FROM sessions WHERE token_hash = ?", (self.token_hash(token),)).fetchone()
        return row is not None
