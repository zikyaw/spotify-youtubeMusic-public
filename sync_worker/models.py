"""サービス横断で使う共通トラック表現。"""
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Track:
    """1曲のメタデータ。id は Spotify track ID または YouTube video ID。"""
    id: str
    title: str
    artists: List[str] = field(default_factory=list)
    duration_ms: Optional[int] = None
    # YouTube 側でのみ使用: 削除に必要な playlistItem ID
    playlist_item_id: Optional[str] = None

    @property
    def artist_str(self):
        return ", ".join(self.artists)
