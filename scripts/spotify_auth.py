"""Spotify のリフレッシュトークンを取得するワンショットスクリプト(ローカルで実行)。

前提:
1. https://developer.spotify.com/dashboard でアプリを作成(Premium アカウント必須)
2. Redirect URI に http://127.0.0.1:8888/callback を登録
3. 実行: SPOTIFY_CLIENT_ID=xxx SPOTIFY_CLIENT_SECRET=yyy python scripts/spotify_auth.py

ブラウザが開くので Spotify アカウントで認可すると、リフレッシュトークンが表示される。
それを GitHub Actions Secrets の SPOTIFY_REFRESH_TOKEN に設定する。
"""
import base64
import http.server
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser

import requests

CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-read-private playlist-modify-private playlist-modify-public"

if not CLIENT_ID or not CLIENT_SECRET:
    print("SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET を環境変数で指定してください", file=sys.stderr)
    sys.exit(1)

state = secrets.token_urlsafe(16)
auth_code = {}
done = threading.Event()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if query.get("state", [""])[0] != state:
            self.send_response(400)
            self.end_headers()
            return
        auth_code["code"] = query.get("code", [""])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("認可完了。このタブは閉じてください。".encode("utf-8"))
        done.set()

    def log_message(self, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 8888), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()

auth_url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(
    {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
    }
)
print("ブラウザで認可してください:", auth_url)
webbrowser.open(auth_url)
done.wait(timeout=300)
server.shutdown()

if not auth_code.get("code"):
    print("認可コードを取得できませんでした", file=sys.stderr)
    sys.exit(1)

resp = requests.post(
    "https://accounts.spotify.com/api/token",
    data={
        "grant_type": "authorization_code",
        "code": auth_code["code"],
        "redirect_uri": REDIRECT_URI,
    },
    headers={
        "Authorization": "Basic "
        + base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    },
    timeout=30,
)
resp.raise_for_status()
data = resp.json()
print()
print("SPOTIFY_REFRESH_TOKEN=" + data["refresh_token"])
