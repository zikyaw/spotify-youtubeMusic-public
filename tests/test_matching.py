import unittest

from sync_worker.matching import (
    extract_variant_tags,
    find_best_match,
    normalize_title,
    score_candidate,
)
from sync_worker.models import Track


def t(id, title, artists, dur_s):
    return Track(id=id, title=title, artists=artists, duration_ms=dur_s * 1000)


class TestNormalize(unittest.TestCase):
    def test_strips_feat_and_brackets(self):
        self.assertEqual(
            normalize_title("Song Name (feat. Someone) [Official Video]"),
            "song name",
        )

    def test_strips_dash_suffix(self):
        self.assertEqual(normalize_title("Song Name - 2011 Remaster"), "song name")

    def test_variant_tags(self):
        self.assertEqual(extract_variant_tags("Song (Live at Budokan)"), {"live"})
        self.assertEqual(extract_variant_tags("Song - Remastered 2011"), {"remaster"})
        self.assertEqual(extract_variant_tags("Song"), set())
        # "alive" のような部分文字列は live 扱いしない
        self.assertEqual(extract_variant_tags("Stayin' Alive"), set())


class TestScoring(unittest.TestCase):
    def test_exact_match_accepted(self):
        src = t("a", "夜に駆ける", ["YOASOBI"], 261)
        cand = t("b", "夜に駆ける", ["YOASOBI"], 262)
        accepted, best, score = find_best_match(src, [cand])
        self.assertIsNotNone(accepted)
        self.assertGreaterEqual(score, 0.9)

    def test_live_version_rejected(self):
        src = t("a", "Song Name", ["Artist"], 240)
        live = t("b", "Song Name (Live)", ["Artist"], 241)
        self.assertEqual(score_candidate(src, live), 0.0)

    def test_cover_rejected(self):
        src = t("a", "Song Name", ["Artist"], 240)
        cover = t("b", "Song Name (Cover)", ["Somebody Else"], 240)
        self.assertEqual(score_candidate(src, cover), 0.0)

    def test_duration_mismatch_rejected(self):
        src = t("a", "Song Name", ["Artist"], 240)
        long = t("b", "Song Name", ["Artist"], 250)  # 10秒差
        self.assertEqual(score_candidate(src, long), 0.0)

    def test_missing_duration_rejected(self):
        src = t("a", "Song Name", ["Artist"], 240)
        nodur = Track(id="b", title="Song Name", artists=["Artist"], duration_ms=None)
        self.assertEqual(score_candidate(src, nodur), 0.0)

    def test_different_song_below_threshold(self):
        src = t("a", "Song Name", ["Artist"], 240)
        other = t("b", "Completely Different", ["Whoever"], 241)
        accepted, best, score = find_best_match(src, [other])
        self.assertIsNone(accepted)

    def test_topic_channel_artist_matches(self):
        src = t("a", "アイドル", ["YOASOBI"], 213)
        cand = t("b", "アイドル", ["YOASOBI - Topic"], 213)
        accepted, _, score = find_best_match(src, [cand])
        self.assertIsNotNone(accepted)

    def test_best_candidate_recorded_even_when_rejected(self):
        src = t("a", "Song Name", ["Artist"], 240)
        near = t("b", "Song Nam", ["Artiste X"], 243)
        accepted, best, score = find_best_match(src, [near], threshold=0.99)
        self.assertIsNone(accepted)
        self.assertIsNotNone(best)
        self.assertGreater(score, 0.0)


if __name__ == "__main__":
    unittest.main()
