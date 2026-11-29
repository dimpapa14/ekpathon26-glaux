import getpass
import argparse
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import date
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from analysis import GEMINI_LOG, HEIC_MIME, MAX_UPLOAD_BYTES, AnalysisError, ai_provider, align_preview_regions, analyze_image, locate_photo_board, request_quiz, lesson_answer, simple_explanation, pdf_page_text, inspect_file, render_preview
from greek_speech import OpenAIVoice, VoiceError, local_focus_wav


ROOT = Path(__file__).resolve().parent
DEMO_EMAIL = "demo@ekpathon.local"
DEMO_PASSWORD = "Ekpathon2026!"
COOKIE_NAME = "ekpathon_session"
SESSION_SECONDS = 7 * 24 * 60 * 60
MAX_JSON_BYTES = 1024 * 1024
MAX_PATCH_JSON_BYTES = 7 * 1024 * 1024
MAX_UPLOAD_JSON_BYTES = ((MAX_UPLOAD_BYTES + 2) // 3) * 4 + 8192
MAX_NOTE_IMAGES = 15
MAX_CHAT_IMAGE_CONTEXT_CHARS = 120_000
MAX_SPEECH_CHARS = 400
MAX_SPEECH_JSON_BYTES = 8 * 1024
MAX_SQLITE_INTEGER = (1 << 63) - 1
PASSWORD_ITERATIONS = 600_000
NOTE_ROUTE = re.compile(r"/api/notes/([1-9][0-9]{0,18})(?:/(original|preview|analyze|quiz|grade|simple|chat|page|images|live-text))?")
NOTE_COLUMNS = (
    "id, course_id, title, date, unit, filename, kind, pages, page, sample, "
    "transcription, diagram, explanation, personal, study_data, regions, quiz, language, version, corners, straightened, simple_text, material_type, proposal_checked"
)
EDITABLE_FIELDS = {
    "title": 200,
    "date": 10,
    "unit": 200,
    "transcription": 200_000,
    "diagram": 100_000,
    "explanation": 100_000,
    "personal": 100_000,
    "study_data": 200_000,
    "language": 2,
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL,
    samples_initialized INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash BLOB PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    UNIQUE (user_id, name),
    UNIQUE (id, user_id)
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    date TEXT NOT NULL,
    unit TEXT NOT NULL,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL,
    mime TEXT NOT NULL,
    pages INTEGER NOT NULL,
    page INTEGER NOT NULL DEFAULT 1,
    sample INTEGER NOT NULL DEFAULT 0,
    transcription TEXT NOT NULL DEFAULT '',
    diagram TEXT NOT NULL DEFAULT '',
    explanation TEXT NOT NULL DEFAULT '',
    personal TEXT NOT NULL DEFAULT '',
    quiz TEXT NOT NULL DEFAULT '{}',
    regions TEXT NOT NULL DEFAULT '[]',
    study_data TEXT NOT NULL DEFAULT '{}',
    language TEXT NOT NULL DEFAULT 'el',
    version INTEGER NOT NULL DEFAULT 1,
    corners TEXT,
    straightened INTEGER NOT NULL DEFAULT 0,
    proposal_checked INTEGER NOT NULL DEFAULT 0,
    material_type TEXT NOT NULL DEFAULT 'board',
    data BLOB NOT NULL,
    FOREIGN KEY (course_id, user_id) REFERENCES courses(id, user_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS camera_transfers (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL, image BLOB, mime TEXT, filename TEXT, digest BLOB,
    note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS camera_waiting ON camera_transfers(user_id) WHERE note_id IS NULL;
CREATE TABLE IF NOT EXISTS note_pages (
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    material TEXT NOT NULL,
    PRIMARY KEY(note_id, page)
);
CREATE TABLE IF NOT EXISTS live_transcripts (
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY(note_id, batch_id)
);
CREATE TABLE IF NOT EXISTS resource_ids (kind TEXT PRIMARY KEY, last_id INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS notes_by_user_date ON notes(user_id, date DESC, id DESC);
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)


def token_hash(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def configured():
    return ai_provider() is not None


def ai_quiz(row):
    quiz = json.loads(row["quiz"])
    return {} if quiz.get("source") == "prepared" else quiz


def public_note(row):
    result = dict(row)
    result.pop("proposal_checked", None)
    if "quiz" in result:
        result["quiz"] = ai_quiz(row)
    if "regions" in result:
        result["regions"] = json.loads(result["regions"])
    if "corners" in result:
        result["canStraighten"] = bool(json.loads(result.pop("corners") or "[]"))
        result["straightened"] = bool(result["straightened"])
    result["sample"] = bool(result["sample"])
    if result["kind"] == "image":
        result["image_limit"] = MAX_NOTE_IMAGES
    return result


def get_note(db, owner, note_id, columns=NOTE_COLUMNS):
    row = db.execute(
        f"SELECT {columns} FROM notes WHERE user_id = ? AND id = ?",
        (owner, note_id),
    ).fetchone()
    if row is None:
        raise ApiError(404, "Η σημείωση δεν βρέθηκε.")
    return row


def text_field(value, limit, label, required=False, strip=True):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ApiError(400, f"Μη έγκυρο πεδίο «{label}».")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ApiError(400, f"Μη έγκυρο πεδίο «{label}».") from None
    if strip:
        value = value.strip()
    if required and not value:
        raise ApiError(400, f"Συμπλήρωσε το πεδίο «{label}».")
    return value


def note_date(value):
    value = text_field(value, 10, "Ημερομηνία", required=True)
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return value
    except ValueError:
        pass
    raise ApiError(400, "Δώσε ημερομηνία στη μορφή ΕΕΕΕ-ΜΜ-ΗΗ.")


def positive_integer(value, message):
    if type(value) is not int or not 1 <= value <= MAX_SQLITE_INTEGER:
        raise ApiError(400, message)
    return value


class Application:
    def __init__(self, data_dir, public_dir=ROOT / "public", examples_dir=ROOT / "examples"):
        self.data_dir = Path(data_dir)
        self.public_dir = Path(public_dir).resolve()
        self.examples_dir = Path(examples_dir)
        manifest_path = self.examples_dir / "manifest.json"
        self.sample_manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db_path = (self.data_dir / "ekpathon.sqlite3").resolve()
        self.db_files = {Path(f"{self.db_path}{suffix}") for suffix in ("", "-wal", "-shm", "-journal")}
        os.close(os.open(self.db_path, os.O_CREAT | os.O_RDWR, 0o600))
        with self.database() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
            self.initialize_samples(db)
        self.greek_speech = OpenAIVoice.load()

    @contextmanager
    def database(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def initialize_samples(self, db):
        db.execute("BEGIN IMMEDIATE")
        image_columns = {row["name"] for row in db.execute("PRAGMA table_info(note_images)")}
        legacy_images = bool(image_columns) and "page" not in image_columns
        if legacy_images:
            db.execute("ALTER TABLE note_images RENAME TO note_images_legacy")
        db.execute("""CREATE TABLE IF NOT EXISTS note_images (
            note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
            page INTEGER NOT NULL CHECK(page >= 2),
            mime TEXT NOT NULL,
            data BLOB NOT NULL,
            camera_transfer TEXT,
            PRIMARY KEY(note_id, page),
            UNIQUE(note_id, camera_transfer)
        )""")
        if legacy_images:
            db.execute("""INSERT INTO note_images (note_id, page, mime, data, camera_transfer)
                          SELECT note_id, 2, mime, data, camera_transfer FROM note_images_legacy""")
            db.execute("DROP TABLE note_images_legacy")
        for table in ("courses", "notes"):
            db.execute(f"INSERT OR IGNORE INTO resource_ids SELECT ?, coalesce(max(id), 0) FROM {table}", (table,))
        if "simple_text" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN simple_text TEXT NOT NULL DEFAULT ''")
        if "corners" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN corners TEXT")
            db.execute("ALTER TABLE notes ADD COLUMN straightened INTEGER NOT NULL DEFAULT 0")
        if "study_data" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN study_data TEXT NOT NULL DEFAULT '{}'")
        if "regions" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN regions TEXT NOT NULL DEFAULT '[]'")
        if "quiz" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN quiz TEXT NOT NULL DEFAULT '{}'")
        if "regions_aligned" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN regions_aligned INTEGER NOT NULL DEFAULT 0")
        if "proposal_checked" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN proposal_checked INTEGER NOT NULL DEFAULT 0")
        if "material_type" not in {row["name"] for row in db.execute("PRAGMA table_info(notes)")}:
            db.execute("ALTER TABLE notes ADD COLUMN material_type TEXT NOT NULL DEFAULT 'board'")
            db.execute("UPDATE notes SET material_type='notes' WHERE sample=1 AND filename='derivative.jpg'")
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            # Re-detect on first open. Saved OCR boxes on a rectified photo refer
            # to the original homography and must continue using those corners.
            db.execute("""UPDATE notes SET corners = NULL, straightened = 0
                          WHERE kind = 'image' AND sample = 0 AND
                              (corners = '[]' OR (straightened = 1 AND transcription = '' AND
                               diagram = '' AND explanation = '' AND regions = '[]' AND study_data = '{}'))""")
            db.execute("PRAGMA user_version = 3")
        demo = db.execute("SELECT id, samples_initialized FROM users WHERE email = ?", (DEMO_EMAIL,)).fetchone()
        previous_version = demo["samples_initialized"] if demo else 0
        manifest_version = self.sample_manifest.get("version", 1)
        if demo is None:
            salt = secrets.token_bytes(16)
            user_id = db.execute(
                "INSERT INTO users (email, name, salt, password_hash) VALUES (?, ?, ?, ?)",
                (DEMO_EMAIL, "Άννα", salt, password_hash(DEMO_PASSWORD, salt)),
            ).lastrowid
        else:
            if previous_version >= manifest_version:
                return
            user_id = demo["id"]

        if not self.sample_manifest:
            return
        for filename in self.sample_manifest.get("retired_samples", []):
            db.execute("UPDATE notes SET sample=0, version=version+1 WHERE user_id=? AND filename=? AND sample=1",
                       (user_id, filename))
        for course in self.sample_manifest["courses"]:
            if course.get("since", 1) <= previous_version:
                continue
            existing = db.execute("SELECT id FROM courses WHERE user_id=? AND name=?",
                                  (user_id, course["name"])).fetchone()
            course_id = existing["id"] if existing else self.next_id(db, "courses")
            if not existing:
                db.execute("INSERT INTO courses(id,user_id,name) VALUES (?,?,?)", (course_id,user_id,course["name"]))
            for note in course["notes"]:
                filename = Path(note["filename"])
                if previous_version and db.execute(
                    "SELECT 1 FROM notes WHERE course_id=? AND filename=? AND title=?",
                    (course_id, filename.name, note["title"]),
                ).fetchone():
                    continue
                source_path = (self.examples_dir / filename).resolve()
                if not source_path.is_relative_to(self.examples_dir.resolve()):
                    raise ValueError(f"Μη έγκυρο αρχείο δείγματος: {filename}")
                data = source_path.read_bytes()
                kind, pages, mime = inspect_file(data)
                db.execute(
                    """INSERT INTO notes (
                        user_id, course_id, title, date, unit, filename, kind, mime, pages,
                        sample, transcription, diagram, explanation, language, data, id, regions,
                        regions_aligned, corners, straightened, quiz, simple_text, material_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
                    (
                        user_id, course_id, note["title"], note_date(note["date"]), note["unit"],
                        filename.name, kind, mime, pages, note["transcription"], note["diagram"],
                        note["explanation"], note.get("language", "el"), data, self.next_id(db, "notes"),
                        json.dumps(note.get("regions", []), ensure_ascii=False), json.dumps(note.get("corners", [])),
                        bool(note.get("straightened")), json.dumps({"questions": note.get("questions", [])}),
                        note.get("simple_text", ""), note.get("material_type", "board"),
                    ),
                )
        db.execute("UPDATE users SET samples_initialized = ? WHERE id = ?", (manifest_version, user_id))

    def session_user(self, session_token):
        if session_token is None:
            return None
        with self.database() as db:
            return db.execute(
                """SELECT users.id, users.name, users.email
                   FROM users JOIN sessions ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
                (token_hash(session_token), int(time.time())),
            ).fetchone()

    def login(self, email, password, previous_token):
        with self.database() as db:
            user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        salt = user["salt"] if user else bytes(16)
        supplied_hash = password_hash(password, salt)
        if user is None or not hmac.compare_digest(user["password_hash"], supplied_hash):
            raise ApiError(401, "Το email ή ο κωδικός είναι λανθασμένα.")

        now = int(time.time())
        session_token = secrets.token_urlsafe(32)
        with self.database() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            if previous_token is not None:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous_token),))
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (token_hash(session_token), user["id"], now + SESSION_SECONDS),
            )
        return {"name": user["name"], "email": user["email"]}, session_token

    def logout(self, session_token):
        if session_token is not None:
            with self.database() as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(session_token),))

    def library(self, owner):
        with self.database() as db:
            db.execute("BEGIN")
            courses = db.execute("SELECT id, name FROM courses WHERE user_id = ? ORDER BY id", (owner,)).fetchall()
            notes = db.execute(
                """SELECT id, course_id, title, date, unit, filename, kind, pages, page, sample, language, version
                   FROM notes WHERE user_id = ? ORDER BY date DESC, id DESC""",
                (owner,),
            ).fetchall()
        return {"courses": [dict(row) for row in courses], "notes": [public_note(row) for row in notes]}

    @staticmethod
    def next_id(db, kind):
        # Never reuse a deleted note URL or apply an in-flight analysis to a replacement.
        db.execute("UPDATE resource_ids SET last_id=last_id+1 WHERE kind=?", (kind,))
        return db.execute("SELECT last_id FROM resource_ids WHERE kind=?", (kind,)).fetchone()[0]

    def delete_course(self, owner, course_id, body):
        count = body.get("noteCount")
        if type(count) is not int or count < 0:
            raise ApiError(400, "Λείπει ο αριθμός σημειώσεων του μαθήματος.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM courses WHERE id=? AND user_id=?", (course_id, owner)).fetchone():
                raise ApiError(404, "Το μάθημα δεν βρέθηκε.")
            actual = db.execute("SELECT count(*) FROM notes WHERE course_id=? AND user_id=?", (course_id, owner)).fetchone()[0]
            if actual != count:
                raise ApiError(409, "Οι σημειώσεις του μαθήματος άλλαξαν. Ανανέωσε τη βιβλιοθήκη.")
            db.execute("DELETE FROM courses WHERE id=? AND user_id=?", (course_id, owner))

    def delete_note(self, owner, note_id, body):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if get_note(db, owner, note_id, "version")["version"] != version:
                raise ApiError(409, "Η σημείωση έχει αλλάξει. Ανανέωσε τη σελίδα.")
            db.execute("DELETE FROM notes WHERE id=? AND user_id=?", (note_id, owner))

    def create_course(self, owner, body):
        name = text_field(body.get("name"), 200, "Μάθημα", required=True)
        try:
            with self.database() as db:
                course_id = db.execute("INSERT INTO courses (id, user_id, name) VALUES (?, ?, ?)", (self.next_id(db, "courses"), owner, name)).lastrowid
        except sqlite3.IntegrityError:
            raise ApiError(409, "Υπάρχει ήδη μάθημα με αυτό το όνομα.") from None
        return {"id": course_id, "name": name}

    def create_note(self, owner, body):
        course_id = positive_integer(body.get("course_id"), "Επίλεξε ένα μάθημα.")
        title = text_field(body.get("title"), 200, "Τίτλος", required=True)
        when = note_date(body.get("date"))
        unit = text_field(body.get("unit", ""), 200, "Ενότητα")
        notebook = body.get("notebook", False)
        if type(notebook) is not bool:
            raise ApiError(400, "Μη έγκυρη επιλογή τύπου φωτογραφίας.")
        transfer = body.get("camera_transfer")
        if transfer is None:
            filename, data, kind, pages, mime = self.upload_file(body)
        elif not isinstance(transfer, str):
            raise ApiError(400, "Μη έγκυρη παραλαβή.")
        with self.database() as db:
            if transfer is not None:
                db.execute("BEGIN")
                row = self.camera_row(db, owner, transfer)
                if row["course_id"] != course_id:
                    raise ApiError(409, "Το μάθημα της παραλαβής άλλαξε.")
                if row["note_id"]:
                    return public_note(get_note(db, owner, row["note_id"]))
                if row["filename"] is None:
                    raise ApiError(409, "Η φωτογραφία δεν έχει φτάσει.")
                data = db.execute("SELECT image FROM camera_transfers WHERE id=?", (transfer,)).fetchone()[0]
                filename, kind, pages, mime = row["filename"], "image", 1, row["mime"]
            if not db.execute("SELECT 1 FROM courses WHERE user_id=? AND id=?", (owner, course_id)).fetchone():
                raise ApiError(404, "Το μάθημα δεν βρέθηκε.")

        corners, material_type = self.prepare_photo(data, notebook) if kind == "image" else ([], "unknown")

        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if transfer is not None:
                row = self.camera_row(db, owner, transfer)
                if row["note_id"]:
                    return public_note(get_note(db, owner, row["note_id"]))
            if not db.execute("SELECT 1 FROM courses WHERE user_id=? AND id=?", (owner, course_id)).fetchone():
                raise ApiError(404, "Το μάθημα δεν βρέθηκε.")
            note_id = db.execute(
                """INSERT INTO notes (id, user_id, course_id, title, date, unit, filename, kind, mime, pages, data,
                                     corners, straightened, proposal_checked, material_type)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (self.next_id(db, "notes"), owner, course_id, title, when, unit, filename, kind, mime, pages, data,
                 json.dumps(corners), bool(corners), kind == "image", material_type),
            ).lastrowid
            if kind == "pdf":
                db.execute("UPDATE notes SET transcription=? WHERE id=?", (pdf_page_text(data, 1), note_id))
                self.store_page(db, get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned"))
            if transfer is not None:
                db.execute("UPDATE camera_transfers SET image=NULL, note_id=? WHERE id=?", (note_id, transfer))
            return public_note(get_note(db, owner, note_id))

    @staticmethod
    def prepare_photo(data, notebook):
        try:
            return locate_photo_board(render_preview(data), use_ai=configured(), notebook=notebook, identify=True)
        except AnalysisError:
            return [], "notes" if notebook else "unknown"

    def add_note_image(self, owner, note_id, body):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        notebook = body.get("notebook", False)
        if type(notebook) is not bool:
            raise ApiError(400, "Μη έγκυρη επιλογή τύπου φωτογραφίας.")
        transfer = body.get("camera_transfer")
        if transfer is not None and not isinstance(transfer, str):
            raise ApiError(400, "Μη έγκυρη παραλαβή.")
        with self.database() as db:
            db.execute("BEGIN")
            note = get_note(db, owner, note_id)
            if transfer is not None:
                row = self.camera_row(db, owner, transfer)
                if row["course_id"] != note["course_id"]:
                    raise ApiError(409, "Η φωτογραφία αφορά άλλο μάθημα.")
                if row["note_id"] == note_id and db.execute(
                    "SELECT 1 FROM note_images WHERE note_id=? AND camera_transfer=?", (note_id, transfer)
                ).fetchone():
                    return public_note(note)
                if row["note_id"] or not row["filename"]:
                    raise ApiError(409, "Η φωτογραφία δεν είναι διαθέσιμη για προσθήκη.")
                data = db.execute("SELECT image FROM camera_transfers WHERE id=?", (transfer,)).fetchone()[0]
                filename, kind, mime = row["filename"], "image", row["mime"]
            if note["version"] != version:
                raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
            if note["kind"] != "image" or note["sample"]:
                raise ApiError(422, "Η σημείωση δεν δέχεται επιπλέον εικόνες.")
            if note["pages"] >= MAX_NOTE_IMAGES:
                raise ApiError(422, f"Μπορείς να προσθέσεις έως {MAX_NOTE_IMAGES} εικόνες ανά σημείωση.")
        if transfer is None:
            filename, data, kind, _, mime = self.upload_file(body)
        if kind != "image":
            raise ApiError(415, "Επίλεξε μια φωτογραφία για προσθήκη στη σημείωση.")
        corners, material_type = self.prepare_photo(data, notebook)
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            current = get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned")
            if transfer is not None:
                row = self.camera_row(db, owner, transfer)
                if row["note_id"] == note_id and db.execute(
                    "SELECT 1 FROM note_images WHERE note_id=? AND camera_transfer=?", (note_id, transfer)
                ).fetchone():
                    return public_note(current)
                if row["note_id"]:
                    raise ApiError(409, "Η φωτογραφία έχει ήδη χρησιμοποιηθεί.")
            if current["version"] != version:
                raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
            page = current["pages"] + 1
            db.execute("INSERT INTO note_images VALUES (?, ?, ?, ?, ?)", (note_id, page, mime, data, transfer))
            material = dict(filename=filename, material_type=material_type, corners=json.dumps(corners),
                            straightened=bool(corners), proposal_checked=1)
            self.activate_page(db, owner, current, page, new_image=material)
            db.execute("UPDATE notes SET pages=?, version=version+1 WHERE id=?", (page, note_id))
            if transfer is not None:
                db.execute("UPDATE camera_transfers SET image=NULL, note_id=? WHERE id=?", (note_id, transfer))
            return public_note(get_note(db, owner, note_id))

    @staticmethod
    def upload_file(body):
        filename = text_field(body.get("filename"), 255, "Όνομα αρχείου", required=True)
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if filename in ("", ".", "..") or any(ord(char) < 32 or ord(char) == 127 for char in filename):
            raise ApiError(400, "Μη έγκυρο όνομα αρχείου.")

        encoded = body.get("data")
        if not isinstance(encoded, str) or not encoded:
            raise ApiError(400, "Επίλεξε αρχείο για μεταφόρτωση.")
        if len(encoded) > ((MAX_UPLOAD_BYTES + 2) // 3) * 4:
            raise ApiError(413, "Το αρχείο υπερβαίνει το όριο των 25 MB.")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise ApiError(400, "Το αρχείο δεν μεταφορτώθηκε σωστά.") from None
        if len(data) > MAX_UPLOAD_BYTES:
            raise ApiError(413, "Το αρχείο υπερβαίνει το όριο των 25 MB.")

        kind, pages, mime = inspect_file(data)
        return filename, data, kind, pages, mime

    @staticmethod
    def camera_row(db, owner, transfer=None):
        sql = """SELECT t.id,t.filename,t.mime,t.note_id,t.course_id,c.name AS course
                 FROM camera_transfers t JOIN courses c ON c.id=t.course_id
                 WHERE t.user_id=? AND t.expires>?"""
        args = [owner, int(time.time())]
        if transfer is None:
            return db.execute(sql + " AND t.note_id IS NULL", args).fetchone()
        row = db.execute(sql + " AND t.id=?", (*args, transfer)).fetchone()
        if not row:
            raise ApiError(410, "Η παραλαβή έληξε ή ακυρώθηκε. Ξεκίνησε νέα από το laptop.")
        return row

    def camera_request(self, owner, course_id):
        course_id = positive_integer(course_id, "Επίλεξε μάθημα.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM camera_transfers WHERE expires<=?", (int(time.time()),))
            if self.camera_row(db, owner):
                raise ApiError(409, "Υπάρχει ανοιχτή παραλαβή. Κλείσε την προηγούμενη φόρμα ή περίμενε τη λήξη της.")
            if not db.execute("SELECT id FROM courses WHERE id=? AND user_id=?", (course_id,owner)).fetchone():
                raise ApiError(404, "Το μάθημα δεν βρέθηκε.")
            key = secrets.token_hex(16)
            db.execute("INSERT INTO camera_transfers(id,user_id,course_id,expires) VALUES(?,?,?,?)",
                       (key, owner, course_id, int(time.time()) + 300))
            return dict(self.camera_row(db, owner, key))

    def camera_receive(self, owner, key, data):
        kind, _, mime = inspect_file(data)
        if kind != "image":
            raise ApiError(415, "Επίλεξε φωτογραφία JPG, PNG, WebP ή HEIC.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.camera_row(db, owner, key)
            digest = hashlib.sha256(data).digest()
            if row["filename"] is not None:
                previous = db.execute("SELECT digest FROM camera_transfers WHERE id=?", (key,)).fetchone()[0]
                if previous != digest:
                    raise ApiError(409, "Η παραλαβή έχει ήδη άλλη φωτογραφία.")
            else:
                extension = ".heic" if mime == HEIC_MIME else mimetypes.guess_extension(mime)
                name = "Πίνακας-" + date.today().isoformat() + extension
                db.execute("UPDATE camera_transfers SET filename=?,mime=?,image=?,digest=?,expires=? WHERE id=?",
                           (name, mime, data, digest, int(time.time()) + 86400, key))
            return {"received": True}

    @staticmethod
    def store_page(db, note):
        material = {key: note[key] for key in (
            "transcription", "diagram", "explanation", "language", "quiz", "simple_text",
            "regions", "regions_aligned", "study_data",
        )}
        if note["kind"] == "image":
            material.update({key: note[key] for key in (
                "filename", "material_type", "corners", "straightened", "proposal_checked",
            )})
        db.execute("INSERT OR REPLACE INTO note_pages VALUES (?, ?, ?)",
                   (note["id"], note["page"], json.dumps(material, ensure_ascii=False)))

    def activate_page(self, db, owner, note, page, *, new_image=None):
        self.store_page(db, note)
        saved = db.execute("SELECT material FROM note_pages WHERE note_id=? AND page=?",
                           (note["id"], page)).fetchone()
        if saved:
            material = json.loads(saved["material"])
        else:
            transcription = "" if new_image is not None else pdf_page_text(get_note(db, owner, note["id"], "data")["data"], page)
            material = dict(transcription=transcription, diagram="", explanation="", language="el",
                            quiz="{}", simple_text="", regions="[]", regions_aligned=1, study_data="{}")
            if new_image is not None:
                material.update(new_image)
        assignments = ", ".join(f"{key}=?" for key in material)
        db.execute(f"UPDATE notes SET {assignments}, page=? WHERE id=? AND user_id=?",
                   (*material.values(), page, note["id"], owner))
        self.store_page(db, get_note(db, owner, note["id"], NOTE_COLUMNS + ", regions_aligned"))

    def select_page(self, owner, note_id, body):
        page = positive_integer(body.get("page"), "Μη έγκυρη σελίδα.")
        version = positive_integer(body.get("version"), "Λείπει η έκδοση σημείωσης.")
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            note = get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned")
            if note["version"] != version:
                raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
            if page > note["pages"]:
                raise ApiError(400, "Η σελίδα δεν υπάρχει.")
            if page != note["page"]:
                self.activate_page(db, owner, note, page)
                db.execute("UPDATE notes SET version=version+1 WHERE id=?", (note_id,))
        return self.read_note(owner, note_id)

    @staticmethod
    def note_source(db, owner, note_id, page):
        source = dict(get_note(db, owner, note_id, "filename, mime, kind, page, pages, corners, straightened"))
        if page > source["pages"]:
            raise ApiError(400, "Η σελίδα δεν υπάρχει στο αρχείο.")
        if source["kind"] == "image" and page != source["page"]:
            saved = db.execute("SELECT material FROM note_pages WHERE note_id=? AND page=?", (note_id, page)).fetchone()
            if saved:
                material = json.loads(saved["material"])
                source.update({key: material[key] for key in ("filename", "corners", "straightened")})
        if source["kind"] == "image" and page > 1:
            image = db.execute("SELECT mime, data FROM note_images WHERE note_id=? AND page=?", (note_id, page)).fetchone()
            if image is None:
                raise ApiError(404, "Η εικόνα δεν βρέθηκε.")
            source.update(image)
        else:
            source["data"] = get_note(db, owner, note_id, "data")["data"]
        source["render_page"] = page if source["kind"] == "pdf" else 1
        return source

    def live_text(self, owner, note_id, body=None):
        with self.database() as db:
            if body is not None:
                db.execute("BEGIN IMMEDIATE")
            get_note(db, owner, note_id, "id")
            if body is None:
                return {"entries": [dict(row) for row in db.execute(
                    "SELECT batch_id, text FROM live_transcripts WHERE note_id=? ORDER BY rowid", (note_id,))]}
            batch = text_field(body.get("batch_id"), 36, "Αναγνωριστικό", required=True)
            text = text_field(body.get("text"), 500_000, "Μεταγραφή", required=True)
            db.execute("INSERT OR IGNORE INTO live_transcripts VALUES (?, ?, ?)", (note_id, batch, text))
            stored = db.execute("SELECT text FROM live_transcripts WHERE note_id=? AND batch_id=?",
                                (note_id, batch)).fetchone()["text"]
            if stored != text:
                raise ApiError(409, "Η μεταγραφή με αυτό το αναγνωριστικό έχει ήδη αποθηκευτεί.")
            return {"batch_id": batch}

    def read_note(self, owner, note_id):
        with self.database() as db:
            note = get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned")
            if note["kind"] == "pdf" and not db.execute(
                "SELECT 1 FROM note_pages WHERE note_id=? AND page=?", (note_id, note["page"])
            ).fetchone():
                db.execute("BEGIN IMMEDIATE")
                note = get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned")
                if not note["transcription"]:
                    data = get_note(db, owner, note_id, "data")["data"]
                    text = pdf_page_text(data, note["page"])
                    if text:
                        db.execute("UPDATE notes SET transcription=?, version=version+1 WHERE id=?", (text, note_id))
                self.store_page(db, get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned"))
            if not note["sample"] and note["regions_aligned"] < 2 and note["regions"] != "[]":
                source = self.note_source(db, owner, note_id, note["page"])
                corners = json.loads(note["corners"] or "[]") if note["straightened"] else None
                preview = render_preview(source["data"], page=source["render_page"], corners=corners)
                regions = align_preview_regions(preview, json.loads(note["regions"]),
                                                refine=not note["regions_aligned"], board_surface=note["kind"] == "image")
                db.execute("""UPDATE notes SET regions=?, regions_aligned=2, version=version+1
                              WHERE user_id=? AND id=? AND version=? AND regions_aligned<2""",
                           (json.dumps(regions, ensure_ascii=False), owner, note_id, note["version"]))
            return public_note(get_note(db, owner, note_id))

    def patch_note(self, owner, note_id, body):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        labels = {
            "title": "Τίτλος", "unit": "Ενότητα", "transcription": "Μεταγραφή", "diagram": "Διάγραμμα",
            "explanation": "Επεξήγηση", "personal": "Προσωπικά σχόλια", "study_data": "Στοιχεία μελέτης", "language": "Γλώσσα",
        }
        changes = {}
        for field, limit in EDITABLE_FIELDS.items():
            if field not in body:
                continue
            if field == "date":
                changes[field] = note_date(body[field])
            else:
                changes[field] = text_field(
                    body[field], limit, labels[field], required=field == "title", strip=field in ("title", "unit"),
                )
        if "study_data" in changes:
            try:
                study = json.loads(changes["study_data"])
            except (ValueError, RecursionError):
                study = None
            if not isinstance(study, dict) or not all(
                group in {"answers", "equations", "quizAnswers"} and isinstance(items, dict)
                and all(isinstance(value, str) for value in items.values())
                for group, items in study.items()
            ):
                raise ApiError(400, "Μη έγκυρα στοιχεία μελέτης.")
        if "language" in changes and changes["language"] not in ("el", "en"):
            raise ApiError(400, "Η γλώσσα πρέπει να είναι ελληνικά ή αγγλικά.")
        if "material_type" in body:
            material_type = body["material_type"]
            if material_type not in ("board", "notes", "unknown"):
                raise ApiError(400, "Μη έγκυρος τύπος υλικού.")
            changes["material_type"] = material_type

        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            note = get_note(db, owner, note_id)
            if note["version"] != version:
                raise ApiError(409, "Η σημείωση έχει αλλάξει. Φόρτωσε ξανά την τελευταία έκδοση.")
            if "material_type" in changes and (note["kind"] != "image" or note["sample"]):
                raise ApiError(422, "Ο τύπος υλικού αλλάζει μόνο σε προσωπικές εικόνες.")
            if not changes:
                return public_note(note)
            if any(key in changes and changes[key] != note[key] for key in ("transcription", "diagram", "explanation")):
                changes["simple_text"] = ""
            assignments = ", ".join(f"{field} = ?" for field in changes)
            db.execute(
                f"UPDATE notes SET {assignments}, version = version + 1 WHERE user_id = ? AND id = ?",
                (*changes.values(), owner, note_id),
            )
            return public_note(get_note(db, owner, note_id))

    def analyze_note(self, owner, note_id, body):
        page = positive_integer(body.get("page", 1), "Μη έγκυρη σελίδα.")
        version = None
        if "version" in body:
            version = positive_integer(body["version"], "Μη έγκυρη έκδοση της σημείωσης.")
        crop = body.get("crop")
        if crop is not None:
            if (not isinstance(crop, list) or len(crop) != 4
                    or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in crop)
                    or crop[0] >= crop[2] or crop[1] >= crop[3]):
                raise ApiError(400, "Επίλεξε μια έγκυρη περιοχή ανάλυσης.")

        with self.database() as db:
            db.execute("BEGIN")
            note = get_note(db, owner, note_id)
            if version is not None and version != note["version"]:
                raise ApiError(409, "Η σημείωση έχει αλλάξει. Φόρτωσε ξανά την τελευταία έκδοση.")
            if page > note["pages"]:
                raise ApiError(400, "Η σελίδα δεν υπάρχει στο αρχείο.")
            if note["kind"] == "image" and page != note["page"]:
                raise ApiError(409, "Επίλεξε πρώτα την εικόνα που θέλεις να αναλύσεις.")
            if note["sample"]:
                if page != 1 or crop is not None:
                    raise ApiError(422, "Το δείγμα έχει έτοιμη ανάλυση για ολόκληρη την πρώτη σελίδα.")
                return public_note(note)
            straightened = body.get("straightened", bool(note["straightened"]))
            corners = json.loads(note["corners"] or "[]")
            if type(straightened) is not bool or (straightened and not corners):
                raise ApiError(400, "Δεν υπάρχει διαθέσιμη διόρθωση προοπτικής.")
            source = self.note_source(db, owner, note_id, page)

        find_again = body.get("findBoard", False)
        if type(find_again) is not bool or (find_again and (crop is not None or note["kind"] != "image")):
            raise ApiError(400, "Ο εντοπισμός πίνακα απαιτεί ολόκληρη φωτογραφία.")
        needs_board = (note["kind"] == "image" and crop is None and not corners
                       and not note["proposal_checked"] and "straightened" not in body)
        crop_fallback = False
        material_type = note["material_type"]
        try:
            if find_again or needs_board:
                jpeg = render_preview(source["data"])
                corners, material_type = locate_photo_board(jpeg, notebook=material_type == "notes", identify=True)
                straightened = bool(corners)
                if straightened:
                    jpeg = render_preview(source["data"], corners=corners)
            else:
                jpeg = render_preview(source["data"], page=source["render_page"], crop=crop, corners=corners if straightened else None)
            results = analyze_image(jpeg, board=True) if straightened else analyze_image(jpeg)
            if straightened and crop is None:
                transcription = results["transcription"].casefold()
                for marker in ("[δεν εντοπίστηκε κείμενο]", "[δυσανάγνωστο]", "[?]"):
                    transcription = transcription.replace(marker, "")
                if not transcription.strip():
                    # Verify against the original before committing the proposed geometry.
                    jpeg = render_preview(source["data"], page=source["render_page"])
                    results = analyze_image(jpeg)
                    straightened, corners, crop_fallback = False, [], True
        except AnalysisError as error:
            raise ApiError(502 if configured() else 503, str(error)) from None

        detected = align_preview_regions(jpeg, results.get("regions", []), board_surface=note["kind"] == "image")
        left, top, right, bottom = crop or (0, 0, 1, 1)
        regions = [{"text": region["text"], "left": left + (right - left) * region["left"],
                    "right": left + (right - left) * region["right"],
                    "top": top + (bottom - top) * region["top"],
                    "bottom": top + (bottom - top) * region["bottom"]}
                   for region in detected]
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            current = get_note(db, owner, note_id, NOTE_COLUMNS + ", regions_aligned")
            if current["version"] != note["version"]:
                raise ApiError(409, "Η σημείωση άλλαξε κατά την ανάλυση. Δοκίμασε ξανά.")
            if current["page"] != page:
                self.activate_page(db, owner, current, page)
            updated = db.execute(
                """UPDATE notes SET transcription = ?, diagram = ?, explanation = ?, language = ?, simple_text = '',
                   quiz = ?, regions = ?, regions_aligned = 2, page = ?, straightened = ?, corners = ?,
                   material_type = ?, proposal_checked = ?, version = version + 1 WHERE user_id = ? AND id = ? AND version = ?""",
                (
                    results["transcription"], results["diagram"], results["explanation"], results["language"],
                    json.dumps({"questions": results["questions"]}, ensure_ascii=False),
                    json.dumps(regions, ensure_ascii=False), page, straightened, json.dumps(corners),
                    material_type, note["proposal_checked"] or find_again or needs_board or crop_fallback, owner, note_id, note["version"],
                ),
            )
            if updated.rowcount != 1:
                raise ApiError(409, "Η σημείωση άλλαξε κατά την ανάλυση. Δοκίμασε ξανά.")
            return public_note(get_note(db, owner, note_id)) | {"cropFallback": crop_fallback}

    def chat(self, owner, note_id, body):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        question = text_field(body.get("question"), 2000, "Ερώτηση", required=True)
        history = body.get("history", [])
        simple = body.get("simple", False)
        if type(simple) is not bool or not isinstance(history, list) or len(history) > 6:
            raise ApiError(400, "Μη έγκυρα στοιχεία συνομιλίας.")
        turns = []
        for turn in history:
            if not isinstance(turn, dict):
                raise ApiError(400, "Μη έγκυρη συνομιλία.")
            turns.append({key: text_field(turn.get(key), limit, key, required=True)
                          for key, limit in (("question", 2000), ("answer", 6000))})
        fields = ("transcription", "diagram", "explanation")
        with self.database() as db:
            db.execute("BEGIN")
            note = get_note(db, owner, note_id)
            if note["version"] != version:
                raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
            material = {key: note[key] for key in fields}
            has_material = any(value.strip() for value in material.values())
            if note["kind"] == "image" and note["pages"] > 1:
                saved = {row["page"]: json.loads(row["material"]) for row in db.execute(
                    "SELECT page, material FROM note_pages WHERE note_id=? AND page<>?", (note_id, note["page"])
                )}
                saved[note["page"]] = note
                images = [{"image": index, "type": image["material_type"], **{key: image[key] for key in fields}}
                          for index, image in sorted(saved.items())]
                has_material = any(image[key].strip() for image in images for key in fields)
                total = sum(len(image[key]) for image in images for key in fields)
                if total > MAX_CHAT_IMAGE_CONTEXT_CHARS:
                    budget = MAX_CHAT_IMAGE_CONTEXT_CHARS // len(images) // len(fields)
                    for image in images:
                        for key in fields:
                            if len(image[key]) > budget:
                                image[key] = image[key][:budget - 1] + "…"
                material = {"active_image": note["page"], "images": images}
            if not has_material:
                raise ApiError(422, "Χρειάζεται πρώτα κείμενο μαθήματος.")
            material.update(title=note["title"], unit=note["unit"])
            if simple and note["simple_text"]:
                material["simple_explanation"] = note["simple_text"]
        try:
            return {"answer": lesson_answer(material, turns, question, simple)}
        except AnalysisError as error:
            raise ApiError(502 if configured() else 503, str(error)) from None

    def simple_reading(self, owner, note_id, body):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        with self.database() as db:
            note = get_note(db, owner, note_id)
        if version != note["version"]:
            raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
        text = note["simple_text"]
        if text:
            return {"text": text}
        material = {key: note[key] for key in ("transcription", "diagram", "explanation")}
        if not any(value.strip() for value in material.values()):
            raise ApiError(422, "Πρόσθεσε πρώτα το κείμενο του μαθήματος.")
        if note["sample"]:
            for course in self.sample_manifest.get("courses", []):
                for sample in course["notes"]:
                    if sample["filename"] == note["filename"] and all(sample[k] == v for k, v in material.items()):
                        text = sample.get("simple_text", "")
        if not text:
            try:
                text = simple_explanation(material)
            except AnalysisError as error:
                raise ApiError(502 if configured() else 503, str(error)) from None
        with self.database() as db:
            saved = db.execute("UPDATE notes SET simple_text=? WHERE user_id=? AND id=? AND version=?",
                               (text, owner, note_id, version))
            if saved.rowcount != 1:
                raise ApiError(409, "Η σημείωση άλλαξε. Άνοιξέ τη ξανά.")
        return {"text": text}

    def quiz(self, owner, note_id, body, grade):
        version = positive_integer(body.get("version"), "Λείπει η έκδοση της σημείωσης.")
        with self.database() as db:
            note = get_note(db, owner, note_id)
        if version != note["version"]:
            raise ApiError(409, "Η σημείωση άλλαξε. Φόρτωσε ξανά την τελευταία έκδοση.")
        material = {key: note[key] for key in ("transcription", "diagram", "explanation")}
        if not any(material.values()):
            raise ApiError(422, "Κάνε πρώτα ανάλυση του υλικού.")
        quiz = ai_quiz(note)
        try:
            if grade:
                questions = quiz.get("questions")
                if not questions:
                    raise ApiError(422, "Δημιούργησε πρώτα κουίζ.")
                draft = json.loads(note["study_data"]).get("quizAnswers", {})
                answers = [text_field(draft.get(q, ""), 4000, "Απάντηση", required=True) for q in questions]
                quiz.update(evaluations=request_quiz(material, questions, answers), answers=answers)
            elif quiz.get("questions"):
                return public_note(note)
            else:
                quiz = {"questions": request_quiz(material)}
        except AnalysisError as error:
            raise ApiError(502 if configured() else 503, str(error)) from None
        with self.database() as db:
            updated = db.execute("UPDATE notes SET quiz=?, version=version+1 WHERE user_id=? AND id=? AND version=?",
                                 (json.dumps(quiz, ensure_ascii=False), owner, note_id, version))
            if updated.rowcount != 1:
                raise ApiError(409, "Η σημείωση άλλαξε. Φόρτωσε ξανά την τελευταία έκδοση.")
            return public_note(get_note(db, owner, note_id))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.dispatch("GET")

    def do_HEAD(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def do_PATCH(self):
        self.dispatch("PATCH")

    def dispatch(self, method):
        self.close_connection = True
        self.connection.settimeout(30)
        try:
            host = self.headers.get_all("Host", [])
            if len(host) != 1 or host[0].lower() not in self.server.allowed_hosts:
                raise ApiError(400, "Μη έγκυρη διεύθυνση εφαρμογής.")
            if method in ("POST", "PATCH", "DELETE"):
                self.verify_origin(host[0])
            target = urlsplit(self.path)
            if target.scheme or target.netloc:
                raise ApiError(400, "Μη έγκυρη διεύθυνση.")
            if target.path.startswith("/api/"):
                self.api(method, target.path, target.query)
            elif method == "GET":
                self.static(target.path)
            else:
                raise ApiError(404, "Η διεύθυνση δεν βρέθηκε.")
        except ApiError as error:
            self.send_json(error.status, {"error": str(error)})
        except AnalysisError as error:
            self.send_json(422, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            self.log_error("Απρόβλεπτο σφάλμα στο αίτημα %s", method)
            self.send_json(500, {"error": "Παρουσιάστηκε σφάλμα. Δοκίμασε ξανά."})

    def verify_origin(self, host):
        origins = self.headers.get_all("Origin", [])
        expected = self.server.public_origin if host.lower() == self.server.public_host else f"http://{host.lower()}"
        if origins and origins != [expected]:
            raise ApiError(403, "Το αίτημα πρέπει να προέρχεται από την εφαρμογή.")
        sites = self.headers.get_all("Sec-Fetch-Site", [])
        if sites and sites != ["same-origin"]:
            raise ApiError(403, "Το αίτημα πρέπει να προέρχεται από την εφαρμογή.")

    def session_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        session = cookie.get(COOKIE_NAME)
        if session is not None and re.fullmatch(r"[A-Za-z0-9_-]{43}", session.value):
            return session.value
        return None

    def json_body(self, limit=MAX_JSON_BYTES):
        content_types = self.headers.get_all("Content-Type", [])
        if len(content_types) != 1 or self.headers.get_content_type() != "application/json":
            raise ApiError(415, "Το αίτημα πρέπει να είναι σε μορφή JSON.")
        raw = self.read_body(limit)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            raise ApiError(400, "Μη έγκυρα δεδομένα JSON.")
        return body

    def read_body(self, limit):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
            raise ApiError(411, "Λείπει το μήκος του αιτήματος.")
        length = lengths[0]
        if not re.fullmatch(r"[0-9]{1,12}", length):
            raise ApiError(400, "Μη έγκυρο μήκος αιτήματος.")
        length = int(length)
        if length > limit:
            raise ApiError(413, "Το αίτημα υπερβαίνει το επιτρεπόμενο μέγεθος.")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ApiError(400, "Ελλιπές αίτημα.")
        return raw

    def api(self, method, path, query):
        app = self.server.app
        session_token = self.session_token()
        if path == "/api/session" and method == "GET":
            user = app.session_user(session_token)
            identity = {"name": user["name"], "email": user["email"]} if user else None
            self.send_json(200, self.session_details(identity))
            return
        if path == "/api/focus-speech" and method == "POST":
            body = self.json_body(MAX_SPEECH_JSON_BYTES)
            text = text_field(body.get("text"), MAX_SPEECH_CHARS, "Κείμενο", required=True)
            try:
                audio = local_focus_wav(text)
            except (OSError, VoiceError):
                raise ApiError(503, "Η τοπική ελληνική φωνή δεν είναι διαθέσιμη.") from None
            self.send_body(200, "audio/wav", audio)
            return
        if path == "/api/login" and method == "POST":
            body = self.json_body()
            email = text_field(body.get("email"), 320, "Email", required=True).lower()
            password = text_field(body.get("password"), 256, "Κωδικός", required=True, strip=False)
            user, session_token = app.login(email, password, session_token)
            self.send_json(200, self.session_details(user), self.session_cookie(session_token))
            return
        if path == "/api/logout" and method == "POST":
            self.json_body()
            app.logout(session_token)
            self.send_json(200, self.session_details(None), self.session_cookie(""))
            return

        user = app.session_user(session_token)
        if user is None:
            raise ApiError(401, "Συνδέσου για να δεις τις σημειώσεις σου.")
        if path in {"/api/speech", "/api/transcribe", "/api/live-transcription"} and method == "POST":
            if app.greek_speech is None:
                raise ApiError(503, "Η φωνή OpenAI χρειάζεται OPENAI_API_KEY στον διακομιστή.")
            try:
                if path == "/api/live-transcription":
                    offer = text_field(self.json_body(65536).get("sdp"), 60000, "SDP", required=True, strip=False)
                    if not offer.startswith("v=0\r\n") or "m=audio " not in offer:
                        raise ApiError(400, "Μη έγκυρο αίτημα σύνδεσης ήχου.")
                    self.send_json(200, {"sdp": app.greek_speech.live_transcription(offer)})
                elif path == "/api/speech":
                    body = self.json_body(MAX_SPEECH_JSON_BYTES)
                    text = text_field(body.get("text"), MAX_SPEECH_CHARS, "Κείμενο", required=True)
                    language = body.get("language", "el")
                    if language not in ("el", "en"):
                        raise ApiError(400, "Μη έγκυρη γλώσσα.")
                    self.send_body(200, "audio/wav", app.greek_speech.wav(text, language))
                else:
                    extension = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg"}.get(self.headers.get_content_type())
                    if not extension:
                        raise ApiError(415, "Μη υποστηριζόμενη μορφή ήχου.")
                    language = self.headers.get("X-Audio-Language", "el")
                    if language not in ("el", "en"):
                        raise ApiError(400, "Μη έγκυρη γλώσσα.")
                    audio = self.read_body(4 * 1024 * 1024)
                    if not audio:
                        raise ApiError(400, "Η ηχογράφηση είναι κενή.")
                    self.send_json(200, {"text": app.greek_speech.transcribe(audio, extension, language)})
            except VoiceError:
                raise ApiError(502, "Η υπηρεσία φωνής OpenAI απέτυχε. Δοκιμάστε ξανά.") from None
            return
        owner = user["id"]
        if path == "/api/camera" and method == "POST":
            self.send_json(201, app.camera_request(owner, self.json_body().get("course_id")))
            return
        if path == "/api/camera" and method == "GET":
            with app.database() as db:
                row = app.camera_row(db, owner)
            self.send_json(200, dict(row) if row else None)
            return
        camera = re.fullmatch(r"/api/camera/([0-9a-f]{32})(/image)?", path)
        if camera:
            key, image = camera.groups()
            with app.database() as db:
                row = app.camera_row(db, owner, key)
                if image and method == "GET" and row["filename"] and not row["note_id"]:
                    data = db.execute("SELECT image FROM camera_transfers WHERE id=? AND user_id=?", (key, owner)).fetchone()
                    if data and data[0]:
                        if row["mime"] == HEIC_MIME:
                            self.send_body(200, "image/jpeg", render_preview(data[0]))
                        else:
                            self.send_body(200, row["mime"], data[0])
                        return
                elif not image and method == "DELETE":
                    db.execute("DELETE FROM camera_transfers WHERE id=? AND user_id=? AND note_id IS NULL", (key, owner))
                    self.send_json(200, {})
                    return
                elif not image and method == "GET":
                    self.send_json(200, dict(row))
                    return
            if image and method == "POST":
                self.log_message("Camera upload started")
                try:
                    data = self.read_body(MAX_UPLOAD_BYTES)
                    result = app.camera_receive(owner, key, data)
                except TimeoutError:
                    self.log_error("Camera upload timed out while reading the request")
                    raise ApiError(408, "Η μεταφορά της φωτογραφίας καθυστέρησε. Δοκίμασε ξανά.") from None
                except (ApiError, AnalysisError) as error:
                    self.log_error("Camera upload rejected: %s", error)
                    raise
                except Exception as error:
                    self.log_error("Camera upload failed: %s", type(error).__name__)
                    raise
                self.send_json(200, result)
                return
            raise ApiError(404, "Η φωτογραφία δεν είναι διαθέσιμη.")
        if path == "/api/library" and method == "GET":
            self.send_json(200, app.library(owner))
            return
        if path == "/api/courses" and method == "POST":
            self.send_json(201, app.create_course(owner, self.json_body()))
            return
        if path == "/api/notes" and method == "POST":
            self.send_json(201, app.create_note(owner, self.json_body(MAX_UPLOAD_JSON_BYTES)))
            return

        course = re.fullmatch(r"/api/courses/([1-9][0-9]{0,18})", path)
        if course and method == "DELETE" and int(course[1]) <= MAX_SQLITE_INTEGER:
            app.delete_course(owner, int(course[1]), self.json_body())
            self.send_json(200, {})
            return

        match = NOTE_ROUTE.fullmatch(path)
        if match is None or int(match[1]) > MAX_SQLITE_INTEGER:
            raise ApiError(404, "Η διεύθυνση δεν βρέθηκε.")
        note_id, action = int(match[1]), match[2]
        if action is None and method == "GET":
            self.send_json(200, app.read_note(owner, note_id))
        elif action is None and method == "DELETE":
            app.delete_note(owner, note_id, self.json_body())
            self.send_json(200, {})
        elif action is None and method == "PATCH":
            self.send_json(200, app.patch_note(owner, note_id, self.json_body(MAX_PATCH_JSON_BYTES)))
        elif action == "page" and method == "POST":
            self.send_json(200, app.select_page(owner, note_id, self.json_body()))
        elif action == "images" and method == "POST":
            self.send_json(201, app.add_note_image(owner, note_id, self.json_body(MAX_UPLOAD_JSON_BYTES)))
        elif action == "live-text" and method in ("GET", "POST"):
            body = self.json_body(4 * 1024 * 1024) if method == "POST" else None
            self.send_json(200, app.live_text(owner, note_id, body))
        elif action == "chat" and method == "POST":
            self.send_json(200, app.chat(owner, note_id, self.json_body(256 * 1024)))
        elif action == "simple" and method == "POST":
            self.send_json(200, app.simple_reading(owner, note_id, self.json_body()))
        elif action in ("quiz", "grade") and method == "POST":
            self.send_json(200, app.quiz(owner, note_id, self.json_body(), grade=action == "grade"))
        elif action == "analyze" and method == "POST":
            self.send_json(200, app.analyze_note(owner, note_id, self.json_body()))
        elif action in ("original", "preview") and method == "GET":
            self.note_file(app, owner, note_id, action, query)
        else:
            raise ApiError(405, "Η μέθοδος δεν υποστηρίζεται για αυτή τη διεύθυνση.")

    def note_file(self, app, owner, note_id, action, query):
        try:
            params = parse_qs(query, keep_blank_values=True, max_num_fields=16)
        except ValueError:
            raise ApiError(400, "Μη έγκυρα στοιχεία αρχείου.") from None
        pages = params.get("page", ["1"])
        if len(pages) != 1 or not re.fullmatch(r"[1-9][0-9]{0,18}", pages[0]):
            raise ApiError(400, "Μη έγκυρη σελίδα.")
        page = int(pages[0])
        with app.database() as db:
            db.execute("BEGIN")
            source = app.note_source(db, owner, note_id, page)
        if action == "original":
            mode = "inline" if params.get("view") == ["1"] else "attachment"
            disposition = f"{mode}; filename*=UTF-8''{quote(source['filename'], safe='')}"
            self.send_body(200, source["mime"], source["data"], {"Content-Disposition": disposition})
            return

        use_board = params.get("straightened", [str(source["straightened"])])
        if use_board not in (["0"], ["1"]):
            raise ApiError(400, "Μη έγκυρη επιλογή προοπτικής.")
        corners = json.loads(source["corners"] or "[]") if use_board == ["1"] else None
        jpeg = render_preview(source["data"], page=source["render_page"], corners=corners)
        self.send_body(200, "image/jpeg", jpeg)

    def static(self, path):
        relative = "index.html" if path in ("/", "/camera") else unquote(path).lstrip("/")
        if "\x00" in relative:
            raise ApiError(404, "Η διεύθυνση δεν βρέθηκε.")
        public_dir = self.server.app.public_dir
        asset = (public_dir / relative).resolve()
        if not asset.is_relative_to(public_dir) or asset in self.server.app.db_files or not asset.is_file():
            raise ApiError(404, "Η διεύθυνση δεν βρέθηκε.")
        mime = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
        if mime.startswith("text/") or mime == "application/javascript":
            mime += "; charset=utf-8"
        self.send_body(200, mime, asset.read_bytes())

    def session_cookie(self, value):
        max_age = SESSION_SECONDS if value else 0
        secure = "; Secure" if self.headers.get("Host", "").lower() == self.server.public_host else ""
        return f"{COOKIE_NAME}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}"

    def session_details(self, user):
        return {
            "user": user,
            "cameraUrl": (self.server.public_origin + "/camera" if self.server.public_origin else
                          getattr(self.server, "direct_camera_url", None)),
            "configured": configured(),
            "aiProvider": ai_provider(),
            "greekSpeech": self.server.app.greek_speech is not None,
        }

    def send_json(self, status, value, cookie=None):
        headers = {"Set-Cookie": cookie} if cookie is not None else {}
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_body(status, "application/json; charset=utf-8", body, headers)

    def send_body(self, status, mime, body, headers=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "same-origin")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return


class LocalServer(ThreadingHTTPServer):
    def __init__(self, app, port, public_host=None, bind_ip="127.0.0.1"):
        self.next_camera_cleanup = 0
        self.public_host = public_host
        self.public_origin = f"https://{public_host}" if public_host else None
        self.app = app
        super().__init__((bind_ip, port), Handler)
        bound_port = self.server_address[1]
        self.direct_camera_url = f"http://{bind_ip}:{bound_port}/camera" if bind_ip != "127.0.0.1" else None
        self.allowed_hosts = {f"{bind_ip}:{bound_port}"}
        if bind_ip == "127.0.0.1":
            self.allowed_hosts.add(f"localhost:{bound_port}")
        if public_host:
            self.allowed_hosts.add(public_host)
        if bound_port == 80:
            self.allowed_hosts.add(bind_ip)
            if bind_ip == "127.0.0.1":
                self.allowed_hosts.add("localhost")

    def service_actions(self):
        if time.monotonic() >= self.next_camera_cleanup:
            self.next_camera_cleanup = time.monotonic() + 60
            with self.app.database() as db:
                db.execute("DELETE FROM camera_transfers WHERE expires<=?", (int(time.time()),))


def load_ai_settings(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        name = name.strip()
        if separator and name in {"OPENAI_API_KEY", "OPENAI_MODEL", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_QUIZ_MODEL"}:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            os.environ.setdefault(name, value)


def main():
    parser = argparse.ArgumentParser(description="Τοπική εφαρμογή για τις σημειώσεις Ekpathon.")
    parser.add_argument("--port", type=int, default=8000, help="Θύρα HTTP (προεπιλογή 8000).")
    data_dir = ROOT / "data"
    if getattr(sys, "frozen", False):
        data_dir = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "noima"
    parser.add_argument("--data-dir", type=Path, default=data_dir, help="Κατάλογος δεδομένων.")
    key_options = parser.add_mutually_exclusive_group()
    key_options.add_argument("--ask-gemini-key", action="store_true", help="Κρυφή εισαγωγή κλειδιού Gemini στο τερματικό.")
    key_options.add_argument("--ask-openai-key", action="store_true", help="Εισαγωγή κλειδιού OpenAI στο τερματικό χωρίς εμφάνιση.")
    network = parser.add_mutually_exclusive_group()
    network.add_argument("--tailscale-ip", type=ipaddress.IPv4Address, help="Ιδιωτική IPv4 Tailscale του laptop για απευθείας HTTP.")
    network.add_argument("--tailscale-host", help="Πλήρες HTTPS hostname του Tailscale Serve (*.ts.net).")
    args = parser.parse_args()
    if args.tailscale_ip and args.tailscale_ip not in ipaddress.IPv4Network("100.64.0.0/10"):
        parser.error("Χρειάζεται η IPv4 που επιστρέφει το tailscale ip -4.")
    if args.tailscale_host and not re.fullmatch(r"(?:[a-z0-9-]+\.)+ts\.net", args.tailscale_host):
        parser.error("Χρειάζεται το πλήρες hostname του laptop σε πεζά, χωρίς https:// ή θύρα.")
    settings_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
    load_ai_settings(settings_dir / ".env")
    if args.ask_openai_key or args.ask_gemini_key:
        provider = "Gemini" if args.ask_gemini_key else "OpenAI"
        key = getpass.getpass(f"{provider} API key: ").strip()
        if not key:
            parser.error("Το κλειδί είναι κενό.")
        os.environ[f"{provider.upper()}_API_KEY"] = key
        if args.ask_openai_key:
            os.environ.pop("GEMINI_API_KEY", None)
        else:
            os.environ.pop("OPENAI_API_KEY", None)
    if not 0 <= args.port <= 65535:
        parser.error("Η θύρα πρέπει να είναι μεταξύ 0 και 65535.")
    app = Application(args.data_dir)
    bind_ip = str(args.tailscale_ip or "127.0.0.1")
    with LocalServer(app, args.port, args.tailscale_host, bind_ip) as server:
        log_path = app.data_dir / "gemini.log"
        handler = RotatingFileHandler(log_path, maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        GEMINI_LOG.setLevel(logging.INFO)
        GEMINI_LOG.addHandler(handler)
        print(f"Gemini logs · {log_path}", flush=True)
        print(f"Ekpathon · http://{bind_ip}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            GEMINI_LOG.removeHandler(handler)
            handler.close()


if __name__ == "__main__":
    main()
