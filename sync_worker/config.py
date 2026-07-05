"""環境変数ベースの設定。.env ファイルがあれば読み込む(依存ライブラリなし)。"""
import os

def _load_dotenv(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)

_load_dotenv()

DB_PATH = os.environ.get("DB_PATH", "data/sync.db")

SPOTIFY_CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET", "")
SPOTIFY_REFRESH_TOKEN = os.environ.get("SPOTIFY_REFRESH_TOKEN", "")

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REFRESH_TOKEN = os.environ.get("GOOGLE_REFRESH_TOKEN", "")

# マッチング閾値(0.0〜1.0)。閾値未満は pending へ
MATCH_THRESHOLD = float(os.environ.get("MATCH_THRESHOLD", "0.80"))
# duration の許容差(ms)。これを超える候補はスコアに関わらず不採用
DURATION_TOLERANCE_MS = int(os.environ.get("DURATION_TOLERANCE_MS", "3000"))
