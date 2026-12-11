# ModelDB

ModelDB is a catalog of public LLM benchmark scores for finding the right model, and the right quantized file of it, for a task and a device. It brings many leaderboards together, keeps each model variant separate, and records where every score came from. Releases are versioned and rebuilt by an update pipeline that checks each source before publishing.

On top of the catalog, ModelDB answers two kinds of question: which models are best at a skill, and which model files fit a device's limits on size, memory and speed. ModelDB-Edge is the edge front end for the second one, shown on a Raspberry Pi 5.

Built by Ibrahim AlMafrachi, Demetrios Zeinalipour-Yazti and Konstantin Krasovitskiy (University of Cyprus), for the ICDE 2027 demo paper *ModelDB: Declarative Discovery of LLMs under Resource Constraints*.

Public site: https://chatucy.cs.ucy.ac.cy/modeldb/

![ModelDB architecture](docs/architecture.png)

## Repository

| Folder | Contents |
| --- | --- |
| [`pipeline/`](pipeline/) | The update pipeline: pulls each leaderboard, checks every pull, and publishes a new SQLite release only when the checks pass. |
| [`site/`](site/) | Scripts and Datasette plugins for serving the catalog. |
| [`edge/`](edge/) | ModelDB-Edge: finds a model file that fits a Raspberry Pi 5, from sliders or a plain-English request. Runs on its own. |
| [`pi5/`](pi5/) | Scripts and raw results of our Raspberry Pi 5 runs. |

The catalog databases are not in this repository.

## Licence

Code: MIT (see `LICENSE`). Benchmark data belongs to each leaderboard and keeps its own licence.
