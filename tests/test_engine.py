"""エンジンの結合テスト。フェイククライアントで API を模倣する。"""
import unittest

from sync_worker import db
from sync_worker.engine import sync_pair
from sync_worker.models import Track


def sp_track(id, title="Song", artists=None, dur_s=240):
    return Track(id=id, title=title, artists=artists or ["Artist"], duration_ms=dur_s * 1000)


def yt_track(id, title="Song", artists=None, dur_s=240):
    return Track(
        id=id, title=title, artists=artists or ["Artist"],
        duration_ms=dur_s * 1000, playlist_item_id=f"pli_{id}",
    )


class FakeSpotify:
    def __init__(self, tracks=None, search_catalog=None):
        self.playlist = {t.id: t for t in (tracks or [])}
        self.search_catalog = search_catalog or []

    def get_playlist_items(self, playlist_id):
        return list(self.playlist.values())

    def add_tracks(self, playlist_id, track_ids):
        for tid in track_ids:
            found = next((c for c in self.search_catalog if c.id == tid), None)
            self.playlist[tid] = found or sp_track(tid)

    def remove_tracks(self, playlist_id, track_ids):
        for tid in track_ids:
            self.playlist.pop(tid, None)

    def search_tracks(self, query, limit=10):
        return list(self.search_catalog)


class FakeYouTube:
    def __init__(self, tracks=None):
        self.playlist = {t.id: t for t in (tracks or [])}

    def get_playlist_items(self, playlist_id):
        return list(self.playlist.values())

    def add_video(self, playlist_id, video_id):
        self.playlist[video_id] = yt_track(video_id)

    def remove_playlist_item(self, playlist_item_id):
        vid = playlist_item_id.replace("pli_", "")
        self.playlist.pop(vid, None)


class FakeYTSearch:
    def __init__(self, catalog=None):
        self.catalog = catalog or []

    def search_songs(self, query, limit=10):
        return list(self.catalog)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.pair_id = db.add_pair(self.conn, "SP_PL", "YT_PL", "test")
        self.pair = db.list_pairs(self.conn)[0]

    def run_sync(self, sp, yt, yts):
        return sync_pair(self.conn, self.pair, sp, yt, yts)

    def test_spotify_add_propagates_to_youtube(self):
        sp = FakeSpotify([sp_track("s1", "Great Song", ["Artist A"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        stats = self.run_sync(sp, yt, yts)
        self.assertEqual(stats.added_to_youtube, 1)
        self.assertIn("v1", yt.playlist)
        link = db.find_link_by_spotify(self.conn, self.pair_id, "s1")
        self.assertEqual(link["youtube_video_id"], "v1")

    def test_youtube_add_propagates_to_spotify(self):
        cand = sp_track("s1", "Great Song", ["Artist A"])
        sp = FakeSpotify([], search_catalog=[cand])
        yt = FakeYouTube([yt_track("v1", "Great Song", ["Artist A"])])
        stats = self.run_sync(sp, yt, FakeYTSearch())
        self.assertEqual(stats.added_to_spotify, 1)
        self.assertIn("s1", sp.playlist)

    def test_no_echo_loop(self):
        """ワーカーの書き込みが次回ポーリングで再検出されないこと。"""
        sp = FakeSpotify([sp_track("s1", "Great Song", ["Artist A"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        self.run_sync(sp, yt, yts)
        # 2回目: 変更なしなので何も起きないはず
        stats2 = self.run_sync(sp, yt, yts)
        self.assertEqual(stats2.added_to_spotify, 0)
        self.assertEqual(stats2.added_to_youtube, 0)
        self.assertEqual(stats2.removed_from_spotify, 0)
        self.assertEqual(stats2.removed_from_youtube, 0)

    def test_delete_propagates_and_does_not_resurrect(self):
        sp = FakeSpotify([sp_track("s1", "Great Song", ["Artist A"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        self.run_sync(sp, yt, yts)  # s1 → v1 が同期される

        del sp.playlist["s1"]  # Spotify 側でユーザーが削除
        stats = self.run_sync(sp, yt, yts)
        self.assertEqual(stats.removed_from_youtube, 1)
        self.assertNotIn("v1", yt.playlist)

        # さらに次周期: YT に無い v1 が「削除済み」であり Spotify へ復活しないこと
        stats3 = self.run_sync(sp, yt, yts)
        self.assertEqual(stats3.added_to_spotify, 0)
        self.assertNotIn("s1", sp.playlist)

    def test_youtube_delete_propagates(self):
        sp = FakeSpotify([sp_track("s1", "Great Song", ["Artist A"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        self.run_sync(sp, yt, yts)

        del yt.playlist["v1"]  # YT 側でユーザーが削除
        stats = self.run_sync(sp, yt, yts)
        self.assertEqual(stats.removed_from_spotify, 1)
        self.assertNotIn("s1", sp.playlist)

    def test_unmatched_goes_to_pending(self):
        sp = FakeSpotify([sp_track("s1", "Obscure Song", ["Unknown"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([])  # 検索結果なし
        stats = self.run_sync(sp, yt, yts)
        self.assertEqual(stats.pending, 1)
        self.assertEqual(len(db.list_pending(self.conn)), 1)
        # 次周期で再処理されない(スナップショットに含まれる)
        stats2 = self.run_sync(sp, yt, yts)
        self.assertEqual(stats2.pending, 0)

    def test_pending_cleared_when_source_deleted(self):
        sp = FakeSpotify([sp_track("s1", "Obscure Song", ["Unknown"])])
        yt = FakeYouTube([])
        yts = FakeYTSearch([])
        self.run_sync(sp, yt, yts)
        del sp.playlist["s1"]
        self.run_sync(sp, yt, yts)
        self.assertEqual(len(db.list_pending(self.conn)), 0)

    def test_idempotent_after_partial_failure(self):
        """YT への追加後・スナップショット保存前にクラッシュした状況を再現。
        再実行しても二重追加されないこと。"""
        sp = FakeSpotify([sp_track("s1", "Great Song", ["Artist A"])])
        yt = FakeYouTube([yt_track("v1", "Great Song", ["Artist A"])])  # 追加自体は済んでいる
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        # スナップショット・リンクは無い(コミット前にクラッシュした想定)
        stats = self.run_sync(sp, yt, yts)
        # 両側とも「追加」として検出されるが、実書き込みは発生しない
        self.assertEqual(len(yt.playlist), 1)
        self.assertEqual(len(sp.playlist), 1)
        link = db.find_link_by_spotify(self.conn, self.pair_id, "s1")
        self.assertIsNotNone(link)

    def test_both_sides_added_same_song_links_without_duplicate(self):
        """両ユーザーが同じ曲を手動で追加した場合、重複追加せずリンクだけ張る。"""
        sp = FakeSpotify(
            [sp_track("s1", "Great Song", ["Artist A"])],
            search_catalog=[sp_track("s1", "Great Song", ["Artist A"])],
        )
        yt = FakeYouTube([yt_track("v1", "Great Song", ["Artist A"])])
        yts = FakeYTSearch([yt_track("v1", "Great Song", ["Artist A"])])
        self.run_sync(sp, yt, yts)
        self.assertEqual(len(sp.playlist), 1)
        self.assertEqual(len(yt.playlist), 1)


if __name__ == "__main__":
    unittest.main()
