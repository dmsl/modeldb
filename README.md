# ModelDB

Code and Raspberry Pi 5 measurements behind the ICDE 2027 demo paper *ModelDB: Declarative Discovery of LLMs under Resource Constraints* (Ibrahim AlMafrachi, Demetrios Zeinalipour-Yazti, Konstantin Krasovitskiy, University of Cyprus).

ModelDB is a versioned catalog of public LLM benchmark scores that keeps the source of every score. It answers two kinds of query: the top models for a skill, and the top model variants (quantized files) that fit limits on size, memory and speed on a given device.

Public site: https://chatucy.cs.ucy.ac.cy/modeldb/

| Folder | Contents |
| --- | --- |
| [`pipeline/`](pipeline/) | The update pipeline (Algorithm 1 in the paper): pulls each registered leaderboard, hashes and checks every pull, builds a SQLite release, and publishes it only when every blocking check passes. |
| [`site/`](site/) | Scripts and Datasette plugins for serving the catalogue: the skill ranking tables, canned SQL queries, and the review queue. |
| [`edge/`](edge/) | ModelDB-Edge: constrained top-k over Raspberry Pi 5 variants (Algorithm 2), with sliders and a plain-English request box. Runs on its own. |
| [`pi5/`](pi5/) | Scripts and raw results of our own Raspberry Pi 5 runs. |

## Not included

The catalogue databases (the frozen release and the pipeline releases) are not in this repository. The pipeline builds its own release from the public sources. `edge/` ships the 128-row Raspberry Pi 5 slice it needs to run.

## Licence

Code: MIT (see `LICENSE`). Benchmark data belongs to each leaderboard and keeps its own licence; `pipeline/sources.yaml` records the licence of every source.
