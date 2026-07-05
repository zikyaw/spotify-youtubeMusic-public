"""SQLite スキーマとアクセスヘルパー。"""
import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT '',
    spotify_playlist_id TEXT NOT NULL,
    youtube_playlist_id TEXT NOT NULL,
    UNIQUE(spotify_playlist_id, youtube_playlist_id)
);

-- 同期済みの曲: 両サービスでの ID 対応とマッチング情報
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair_id INTEGER NOT NULL REFERENCES pairs(id) ON DELETE CASCADE,
    spotify_track_id TEXT NOT NULL,
    youtube_video_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    match_score REAL,
    created_at TEXT NOT NULL,
    UNIQUE(pair_id, spotify_track_id),
    UNIQUE(pair_id, youtube_video_id)
);

-- 前回ポーリング時の各プレイリストの内容(差分検出の基準)
CREATE TABLE IF NOT EXISTS snapshots (
    pair_id INTEGER NOT NULL REFERENCES pairs(id) ON DELETE CASCADE,
    service TEXT NOT NULL CHECK(service IN ('spotify', 'youtube')),
    track_id TEXT NOT NULL,
    PRIMARY KEY(pair_id, service, track_id)
);

-- 削除記録。削除同期の監査と誤復活防止の手がかり
CREATE TABLE IF NOT EXISTS tombstones (
    pair_id INTEGER NOT NULL,
    service TEXT NOT NULL,
    track_id TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY(pair_id, service, track_id)
);

-- マッチング閾値未満で保留になった曲
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pair_id INTEGER NOT NULL REFERENCES pairs(id) ON DELETE CASCADE,
    source_service TEXT NOT NULL,
    source_track_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER,
    best_candidate_id TEXT,
    best_candidate_title TEXT,
    best_score REAL,
    created_at TEXT NOT NULL,
    UNIQUE(pair_id, source_service, source_track_id)
);
"""


def now_utc():
    return datetime.now(timezone.utc).isoformat()


def connect(db_path):
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


# --- pairs ---

def add_pair(conn, spotify_playlist_id, youtube_playlist_id, name=""):
    cur = conn.execute(
        "INSERT INTO pairs (name, spotify_playlist_id, youtube_playlist_id) VALUES (?, ?, ?)",
        (name, spotify_playlist_id, youtube_playlist_id),
    )
    conn.commit()
    return cur.lastrowid


def list_pairs(conn):
    return conn.execute("SELECT * FROM pairs ORDER BY id").fetchall()


def remove_pair(conn, pair_id):
    conn.execute("DELETE FROM pairs WHERE id = ?", (pair_id,))
    conn.commit()


# --- snapshots ---

def get_snapshot(conn, pair_id, service):
    rows = conn.execute(
        "SELECT track_id FROM snapshots WHERE pair_id = ? AND service = ?",
        (pair_id, service),
    ).fetchall()
    return {r["track_id"] for r in rows}


def save_snapshot(conn, pair_id, service, track_ids):
    conn.execute(
        "DELETE FROM snapshots WHERE pair_id = ? AND service = ?", (pair_id, service)
    )
    conn.executemany(
        "INSERT INTO snapshots (pair_id, service, track_id) VALUES (?, ?, ?)",
        [(pair_id, service, t) for t in track_ids],
    )


# --- links ---

def add_link(conn, pair_id, spotify_track_id, youtube_video_id, title, artist, score):
    conn.execute(
        """INSERT OR REPLACE INTO links
           (pair_id, spotify_track_id, youtube_video_id, title, artist, match_score, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (pair_id, spotify_track_id, youtube_video_id, title, artist, score, now_utc()),
    )


def find_link_by_spotify(conn, pair_id, spotify_track_id):
    return conn.execute(
        "SELECT * FROM links WHERE pair_id = ? AND spotify_track_id = ?",
        (pair_id, spotify_track_id),
    ).fetchone()


def find_link_by_youtube(conn, pair_id, youtube_video_id):
    return conn.execute(
        "SELECT * FROM links WHERE pair_id = ? AND youtube_video_id = ?",
        (pair_id, youtube_video_id),
    ).fetchone()


def remove_link(conn, link_id):
    conn.execute("DELETE FROM links WHERE id = ?", (link_id,))


def add_tombstone(conn, pair_id, service, track_id):
    conn.execute(
        "INSERT OR REPLACE INTO tombstones (pair_id, service, track_id, deleted_at) VALUES (?, ?, ?, ?)",
        (pair_id, service, track_id, now_utc()),
    )


# --- pending ---

def add_pending(conn, pair_id, source_service, track, best_candidate=None, best_score=None):
    conn.execute(
        """INSERT OR REPLACE INTO pending
           (pair_id, source_service, source_track_id, title, artist, duration_ms,
            best_candidate_id, best_candidate_title, best_score, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            pair_id,
            source_service,
            track.id,
            track.title,
            track.artist_str,
            track.duration_ms,
            best_candidate.id if best_candidate else None,
            best_candidate.title if best_candidate else None,
            best_score,
            now_utc(),
        ),
    )


def remove_pending(conn, pair_id, source_service, source_track_id):
    conn.execute(
        "DELETE FROM pending WHERE pair_id = ? AND source_service = ? AND source_track_id = ?",
        (pair_id, source_service, source_track_id),
    )


def list_pending(conn):
    return conn.execute("SELECT * FROM pending ORDER BY created_at").fetchall()
