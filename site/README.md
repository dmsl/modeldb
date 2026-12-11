# ModelDB site scripts and plugins

Scripts and [Datasette](https://datasette.io/) plugins for serving the catalogue databases. The site's own templates and styling are not included; Datasette's default look is used.

```sh
python3 -m venv venv
venv/bin/pip install -r requirements.txt
bash start.sh      # 127.0.0.1:8099; set HOST and PORT to change
bash stop.sh
```

The databases go in `data/` and are not in this repository. `start.sh` serves whichever of these exist: `automated_catalog.sqlite` (the current pipeline release, e.g. a link to the pipeline's `build/current.sqlite`), `curated_v3.sqlite` (the frozen release) and `index_view.sqlite`.

- `derive.py`: builds `index_view.sqlite`, the per-skill ranking tables (percentile per test, mean per skill, evidence-adjusted score), from a catalogue database: `python derive.py <catalogue.sqlite> data/index_view.sqlite`.
- `metadata.yml`: table descriptions and the canned SQL queries, including the skill top-k ranking.
- `plugins/llmms_review.py` (+ `templates/review.html`): the review queue for uncertain model-name matches and new benchmark links. Decisions are accepted only from the local machine and are applied by the next pipeline build.
- `plugins/auth_gate.py`: optional login, enabled when `auth_users.json` exists.
- `plugins/fk_fix.py`: makes Datasette follow foreign keys that name only the target table.
