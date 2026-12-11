-- Automated LLM benchmark catalogue: one SQLite file per release.
-- Shaped like curated v3, but simpler. Every score traces to its raw snapshot row:
-- observations(pull_id, raw_ref) -> raw_rows -> pulls.snapshot_dir + sha256.
PRAGMA foreign_keys = ON;

CREATE TABLE releases (
  release_id TEXT PRIMARY KEY, built_at TEXT NOT NULL, fingerprint TEXT NOT NULL, previous_release TEXT,
  code_version TEXT NOT NULL, models INTEGER, systems INTEGER, variants INTEGER, observations INTEGER,
  axes INTEGER, benchmarks INTEGER, sources_with_data INTEGER, queue_open INTEGER, notes TEXT);
CREATE TABLE changelog (release_id TEXT NOT NULL REFERENCES releases(release_id), kind TEXT NOT NULL, item TEXT, detail TEXT);

CREATE TABLE sources (
  source_id TEXT PRIMARY KEY, name TEXT NOT NULL, publisher TEXT, url TEXT, licence TEXT,
  method TEXT NOT NULL, schedule TEXT NOT NULL, status_override TEXT, parser TEXT, enabled INTEGER NOT NULL,
  key_env TEXT, status TEXT NOT NULL CHECK (status IN ('green','yellow','red','grey')), status_reason TEXT,
  last_attempt_at TEXT, last_outcome TEXT, last_success_at TEXT, next_run_at TEXT, last_error TEXT,
  consecutive_failures INTEGER, used_pull_id INTEGER, used_rows INTEGER, used_fetched_at TEXT,
  used_revision TEXT, upstream_date TEXT, fetch_target TEXT, expect_json TEXT,
  how TEXT);  -- how the data is obtained (file, api, or scraped), shown on the site's source map
CREATE TABLE pulls (
  pull_id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(source_id), started_at TEXT, finished_at TEXT,
  method TEXT, outcome TEXT, snapshot_dir TEXT, same_as_pull_id INTEGER, sha256 TEXT, bytes INTEGER, url TEXT,
  http_status TEXT, duration_s REAL, attempts INTEGER, revision TEXT, upstream_date TEXT, row_count INTEGER,
  columns_json TEXT, error TEXT, requests_json TEXT);
CREATE TABLE source_checks (
  check_id INTEGER PRIMARY KEY, pull_id INTEGER NOT NULL REFERENCES pulls(pull_id), source_id TEXT NOT NULL,
  checked_at TEXT, check_name TEXT, level TEXT, kind TEXT, message TEXT);

CREATE TABLE capabilities (capability_id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, definition TEXT, sort_order INTEGER);
CREATE TABLE benchmarks (
  benchmark_id TEXT PRIMARY KEY, name TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES sources(source_id),
  v3_benchmark TEXT, part_of TEXT, total_of_parts INTEGER NOT NULL DEFAULT 0,
  declared INTEGER NOT NULL,  -- 0 = appeared in the data but not in sources.yaml (new benchmark)
  family TEXT);  -- the same test published by several sources counts once per skill (default: v3_benchmark, else itself)  -- 0 = appeared in the data but not in sources.yaml (new benchmark)
CREATE TABLE axes (
  axis_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(source_id),
  benchmark_id TEXT NOT NULL REFERENCES benchmarks(benchmark_id), metric TEXT NOT NULL,
  axis_class TEXT NOT NULL CHECK (axis_class IN ('full_benchmark','sub_slice','alternate_scoring','subset','derived')),
  is_primary INTEGER NOT NULL, higher_is_better INTEGER, score_lo REAL, score_hi REAL, release_tag TEXT,
  description TEXT, observed_min REAL, observed_max REAL, entries INTEGER);
CREATE TABLE dropped_axes (axis_id TEXT PRIMARY KEY, source_id TEXT, duplicate_of TEXT, shared_entries INTEGER, reason TEXT);

CREATE TABLE raw_rows (
  pull_id INTEGER NOT NULL REFERENCES pulls(pull_id), raw_ref TEXT NOT NULL, raw_json TEXT NOT NULL,
  PRIMARY KEY (pull_id, raw_ref));

CREATE TABLE models (
  model_id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('model','system')), display_name TEXT,
  org TEXT, hub_id TEXT, params_b REAL, sources TEXT, ranked INTEGER NOT NULL,
  system_reason TEXT, base_model TEXT);
CREATE TABLE model_variants (variant_id TEXT PRIMARY KEY, model_id TEXT NOT NULL REFERENCES models(model_id), variant TEXT NOT NULL);
CREATE TABLE model_aliases (
  source_id TEXT NOT NULL REFERENCES sources(source_id), raw_name TEXT NOT NULL,
  model_id TEXT NOT NULL REFERENCES models(model_id), variant_id TEXT NOT NULL REFERENCES model_variants(variant_id),
  how TEXT NOT NULL, PRIMARY KEY (source_id, raw_name, variant_id));

CREATE TABLE observations (
  obs_id INTEGER PRIMARY KEY, variant_id TEXT NOT NULL REFERENCES model_variants(variant_id),
  model_id TEXT NOT NULL REFERENCES models(model_id), axis_id TEXT NOT NULL REFERENCES axes(axis_id),
  value REAL NOT NULL, run_date TEXT, protocol TEXT, pull_id INTEGER NOT NULL, raw_ref TEXT NOT NULL,
  runs INTEGER NOT NULL, wide_spread INTEGER NOT NULL DEFAULT 0,
  UNIQUE (variant_id, axis_id),                                   -- one run per model variant per axis
  FOREIGN KEY (pull_id, raw_ref) REFERENCES raw_rows(pull_id, raw_ref));
CREATE TABLE other_runs (variant_id TEXT, axis_id TEXT, value REAL, run_date TEXT, protocol TEXT, pull_id INTEGER, raw_ref TEXT, reason TEXT);
CREATE TABLE missing_scores (variant_id TEXT, axis_id TEXT, raw_value REAL, pull_id INTEGER, raw_ref TEXT, reason TEXT);
CREATE TABLE run_spreads (variant_id TEXT, axis_id TEXT, lowest REAL, highest REAL, axis_range REAL, spread_share REAL, runs INTEGER);

CREATE TABLE capability_links (
  benchmark_id TEXT NOT NULL REFERENCES benchmarks(benchmark_id), capability_id TEXT NOT NULL REFERENCES capabilities(capability_id),
  coverage TEXT NOT NULL CHECK (coverage IN ('direct','partial','contextual')), origin TEXT NOT NULL,
  what_is_tested TEXT, limitations TEXT, reference TEXT, used INTEGER NOT NULL, not_used_reason TEXT,
  PRIMARY KEY (benchmark_id, capability_id));
CREATE TABLE link_conflicts (benchmark_id TEXT, capability_id TEXT, labels TEXT, origins TEXT);

CREATE TABLE axis_percentiles (variant_id TEXT, model_id TEXT, axis_id TEXT, value REAL, percentile REAL, entries_on_axis INTEGER,
  PRIMARY KEY (variant_id, axis_id));
CREATE TABLE capability_scores (
  variant_id TEXT NOT NULL, model_id TEXT NOT NULL, capability_id TEXT NOT NULL, axes INTEGER, sources INTEGER, source_list TEXT,
  mean_percentile REAL, evidence_adjusted REAL, top_eligible INTEGER, rank INTEGER, PRIMARY KEY (variant_id, capability_id));

CREATE TABLE review_queue (
  item_key TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT, evidence_json TEXT, proposal_json TEXT,
  approve_means TEXT NOT NULL, reject_means TEXT NOT NULL, score REAL, first_seen TEXT);
CREATE TABLE review_decisions (
  item_key TEXT PRIMARY KEY, kind TEXT, decision TEXT, choice TEXT, payload_json TEXT, note TEXT,
  decided_at TEXT, decided_via TEXT, applied_in_build INTEGER);
CREATE TABLE build_checks (check_name TEXT PRIMARY KEY, blocking INTEGER NOT NULL, passed INTEGER NOT NULL, message TEXT);
CREATE TABLE headline (key TEXT PRIMARY KEY, value);

CREATE INDEX ix_obs_axis ON observations(axis_id);
CREATE INDEX ix_obs_model ON observations(model_id);
CREATE INDEX ix_cs_cap ON capability_scores(capability_id, rank);
CREATE INDEX ix_alias_model ON model_aliases(model_id);

-- Only entries that meet the ranking rule (rank set). Everything else is in v_unranked_scores,
-- which is not a ranking: its leaders often rest on one test from one leaderboard.
CREATE VIEW v_rankings AS
SELECT c.capability_id, c.rank, c.variant_id, m.display_name, c.mean_percentile, c.evidence_adjusted,
       c.axes, c.sources, c.source_list, c.top_eligible
FROM capability_scores c JOIN models m USING (model_id)
WHERE c.rank IS NOT NULL
ORDER BY c.capability_id, c.rank;
CREATE VIEW v_unranked_scores AS
SELECT c.capability_id, c.variant_id, m.display_name, c.mean_percentile, c.evidence_adjusted,
       c.axes, c.sources, c.source_list
FROM capability_scores c JOIN models m USING (model_id)
WHERE c.rank IS NULL;
CREATE VIEW v_scores AS
SELECT o.model_id, o.variant_id, a.source_id, a.benchmark_id, o.axis_id, a.metric, a.is_primary, o.value, o.run_date, o.protocol,
       o.runs, o.wide_spread, o.pull_id, o.raw_ref
FROM observations o JOIN axes a USING (axis_id);
