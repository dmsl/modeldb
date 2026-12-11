"""Build index_view.sqlite: small, precomputed tables for the demo site.

Reads the catalogue v3 file read-only and writes a separate database, so the
original is never changed. Everything here is derived from the catalogue; the
ranking mirrors the Index rule as far as the catalogue documents it
(percentile per axis, mean per capability). The exact Index tie-break and the
80% eligibility rule are not in the catalogue, so these ranks are an
approximation and are labelled as such on the site.
"""
import sqlite3
import sys
import time

SRC, OUT = sys.argv[1], sys.argv[2]
K_SHRINK = 2  # evidence adjustment: 50 + (mean - 50) * n / (n + K)

out = sqlite3.connect(OUT)
out.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;")
out.execute(f"ATTACH DATABASE 'file:{SRC}?mode=ro' AS cat")
t0 = time.time()

def step(msg):
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)

# ---- the axes the Index uses (its own WHERE clause)
out.executescript("""
DROP TABLE IF EXISTS index_axes;
CREATE TABLE index_axes AS
SELECT v.axis_id, v.capability_id, a.source_id, a.benchmark_id, a.metric, a.axis_class,
       a.verification_status, a.origin_database
FROM cat.axis_capability_coverage v JOIN cat.measurement_axes a USING (axis_id)
WHERE v.coverage = 'direct' AND v.status = 'documented' AND a.higher_is_better IS NOT NULL;
CREATE INDEX ix_axes ON index_axes(axis_id);
""")
step("index_axes")

# ---- per-axis scores (same rule as v_axis_scores) and percentile within the axis
out.executescript("""
DROP TABLE IF EXISTS axis_scores;
CREATE TABLE axis_scores AS
SELECT axis_id, model_id, AVG(raw_score) AS mean_raw_score, COUNT(*) AS runs,
       MIN(raw_score) AS lowest, MAX(raw_score) AS highest
FROM cat.score_observations
WHERE duplicate_of_origin_row IS NULL AND axis_id IN (SELECT DISTINCT axis_id FROM index_axes)
GROUP BY axis_id, model_id;
CREATE INDEX ix_as ON axis_scores(axis_id);

DROP TABLE IF EXISTS axis_percentiles;
CREATE TABLE axis_percentiles AS
SELECT axis_id, model_id, mean_raw_score, runs, lowest, highest,
       ROUND(100.0 * PERCENT_RANK() OVER (PARTITION BY axis_id ORDER BY mean_raw_score), 2) AS percentile,
       COUNT(*) OVER (PARTITION BY axis_id) AS models_on_axis
FROM axis_scores;
CREATE INDEX ix_ap ON axis_percentiles(model_id);
DROP TABLE axis_scores;
""")
step("axis_percentiles")

# ---- capability score per model: mean percentile over that capability's axes
out.executescript(f"""
DROP TABLE IF EXISTS capability_scores;
CREATE TABLE capability_scores AS
SELECT p.model_id, i.capability_id,
       COUNT(*) AS axes,
       COUNT(DISTINCT i.source_id) AS sources,
       GROUP_CONCAT(DISTINCT i.source_id) AS source_list,
       ROUND(AVG(p.percentile), 2) AS mean_percentile,
       ROUND(50 + (AVG(p.percentile) - 50) * COUNT(*) * 1.0 / (COUNT(*) + {K_SHRINK}), 2) AS evidence_adjusted,
       MAX(p.highest - p.lowest > 0) AS has_disagreeing_runs
FROM axis_percentiles p JOIN index_axes i USING (axis_id)
GROUP BY p.model_id, i.capability_id;
CREATE INDEX ix_cs ON capability_scores(capability_id, mean_percentile DESC);
CREATE INDEX ix_cs_m ON capability_scores(model_id);
""")
step("capability_scores")

# flag models the catalogue itself says are not single models
out.executescript("""
ALTER TABLE capability_scores ADD COLUMN flagged TEXT;
UPDATE capability_scores SET flagged = (SELECT GROUP_CONCAT(flag) FROM cat.model_flags f WHERE f.model_id = capability_scores.model_id);
""")
step("flags")

# ---- one row per capability
out.executescript("""
DROP TABLE IF EXISTS capabilities_summary;
CREATE TABLE capabilities_summary AS
SELECT c.capability_id, c.name, c.kind, c.definition,
       (SELECT COUNT(DISTINCT axis_id) FROM index_axes i WHERE i.capability_id = c.capability_id) AS index_axes,
       (SELECT COUNT(DISTINCT source_id) FROM index_axes i WHERE i.capability_id = c.capability_id) AS index_sources,
       (SELECT COUNT(*) FROM capability_scores s WHERE s.capability_id = c.capability_id) AS models,
       (SELECT COUNT(*) FROM capability_scores s WHERE s.capability_id = c.capability_id AND s.axes = 1) AS models_on_one_axis,
       (SELECT COUNT(*) FROM capability_scores s WHERE s.capability_id = c.capability_id AND s.sources = 1) AS models_on_one_source,
       c.sort_order
FROM cat.capabilities c ORDER BY c.sort_order;
""")
step("capabilities_summary")

# ---- one row per source
out.executescript("""
DROP TABLE IF EXISTS sources;
CREATE TABLE sources AS
SELECT s.source_id, s.origin_database, s.publisher, s.url, s.licence, s.retrieval_method,
       s.revision, s.retrieved_at, s.trust,
       (SELECT COUNT(*) FROM cat.measurement_axes a WHERE a.source_id = s.source_id) AS axes,
       (SELECT COUNT(DISTINCT axis_id) FROM index_axes i WHERE i.source_id = s.source_id) AS index_axes,
       CASE WHEN s.source_id IN ('open_llm_v1', 'hf_open_llm') THEN 'archived upstream'
            ELSE 'not checked' END AS upstream_status,
       'pinned snapshot' AS how_pulled
FROM cat.source_provenance s ORDER BY s.source_id;
""")
out.executescript("""
CREATE TEMP TABLE _sc AS
SELECT a.source_id, COUNT(*) AS observations, COUNT(DISTINCT o.model_id) AS models
FROM cat.score_observations o JOIN cat.measurement_axes a USING (axis_id)
GROUP BY a.source_id;
""")
out.executescript("""
CREATE TABLE sources2 AS SELECT s.*, c.observations, c.models FROM sources s LEFT JOIN _sc c USING (source_id);
DROP TABLE sources; ALTER TABLE sources2 RENAME TO sources;
""")
step("sources")

# ---- headline numbers for the home page
out.executescript("""
DROP TABLE IF EXISTS headline;
CREATE TABLE headline (key TEXT PRIMARY KEY, value INTEGER);
INSERT INTO headline SELECT 'models', COUNT(*) FROM cat.models;
INSERT INTO headline SELECT 'sources', COUNT(*) FROM cat.source_provenance;
INSERT INTO headline SELECT 'observations', COUNT(*) FROM cat.score_observations;
INSERT INTO headline SELECT 'axes', COUNT(*) FROM cat.measurement_axes;
INSERT INTO headline SELECT 'benchmarks', COUNT(*) FROM cat.benchmarks;
INSERT INTO headline SELECT 'questions', COUNT(*) FROM cat.benchmark_questions;
INSERT INTO headline SELECT 'capabilities', COUNT(*) FROM cat.capabilities WHERE kind = 'capability';
INSERT INTO headline SELECT 'index_models', COUNT(DISTINCT model_id) FROM capability_scores;
""")
step("headline")
out.commit()
out.execute("DETACH DATABASE cat")
out.execute("VACUUM")
out.close()
step("done")
