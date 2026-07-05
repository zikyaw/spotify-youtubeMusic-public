"""厳格マッチング: タイトル正規化 + アーティスト + duration によるスコアリング。

方針(ブリーフィング合意事項):
- カバー版・ライブ版・リマスター違いは弾く(バリアントタグの完全一致を必須とする)
- duration 差が許容値を超える候補はスコアに関わらず不採用
- 閾値未満は自動追加せず pending へ
"""
import re
import unicodedata
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

from .models import Track

# タイトル中に現れたら「バリアント」とみなすキーワード。
# 両者のタグ集合が一致しない場合(片方だけ live 等)はハード不一致。
VARIANT_KEYWORDS = {
    "live": ["live", "ライブ", "ライヴ"],
    "remix": ["remix", "リミックス"],
    "cover": ["cover", "カバー", "歌ってみた"],
    "acoustic": ["acoustic", "アコースティック", "unplugged"],
    "instrumental": ["instrumental", "インスト", "karaoke", "カラオケ", "off vocal"],
    "remaster": ["remaster", "remastered", "リマスター"],
    "demo": ["demo", "デモ"],
    "sped up": ["sped up", "speed up", "slowed"],
}

_FEAT_RE = re.compile(r"[\(\[]?\s*(feat\.?|ft\.?|featuring|with)\s+[^\)\]]*[\)\]]?", re.IGNORECASE)
_BRACKET_RE = re.compile(r"[\(\[\{（【]([^\)\]\}）】]*)[\)\]\}）】]")
_MV_RE = re.compile(
    r"(official\s*(music\s*)?video|official\s*audio|lyric\s*video|music\s*video|mv|full\s*ver\.?|4k|hd)",
    re.IGNORECASE,
)


def _nfkc_lower(s):
    return unicodedata.normalize("NFKC", s or "").lower().strip()


def extract_variant_tags(title):
    """タイトルからバリアントタグ集合を抽出する。"""
    t = _nfkc_lower(title)
    tags = set()
    for tag, keywords in VARIANT_KEYWORDS.items():
        for kw in keywords:
            if re.search(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])", t):
                tags.add(tag)
                break
    return tags


def normalize_title(title):
    """比較用のベースタイトル。括弧書き・feat 句・MV 表記・ハイフン以降の付記を除去。"""
    t = _nfkc_lower(title)
    t = _FEAT_RE.sub(" ", t)
    t = _BRACKET_RE.sub(" ", t)
    t = _MV_RE.sub(" ", t)
    # "Song - Live at Budokan" / "Song - 2011 Remaster" のような " - " 付記を除去。
    # ただし先頭要素は残す("A - B" 形式で B が付記でないケースは
    # アーティスト・duration のスコアで吸収する)
    parts = re.split(r"\s+[-–—/|]\s+", t)
    if len(parts) > 1:
        t = parts[0]
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def normalize_artist(name):
    n = _nfkc_lower(name)
    # YouTube のトピックチャンネル表記を除去
    n = re.sub(r"\s*-\s*topic$", "", n)
    n = re.sub(r"\s*(official|オフィシャル)\s*(channel)?$", "", n)
    n = re.sub(r"[^\w\s]", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n


def _similarity(a, b):
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def artist_similarity(source_artists, cand_artists):
    """アーティスト名リスト同士の最良ペア類似度。部分一致(包含)も許容する。"""
    src = [normalize_artist(a) for a in source_artists if a]
    dst = [normalize_artist(a) for a in cand_artists if a]
    if not src or not dst:
        return 0.0
    best = 0.0
    for s in src:
        for d in dst:
            if s and d and (s in d or d in s):
                sim = 1.0
            else:
                sim = _similarity(s, d)
            best = max(best, sim)
    return best


def score_candidate(source, candidate, duration_tolerance_ms=3000):
    """候補のスコア(0.0〜1.0)を返す。ハード条件を満たさない場合は 0.0。

    ハード条件:
    - duration が両方存在し、差が許容値以内であること
    - バリアントタグ集合が一致すること(live/cover/remaster 等の食い違いを弾く)
    """
    if source.duration_ms is None or candidate.duration_ms is None:
        return 0.0
    dur_diff = abs(source.duration_ms - candidate.duration_ms)
    if dur_diff > duration_tolerance_ms:
        return 0.0

    if extract_variant_tags(source.title) != extract_variant_tags(candidate.title):
        return 0.0

    title_sim = _similarity(normalize_title(source.title), normalize_title(candidate.title))
    art_sim = artist_similarity(source.artists, candidate.artists)
    dur_score = 1.0 - (dur_diff / duration_tolerance_ms)

    return 0.55 * title_sim + 0.30 * art_sim + 0.15 * dur_score


def find_best_match(source, candidates, threshold=0.80, duration_tolerance_ms=3000):
    """(採用候補 or None, 最良候補 or None, 最良スコア) を返す。

    採用候補は threshold 以上のときのみ。最良候補は pending 記録用。
    """
    best = None  # type: Optional[Track]
    best_score = 0.0
    for cand in candidates:
        s = score_candidate(source, cand, duration_tolerance_ms)
        if s > best_score:
            best, best_score = cand, s
    if best is not None and best_score >= threshold:
        return best, best, best_score
    return None, best, best_score


def build_search_query(track):
    """検索クエリ文字列(タイトル + 主アーティスト)。"""
    artist = track.artists[0] if track.artists else ""
    return f"{track.title} {artist}".strip()
