"""YouTube 側クライアント。

- プレイリスト CRUD: 公式 YouTube Data API v3(requests 直叩き)
  クォータ: playlistItems.list=1unit, insert=50unit, delete=50unit, videos.list=1unit
- 楽曲検索: ytmusicapi(未認証インスタンス。search.list の 100unit/回を回避し、
  曲名・アーティスト・duration 付きの結果を得る)
"""
import re
import time
from typing import Dict, List

import requests

from .models import Track

API_BASE = "https://www.googleapis.com/youtube/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"

_ISO8601_DURATION_RE = re.compile(
    r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?"
)


def parse_iso8601_duration_ms(value):
    m = _ISO8601_DURATION_RE.fullmatch(value or "")
    if not m:
        return None
    h, mi, s = (int(g) if g else 0 for g in m.groups())
    return (h * 3600 + mi * 60 + s) * 1000


def clean_channel_title(channel_title):
    """'Artist - Topic' → 'Artist'"""
    return re.sub(r"\s*-\s*Topic$", "", channel_title or "").strip()


class YouTubeClient:
    def __init__(self, client_id, client_secret, refresh_token):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self._access_token = None
        self._token_expires_at = 0.0

    def _get_access_token(self):
        if self._access_token and time.time() < self._token_expires_at - 60:
            return self._access_token
        resp = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        self._access_token = data["access_token"]
        self._token_expires_at = time.time() + data.get("expires_in", 3600)
        return self._access_token

    def _request(self, method, path, **kwargs):
        url = API_BASE + path
        for attempt in range(5):
            headers = {"Authorization": f"Bearer {self._get_access_token()}"}
            resp = requests.request(method, url, headers=headers, timeout=30, **kwargs)
            if resp.status_code in (429, 500, 503):
                time.sleep(2 ** attempt)
                continue
            if resp.status_code == 401:
                self._access_token = None
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp

    # --- playlist items ---

    def get_playlist_items(self, playlist_id) -> List[Track]:
        """プレイリスト内容を取得し、videos.list で duration を補完する。"""
        raw = []
        page_token = None
        while True:
            params = {
                "part": "snippet",
                "playlistId": playlist_id,
                "maxResults": 50,
            }
            if page_token:
                params["pageToken"] = page_token
            data = self._request("GET", "/playlistItems", params=params).json()
            for item in data.get("items", []):
                sn = item.get("snippet", {})
                video_id = sn.get("resourceId", {}).get("videoId")
                if not video_id:
                    continue
                # 削除済み・非公開動画はタイトルがプレースホルダになる
                if sn.get("title") in ("Deleted video", "Private video"):
                    continue
                raw.append(
                    Track(
                        id=video_id,
                        title=sn.get("title", ""),
                        artists=[clean_channel_title(sn.get("videoOwnerChannelTitle", ""))],
                        playlist_item_id=item.get("id"),
                    )
                )
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        durations = self.get_video_durations([t.id for t in raw])
        for t in raw:
            t.duration_ms = durations.get(t.id)
        return raw

    def get_video_durations(self, video_ids) -> Dict[str, int]:
        result = {}
        ids = list(dict.fromkeys(video_ids))
        for i in range(0, len(ids), 50):
            chunk = ids[i : i + 50]
            data = self._request(
                "GET",
                "/videos",
                params={"part": "contentDetails", "id": ",".join(chunk), "maxResults": 50},
            ).json()
            for v in data.get("items", []):
                ms = parse_iso8601_duration_ms(v.get("contentDetails", {}).get("duration"))
                if ms is not None:
                    result[v["id"]] = ms
        return result

    def add_video(self, playlist_id, video_id):
        self._request(
            "POST",
            "/playlistItems",
            params={"part": "snippet"},
            json={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        )

    def remove_playlist_item(self, playlist_item_id):
        self._request("DELETE", "/playlistItems", params={"id": playlist_item_id})


class YTMusicSearch:
    """ytmusicapi による楽曲検索(未認証で動作)。マッチング候補の取得専用。"""

    def __init__(self):
        self._yt = None

    @property
    def yt(self):
        if self._yt is None:
            from ytmusicapi import YTMusic

            self._yt = YTMusic()
        return self._yt

    def search_songs(self, query, limit=10) -> List[Track]:
        results = []
        try:
            hits = self.yt.search(query, filter="songs", limit=limit)
        except Exception:
            hits = []
        for h in hits:
            video_id = h.get("videoId")
            if not video_id:
                continue
            duration_s = h.get("duration_seconds")
            results.append(
                Track(
                    id=video_id,
                    title=h.get("title", ""),
                    artists=[a.get("name", "") for a in h.get("artists", []) if a.get("name")],
                    duration_ms=duration_s * 1000 if duration_s else None,
                )
            )
        return results
