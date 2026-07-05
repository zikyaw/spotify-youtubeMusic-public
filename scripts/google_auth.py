"""Google (YouTube Data API) のリフレッシュトークンを取得するワンショットスクリプト。

前提(友人の Google アカウントで実施):
1. https://console.cloud.google.com でプロジェクト作成、YouTube Data API v3 を有効化
2. OAuth 同意画面を作成し「本番環境に公開」する
   ※「テスト」ステータスのままだとリフレッシュトークンが7日で失効する
3. OAuth クライアント ID(種類: デスクトップアプリ)を作成
4. 実行: GOOGLE_CLIENT_ID=xxx GOOGLE_CLIENT_SECRET=yyy python scripts/google_auth.py

ブラウザが開くので友人の Google アカウントで認可すると、リフレッシュトークンが表示される。
それを GitHub Actions Secrets の GOOGLE_REFRESH_TOKEN に設定する。
"""
import http.server
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser

import requests

CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
REDIRECT_URI = "http://127.0.0.1:8890/callback"
SCOPES = "https://www.googleapis.com/auth/youtube"

if not CLIENT_ID or not CLIENT_SECRET:
    print("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET を環境変数で指定してください", file=sys.stderr)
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


server = http.server.HTTPServer(("127.0.0.1", 8890), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()

auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(
    {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "access_type": "offline",
        "prompt": "consent",
    }
)
print("ブラウザで認可してください(友人の Google アカウントで):", auth_url)
webbrowser.open(auth_url)
done.wait(timeout=300)
server.shutdown()

if not auth_code.get("code"):
    print("認可コードを取得できませんでした", file=sys.stderr)
    sys.exit(1)

resp = requests.post(
    "https://oauth2.googleapis.com/token",
    data={
        "grant_type": "authorization_code",
        "code": auth_code["code"],
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    },
    timeout=30,
)
resp.raise_for_status()
data = resp.json()
if "refresh_token" not in data:
    print("refresh_token が返されませんでした。prompt=consent で再認可してください", file=sys.stderr)
    sys.exit(1)
print()
print("GOOGLE_REFRESH_TOKEN=" + data["refresh_token"])
