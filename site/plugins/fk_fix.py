"""Fill in foreign keys that name only the target table.

The catalogue declares keys like `axis_id TEXT REFERENCES measurement_axes`,
which SQLite reads as "the primary key of measurement_axes". Datasette 0.65
expects the column to be named and crashes on those tables. This plugin fills
in the target table's primary key before Datasette uses the key.
"""
import datasette.database as _database
import datasette.utils as _utils

_original = _utils.get_outbound_foreign_keys


def _patched(conn, table):
    fks = _original(conn, table)
    for fk in fks:
        if fk.get("other_column") is None:
            pks = [r[1] for r in conn.execute(f"PRAGMA table_info([{fk['other_table']}])").fetchall() if r[5]]
            fk["other_column"] = pks[0] if len(pks) == 1 else "rowid"
    return fks


_utils.get_outbound_foreign_keys = _patched
_database.get_outbound_foreign_keys = _patched
