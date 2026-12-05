"""Load MoneyPuck data into Postgres. Tables are owned by the Laravel migrations."""
from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import psycopg

from . import sources, transform
from .download import Fetched, fetch


def _copy(conn: psycopg.Connection, table: str, df: pl.DataFrame) -> None:
    cols = ", ".join(df.columns)
    buf = io.BytesIO()
    df.write_csv(buf, null_value="")
    buf.seek(0)
    with conn.cursor() as cur, cur.copy(f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')") as cp:
        while chunk := buf.read(1 << 20):
            cp.write(chunk)


def replace_seasons(conn: psycopg.Connection, table: str, df: pl.DataFrame) -> int:
    """Idempotent load: delete the seasons present in df, then insert them. Caller owns the transaction."""
    seasons = sorted(df["season"].unique().to_list())
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM {table} WHERE season = ANY(%s)", (seasons,))
    _copy(conn, table, df)
    return df.height


def _previous(conn: psycopg.Connection, url: str) -> tuple[str | None, str | None]:
    row = conn.execute("SELECT last_modified, etag FROM mp_downloads WHERE url = %s", (url,)).fetchone()
    return (row[0], row[1]) if row else (None, None)


def _record(conn: psycopg.Connection, url: str, f: Fetched, rows: int) -> None:
    conn.execute(
        """INSERT INTO mp_downloads (url, last_modified, etag, bytes, rows, loaded_at) VALUES (%s,%s,%s,%s,%s,%s)
           ON CONFLICT (url) DO UPDATE SET last_modified=EXCLUDED.last_modified, etag=EXCLUDED.etag,
           bytes=EXCLUDED.bytes, rows=EXCLUDED.rows, loaded_at=EXCLUDED.loaded_at""",
        (url, f.last_modified, f.etag, f.bytes, rows, datetime.now(timezone.utc)),
    )


def load_shots(conn: psycopg.Connection, seasons: list[int], cache_dir: Path, force: bool = False) -> dict[int, int]:
    """Returns {season: rows loaded}; seasons whose file has not changed are skipped (absent from result)."""
    out: dict[int, int] = {}
    for season in seasons:
        url = sources.shots_url(season)
        lm, etag = _previous(conn, url)
        f = fetch(url, cache_dir, lm, etag, force)
        if not f.changed:
            continue
        df = transform.shots_frame(transform.read_csv(f.path))
        with conn.transaction():
            out[season] = replace_seasons(conn, "mp_shots", df)
            _record(conn, url, f, out[season])
    return out


def load_team_games(conn: psycopg.Connection, seasons: list[int], cache_dir: Path, force: bool = False) -> dict[int, int]:
    url = sources.TEAM_GAMES_URL
    lm, etag = _previous(conn, url)
    f = fetch(url, cache_dir, lm, etag, force)
    if not f.changed:
        return {}
    df = transform.team_games_frame(transform.read_csv(f.path)).filter(pl.col("season").is_in(seasons))
    with conn.transaction():
        replace_seasons(conn, "mp_team_games", df)
        _record(conn, url, f, df.height)
    return {s: n for s, n in df.group_by("season").len().iter_rows()}


def load_players(conn: psycopg.Connection, kind: str, seasons: list[int], cache_dir: Path,
                 force: bool = False) -> dict[int, int]:
    """kind: 'skaters' or 'goalies'. Same skip-if-unchanged behaviour as load_shots."""
    table, frame = {"skaters": ("mp_skater_seasons", transform.skaters_frame),
                    "goalies": ("mp_goalie_seasons", transform.goalies_frame)}[kind]
    out: dict[int, int] = {}
    for season in seasons:
        url = sources.player_url(season, kind)
        lm, etag = _previous(conn, url)
        f = fetch(url, cache_dir, lm, etag, force)
        if not f.changed:
            continue
        df = frame(transform.read_csv(f.path))
        with conn.transaction():
            out[season] = replace_seasons(conn, table, df)
            _record(conn, url, f, out[season])
    return out
