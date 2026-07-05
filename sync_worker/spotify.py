"""Spotify Web API の薄いクライアント(2026年2月移行後のエンドポイントに準拠)。

- /playlists/{id}/tracks は廃止 → /playlists/{id}/items を使用
- DELETE のボディは "tracks" → "items"
- search の limit 上限は 10(デフォルト 5)
- track オブジェクトから available_markets / external_ids / popularity 等は削除済み
参照: https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide
"""
import time
from typing import List

import requests

from .models import Track

API_BASE = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"

SEARCH_LIMIT_MAX = 10


class SpotifyClient:
    def __init__(self, client_id, client_secret, refresh_token):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self._access_token = None
        self._token_expires_at = 0.0

    # --- auth ---

    def _get_access_token(self):
        if self._access_token and time.time() < self._token_expires_at - 60:
            return self._access_token
        resp = requests.post(
            TOKEN_URL,
            data={"grant_type": "refresh_token", "refresh_token": self.refresh_token},
            auth=(self.client_id, self.client_secret),
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        self._access_token = data["access_token"]
        self._token_expires_at = time.time() + data.get("expires_in", 3600)
        return self._access_token

    def _request(self, method, path, **kwargs):
        url = API_BASE + path if path.startswith("/") else path
        for attempt in range(5):
            headers = {"Authorization": f"Bearer {self._get_access_token()}"}
            resp = requests.request(method, url, headers=headers, timeout=30, **kwargs)
            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", "5"))
                time.sleep(min(retry_after, 60))
                continue
            if resp.status_code == 401:
                self._access_token = None  # 失効 → 再取得してリトライ
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp

    # --- playlists ---

    def get_playlist_items(self, playlist_id) -> List[Track]:
        tracks = []
        params = {
            "limit": 50,
            "offset": 0,
            # 移行後のレスポンスキーが item / track のどちらでも取れるよう両方要求する
            "fields": "items(item(id,name,duration_ms,type,artists(name)),track(id,name,duration_ms,type,artists(name))),next",
        }
        while True:
            resp = self._request("GET", f"/playlists/{playlist_id}/items", params=params)
            data = resp.json()
            items = data.get("items", [])
            for entry in items:
                # 移行後は "track" キーではなく "item" の可能性があるため両対応
                t = entry.get("item") or entry.get("track")
                if not t or t.get("type") not in (None, "track") or not t.get("id"):
                    continue  # episode / ローカルファイル等はスキップ
                tracks.append(
                    Track(
                        id=t["id"],
                        title=t.get("name", ""),
                        artists=[a.get("name", "") for a in t.get("artists", [])],
                        duration_ms=t.get("duration_ms"),
                    )
                )
            if not data.get("next") or not items:
                break
            params["offset"] += 50
        return tracks

    def add_tracks(self, playlist_id, track_ids):
        for i in range(0, len(track_ids), 50):
            chunk = track_ids[i : i + 50]
            self._request(
                "POST",
                f"/playlists/{playlist_id}/items",
                json={"uris": [f"spotify:track:{t}" for t in chunk]},
            )

    def remove_tracks(self, playlist_id, track_ids):
        for i in range(0, len(track_ids), 50):
            chunk = track_ids[i : i + 50]
            self._request(
                "DELETE",
                f"/playlists/{playlist_id}/items",
                json={"items": [{"uri": f"spotify:track:{t}"} for t in chunk]},
            )

    # --- search ---

    def search_tracks(self, query, limit=SEARCH_LIMIT_MAX) -> List[Track]:
        resp = self._request(
            "GET",
            "/search",
            params={"q": query, "type": "track", "limit": min(limit, SEARCH_LIMIT_MAX)},
        )
        data = resp.json()
        results = []
        for t in data.get("tracks", {}).get("items", []):
            if not t or not t.get("id"):
                continue
            results.append(
                Track(
                    id=t["id"],
                    title=t.get("name", ""),
                    artists=[a.get("name", "") for a in t.get("artists", [])],
                    duration_ms=t.get("duration_ms"),
                )
            )
        return results
