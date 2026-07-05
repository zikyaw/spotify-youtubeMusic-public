"""CLI エントリポイント。

使い方:
  python -m sync_worker.main add-pair --spotify <playlist_id> --youtube <playlist_id> [--name 名前]
  python -m sync_worker.main list-pairs
  python -m sync_worker.main remove-pair <pair_id>
  python -m sync_worker.main sync
  python -m sync_worker.main pending
"""
import argparse
import logging
import sys

from . import config, db
from .engine import sync_all


def cmd_add_pair(conn, args):
    pair_id = db.add_pair(conn, args.spotify, args.youtube, args.name or "")
    print(f"ペア {pair_id} を登録しました: spotify={args.spotify} youtube={args.youtube}")


def cmd_list_pairs(conn, args):
    rows = db.list_pairs(conn)
    if not rows:
        print("登録済みペアはありません")
        return
    for r in rows:
        print(f"[{r['id']}] {r['name'] or '(無名)'}  SP:{r['spotify_playlist_id']}  YT:{r['youtube_playlist_id']}")


def cmd_remove_pair(conn, args):
    db.remove_pair(conn, args.pair_id)
    print(f"ペア {args.pair_id} を削除しました(リンク・スナップショット・保留も削除)")


def cmd_pending(conn, args):
    rows = db.list_pending(conn)
    if not rows:
        print("保留中の曲はありません")
        return
    for r in rows:
        best = f" 最有力候補: {r['best_candidate_title']} (score={r['best_score']:.2f})" if r["best_candidate_id"] else ""
        print(
            f"[pair {r['pair_id']}] {r['source_service']}: {r['title']} / {r['artist']}"
            f" ({r['source_track_id']}){best}"
        )


def cmd_sync(conn, args):
    missing = [
        name
        for name, val in [
            ("SPOTIFY_CLIENT_ID", config.SPOTIFY_CLIENT_ID),
            ("SPOTIFY_CLIENT_SECRET", config.SPOTIFY_CLIENT_SECRET),
            ("SPOTIFY_REFRESH_TOKEN", config.SPOTIFY_REFRESH_TOKEN),
            ("GOOGLE_CLIENT_ID", config.GOOGLE_CLIENT_ID),
            ("GOOGLE_CLIENT_SECRET", config.GOOGLE_CLIENT_SECRET),
            ("GOOGLE_REFRESH_TOKEN", config.GOOGLE_REFRESH_TOKEN),
        ]
        if not val
    ]
    if missing:
        print(f"環境変数が未設定です: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    # requests / ytmusicapi は sync 時のみ必要(DB 操作コマンドは依存なしで動く)
    from .spotify import SpotifyClient
    from .youtube import YouTubeClient, YTMusicSearch

    spotify = SpotifyClient(
        config.SPOTIFY_CLIENT_ID, config.SPOTIFY_CLIENT_SECRET, config.SPOTIFY_REFRESH_TOKEN
    )
    youtube = YouTubeClient(
        config.GOOGLE_CLIENT_ID, config.GOOGLE_CLIENT_SECRET, config.GOOGLE_REFRESH_TOKEN
    )
    yt_search = YTMusicSearch()

    results = sync_all(
        conn, spotify, youtube, yt_search,
        threshold=config.MATCH_THRESHOLD,
        duration_tolerance_ms=config.DURATION_TOLERANCE_MS,
    )
    for pair_id, stats in results.items():
        print(f"pair {pair_id}: {stats!r}")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    parser = argparse.ArgumentParser(prog="sync_worker")
    parser.add_argument("--db", default=config.DB_PATH, help="SQLite ファイルパス")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add-pair", help="同期ペアを登録")
    p.add_argument("--spotify", required=True, help="Spotify playlist ID")
    p.add_argument("--youtube", required=True, help="YouTube playlist ID")
    p.add_argument("--name", default="", help="表示名(任意)")
    p.set_defaults(func=cmd_add_pair)

    p = sub.add_parser("list-pairs", help="登録済みペア一覧")
    p.set_defaults(func=cmd_list_pairs)

    p = sub.add_parser("remove-pair", help="ペアを削除")
    p.add_argument("pair_id", type=int)
    p.set_defaults(func=cmd_remove_pair)

    p = sub.add_parser("sync", help="全ペアを同期")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("pending", help="保留中の曲を表示")
    p.set_defaults(func=cmd_pending)

    args = parser.parse_args()
    conn = db.connect(args.db)
    try:
        args.func(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
