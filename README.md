# Spotify ↔ YouTube Music プレイリスト同期ワーカー

2人(Spotify ユーザーと YouTube Music ユーザー)が各自の純正アプリでプレイリストを編集し、
曲の追加・削除を数分以内に相互反映する Python ワーカー。

- **同期対象**: 曲の追加・削除のみ(曲順・タイトル・説明・カバー画像は対象外)
- **マッチング**: 厳格(タイトル正規化 + アーティスト + duration ±3秒)。閾値未満は同期せず保留(`pending`)
- **競合**: 時系列優先(後の操作が勝つ)。同一周期内では削除を先に処理
- **ホスティング**: GitHub Actions(public リポジトリ・完全無料)、5分間隔 cron(実際は5〜15分)
- **状態管理**: SQLite(`data/sync.db`)をリポジトリにコミットバック

## 構成

| ファイル | 役割 |
|---|---|
| `sync_worker/engine.py` | 同期エンジン(差分検出・エコーループ防止・冪等性) |
| `sync_worker/matching.py` | 厳格マッチング(バリアント判定・スコアリング) |
| `sync_worker/spotify.py` | Spotify Web API 薄クライアント(2026年2月移行後の `/items` エンドポイント準拠) |
| `sync_worker/youtube.py` | YouTube Data API v3(CRUD)+ ytmusicapi(検索のみ・未認証) |
| `sync_worker/db.py` | SQLite スキーマ(pairs / links / snapshots / tombstones / pending) |
| `scripts/spotify_auth.py` | Spotify リフレッシュトークン取得(初回のみローカル実行) |
| `scripts/google_auth.py` | Google リフレッシュトークン取得(初回のみローカル実行) |
| `.github/workflows/sync.yml` | 5分間隔の同期ジョブ + DB コミットバック |

ytmusicapi は**未認証インスタンス**で検索のみに使うため、Cookie 失効の運用負担はない。
YouTube のクォータ消費は list=1unit / insert・delete=50unit で、日次 10,000unit に対しこの規模なら余裕。

## セットアップ手順

### 1. Spotify(本人のアカウント)

1. [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) でアプリ作成(Premium 必須)
2. Redirect URI に `http://127.0.0.1:8888/callback` を登録
3. ローカルで実行し、表示されたリフレッシュトークンを控える:
   ```sh
   SPOTIFY_CLIENT_ID=xxx SPOTIFY_CLIENT_SECRET=yyy python3 scripts/spotify_auth.py
   ```

### 2. Google(友人のアカウントで実施)

1. [Google Cloud Console](https://console.cloud.google.com) でプロジェクト作成、**YouTube Data API v3 を有効化**
2. OAuth 同意画面を作成し、**「本番環境に公開」にする**(テストのままだとリフレッシュトークンが7日で失効)
3. OAuth クライアント ID(種類: **デスクトップアプリ**)を作成
4. ローカルで実行し、友人の Google アカウントで認可:
   ```sh
   GOOGLE_CLIENT_ID=xxx GOOGLE_CLIENT_SECRET=yyy python3 scripts/google_auth.py
   ```

### 3. GitHub リポジトリ

1. **public リポジトリ**として push(private は無料枠 月2,000分を超過するため不可)
2. Settings → Secrets and variables → Actions に以下を登録:
   - `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` / `SPOTIFY_REFRESH_TOKEN`
   - `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` / `GOOGLE_REFRESH_TOKEN`
3. Settings → Actions → General → Workflow permissions を **Read and write** にする(DB コミットバックに必要)

### 4. ペア登録

各自が純正アプリで空のプレイリストを作成し、ID をペアとして登録して push する:

```sh
python3 -m sync_worker.main add-pair --spotify <SpotifyのプレイリストID> --youtube <YouTubeのプレイリストID> --name "共有プレイリスト"
git add data/sync.db && git commit -m "add pair" && git push
```

- Spotify の ID: プレイリストの共有リンク `https://open.spotify.com/playlist/<ID>` の部分
- YouTube の ID: `https://music.youtube.com/playlist?list=<ID>` の部分(`PL...` で始まる)
  ※ YT 側プレイリストは友人(認可した Google アカウント)が所有していること

以降は Actions が5分間隔で自動同期する。手動実行は Actions タブの `playlist-sync` → Run workflow。

## 運用コマンド

```sh
python3 -m sync_worker.main list-pairs      # ペア一覧
python3 -m sync_worker.main remove-pair 1   # ペア解除(曲は消えない)
python3 -m sync_worker.main pending         # マッチング保留曲の一覧
python3 -m sync_worker.main sync            # 手動同期(要 環境変数)
```

ローカルで sync を動かす場合は `.env` に各種トークンを書けば読み込まれる(`.gitignore` 済み)。

## 動作の仕組み

1. 各ポーリングで両プレイリストの現在内容を取得し、**前回スナップショット**との差分(追加/削除)を検出
2. 削除を先に伝播(リンクテーブルで対応曲を特定し、相手側から削除。tombstone に記録)
3. 追加を伝播(検索 → 厳格マッチング。閾値 `MATCH_THRESHOLD`=0.80 未満は `pending` へ)
4. **自身の書き込みを反映した期待状態**をスナップショットとして保存 → 次回、自分の書き込みが差分として再検出されない(エコーループ防止)
5. 書き込み前に相手側の現在内容を確認するため、途中失敗して再実行しても二重追加されない(冪等)

マッチングのハード条件: duration 差 ±3秒以内、かつバリアントタグ(live / cover / remix / remaster /
acoustic / instrumental 等)の完全一致。カバー版・ライブ版・リマスター違いは自動同期しない。

## 調整パラメータ(環境変数)

| 変数 | デフォルト | 意味 |
|---|---|---|
| `MATCH_THRESHOLD` | 0.80 | マッチング採用閾値。誤マッチが出たら上げ、保留が多すぎたら下げる |
| `DURATION_TOLERANCE_MS` | 3000 | duration 許容差(ms) |
| `DB_PATH` | data/sync.db | SQLite パス |

## 開発

```sh
python3 -m unittest discover -s tests -v
```

テストはフェイククライアントで API を模倣しており、ネットワーク・認証なしで動く。
