"""同期エンジン本体。

設計上の要点:
- 差分検出: 各サービスの現在内容と前回スナップショットの差分(追加/削除)を取る
- エコーループ防止: このワーカー自身の書き込みを反映した「期待状態」を
  スナップショットとして保存する。次回ポーリングでは自分の書き込みが
  差分として検出されない
- 冪等性: 書き込み前に取得済みの現在内容(期待状態)への所属を確認する。
  途中失敗後の再実行で二重追加されない。DB コミットはペア処理の最後に1回
- 削除同期: スナップショットとの差分で「削除された」ことを確定できる
  (tombstone は監査記録として残す)
- 競合(同一周期内に片側で追加・他側で削除): 削除を先に処理する。
  追加はリンク未作成の曲なので削除処理と衝突しない
"""
import logging
from typing import Optional

from . import db
from .matching import build_search_query, find_best_match

logger = logging.getLogger("sync_worker")


class SyncStats:
    def __init__(self):
        self.added_to_spotify = 0
        self.added_to_youtube = 0
        self.removed_from_spotify = 0
        self.removed_from_youtube = 0
        self.pending = 0

    def __repr__(self):
        return (
            f"+SP:{self.added_to_spotify} +YT:{self.added_to_youtube} "
            f"-SP:{self.removed_from_spotify} -YT:{self.removed_from_youtube} "
            f"pending:{self.pending}"
        )


def sync_pair(conn, pair, spotify, youtube, yt_search, threshold=0.80, duration_tolerance_ms=3000):
    """1ペアを同期する。戻り値は SyncStats。"""
    pair_id = pair["id"]
    sp_playlist = pair["spotify_playlist_id"]
    yt_playlist = pair["youtube_playlist_id"]
    stats = SyncStats()

    sp_tracks = spotify.get_playlist_items(sp_playlist)
    yt_tracks = youtube.get_playlist_items(yt_playlist)
    sp_by_id = {t.id: t for t in sp_tracks}
    yt_by_id = {t.id: t for t in yt_tracks}
    sp_now = set(sp_by_id)
    yt_now = set(yt_by_id)

    sp_prev = db.get_snapshot(conn, pair_id, "spotify")
    yt_prev = db.get_snapshot(conn, pair_id, "youtube")

    sp_added = sp_now - sp_prev
    sp_removed = sp_prev - sp_now
    yt_added = yt_now - yt_prev
    yt_removed = yt_prev - yt_now

    # ワーカー自身の書き込みを反映していく「期待状態」。最後にスナップショットとして保存
    sp_expected = set(sp_now)
    yt_expected = set(yt_now)

    # --- 1. 削除の伝播(先に処理) ---

    for track_id in sorted(sp_removed):
        db.remove_pending(conn, pair_id, "spotify", track_id)
        link = db.find_link_by_spotify(conn, pair_id, track_id)
        if link is None:
            continue  # 保留のまま削除された等、対応曲なし
        video_id = link["youtube_video_id"]
        if video_id in yt_expected and video_id not in yt_added:
            item = yt_by_id.get(video_id)
            if item and item.playlist_item_id:
                logger.info("[pair %s] YT から削除: %s (%s)", pair_id, link["title"], video_id)
                youtube.remove_playlist_item(item.playlist_item_id)
                yt_expected.discard(video_id)
                stats.removed_from_youtube += 1
        db.add_tombstone(conn, pair_id, "spotify", track_id)
        db.remove_link(conn, link["id"])

    for video_id in sorted(yt_removed):
        db.remove_pending(conn, pair_id, "youtube", video_id)
        link = db.find_link_by_youtube(conn, pair_id, video_id)
        if link is None:
            continue
        track_id = link["spotify_track_id"]
        if track_id in sp_expected and track_id not in sp_added:
            logger.info("[pair %s] SP から削除: %s (%s)", pair_id, link["title"], track_id)
            spotify.remove_tracks(sp_playlist, [track_id])
            sp_expected.discard(track_id)
            stats.removed_from_spotify += 1
        db.add_tombstone(conn, pair_id, "youtube", video_id)
        db.remove_link(conn, link["id"])

    # --- 2. 追加の伝播 ---

    # Spotify → YouTube
    for track_id in sorted(sp_added):
        track = sp_by_id[track_id]
        existing = db.find_link_by_spotify(conn, pair_id, track_id)
        if existing is not None:
            # 途中失敗後の再実行、またはユーザーによる再追加
            video_id = existing["youtube_video_id"]
            if video_id not in yt_expected:
                youtube.add_video(yt_playlist, video_id)
                yt_expected.add(video_id)
                stats.added_to_youtube += 1
            continue
        candidates = yt_search.search_songs(build_search_query(track))
        accepted, best, score = find_best_match(
            track, candidates, threshold=threshold, duration_tolerance_ms=duration_tolerance_ms
        )
        if accepted is None:
            logger.info(
                "[pair %s] 保留(SP→YT): %s / %s (best=%.2f)",
                pair_id, track.title, track.artist_str, score,
            )
            db.add_pending(conn, pair_id, "spotify", track, best, score)
            stats.pending += 1
            continue
        if accepted.id not in yt_expected:
            logger.info(
                "[pair %s] YT へ追加: %s / %s → %s (score=%.2f)",
                pair_id, track.title, track.artist_str, accepted.id, score,
            )
            youtube.add_video(yt_playlist, accepted.id)
            yt_expected.add(accepted.id)
            stats.added_to_youtube += 1
        db.add_link(conn, pair_id, track_id, accepted.id, track.title, track.artist_str, score)
        db.remove_pending(conn, pair_id, "spotify", track_id)

    # YouTube → Spotify
    for video_id in sorted(yt_added):
        track = yt_by_id[video_id]
        existing = db.find_link_by_youtube(conn, pair_id, video_id)
        if existing is not None:
            spotify_track_id = existing["spotify_track_id"]
            if spotify_track_id not in sp_expected:
                spotify.add_tracks(sp_playlist, [spotify_track_id])
                sp_expected.add(spotify_track_id)
                stats.added_to_spotify += 1
            continue
        candidates = spotify.search_tracks(build_search_query(track))
        accepted, best, score = find_best_match(
            track, candidates, threshold=threshold, duration_tolerance_ms=duration_tolerance_ms
        )
        if accepted is None:
            logger.info(
                "[pair %s] 保留(YT→SP): %s / %s (best=%.2f)",
                pair_id, track.title, track.artist_str, score,
            )
            db.add_pending(conn, pair_id, "youtube", track, best, score)
            stats.pending += 1
            continue
        if accepted.id not in sp_expected:
            logger.info(
                "[pair %s] SP へ追加: %s / %s → %s (score=%.2f)",
                pair_id, track.title, track.artist_str, accepted.id, score,
            )
            spotify.add_tracks(sp_playlist, [accepted.id])
            sp_expected.add(accepted.id)
            stats.added_to_spotify += 1
        db.add_link(conn, pair_id, accepted.id, video_id, track.title, track.artist_str, score)
        db.remove_pending(conn, pair_id, "youtube", video_id)

    # --- 3. スナップショット更新(自身の書き込み込みの期待状態を保存) ---
    db.save_snapshot(conn, pair_id, "spotify", sp_expected)
    db.save_snapshot(conn, pair_id, "youtube", yt_expected)
    conn.commit()

    logger.info("[pair %s] 完了: %r", pair_id, stats)
    return stats


def sync_all(conn, spotify, youtube, yt_search, threshold=0.80, duration_tolerance_ms=3000):
    """全ペアを同期する。1ペアの失敗は他ペアに波及させない。"""
    results = {}
    for pair in db.list_pairs(conn):
        try:
            results[pair["id"]] = sync_pair(
                conn, pair, spotify, youtube, yt_search,
                threshold=threshold, duration_tolerance_ms=duration_tolerance_ms,
            )
        except Exception:
            conn.rollback()
            logger.exception("[pair %s] 同期失敗(次回に持ち越し)", pair["id"])
    return results
