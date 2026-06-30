-- seed_postgres.sql

-- Create a "last week" bucket (pick a Monday date; adjust as needed)
INSERT INTO weeks (week_start)
VALUES (DATE '2025-12-29')
ON CONFLICT (week_start) DO NOTHING;

-- Seed multiplayer-only games (RAWG ids can be hydrated later)
INSERT INTO games (canonical_title, multiplayer_only)
VALUES
  ('Lethal Company', TRUE),
  ('Helldivers 2', TRUE),
  ('Rocket League', TRUE),
  ('Overwatch 2', TRUE),
  ('Deep Rock Galactic', TRUE),
  ('Valorant', TRUE),
  ('Phasmophobia', TRUE),
  ('Among Us', TRUE)
ON CONFLICT DO NOTHING;

-- Record sessions (played last week)
WITH w AS (
  SELECT week_id FROM weeks WHERE week_start = DATE '2025-12-29'
),
ts AS (
  SELECT *
  FROM (VALUES
    ('Lethal Company', '2026-01-02 20:05:00+00'::timestamptz, '2026-01-02 21:10:00+00'::timestamptz),
    ('Rocket League',  '2026-01-03 19:30:00+00'::timestamptz, '2026-01-03 20:15:00+00'::timestamptz),
    ('Helldivers 2',   '2026-01-04 20:00:00+00'::timestamptz, '2026-01-04 22:05:00+00'::timestamptz)
  ) AS v(title, started_at, ended_at)
),
g AS (
  SELECT game_id, canonical_title FROM games
)
INSERT INTO sessions (week_id, game_id, source, voice_channel_id, started_at, ended_at)
SELECT
  w.week_id,
  g.game_id,
  'manual',
  NULL,
  ts.started_at,
  ts.ended_at
FROM w
JOIN ts ON TRUE
JOIN g ON g.canonical_title = ts.title
WHERE NOT EXISTS (
  SELECT 1
  FROM sessions s
  WHERE s.week_id = w.week_id
    AND s.game_id = g.game_id
    AND s.started_at = ts.started_at
);
