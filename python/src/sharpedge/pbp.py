"""Flatten raw NHL play-by-play payloads (raw_payloads) into the `play_events` table."""
from __future__ import annotations

EXTRACT_SQL = """
INSERT INTO play_events (game_id, event_id, sort_order, period, seconds_into_period, type, team_id, x, y, zone,
                         situation_code, home_defending_side)
SELECT split_part(r.key, ':', 2)::bigint, (p->>'eventId')::int, COALESCE((p->>'sortOrder')::int, 0),
       (p->'periodDescriptor'->>'number')::smallint,
       (split_part(p->>'timeInPeriod', ':', 1)::int * 60 + split_part(p->>'timeInPeriod', ':', 2)::int)::smallint,
       p->>'typeDescKey', (p->'details'->>'eventOwnerTeamId')::int,
       (p->'details'->>'xCoord')::smallint, (p->'details'->>'yCoord')::smallint, p->'details'->>'zoneCode',
       p->>'situationCode', p->>'homeTeamDefendingSide'
FROM raw_payloads r CROSS JOIN LATERAL jsonb_array_elements(r.payload->'plays') p
WHERE r.source = 'nhl' AND r.key LIKE 'play-by-play:%'
  AND NOT EXISTS (SELECT 1 FROM play_events e WHERE e.game_id = split_part(r.key, ':', 2)::bigint)
  AND p->>'timeInPeriod' IS NOT NULL
ON CONFLICT DO NOTHING
"""


def extract(conn) -> int:
    """Insert events for games not yet extracted; returns rows inserted."""
    cur = conn.execute(EXTRACT_SQL)
    conn.commit()
    return cur.rowcount
