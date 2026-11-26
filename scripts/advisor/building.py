"""Build one isolated candidate and validate exact target-table bag equality."""

import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

import duckdb

from recoverable.runner import database_identity, load_run
from recoverable.storage import IntegrityError, atomic_json, digest, file_hash, sync_directory, utc_now


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def catalog(connection):
    """Compare logical definitions, excluding database names, OIDs and statistics."""
    return {
        "tables": connection.execute("""
            SELECT schema_name, table_name, sql FROM duckdb_tables()
            WHERE NOT internal AND NOT temporary ORDER BY 1,2
        """).fetchall(),
        "views": connection.execute("""
            SELECT schema_name, view_name, sql FROM duckdb_views()
            WHERE NOT internal AND NOT temporary ORDER BY 1,2
        """).fetchall(),
        "indexes": connection.execute("""
            SELECT schema_name, index_name, sql FROM duckdb_indexes() ORDER BY 1,2
        """).fetchall(),
    }


def verify_target(connection, table):
    """EXCEPT ALL detects changed values, NULLs and duplicate multiplicities."""
    local = f"main.{identifier(table)}"
    source = f"advisor_source.main.{identifier(table)}"
    counts = connection.execute(f"SELECT (SELECT count(*) FROM {source}), (SELECT count(*) FROM {local})").fetchone()
    differences = []
    for left, right in ((source, local), (local, source)):
        differences.append(connection.execute(
            f"SELECT EXISTS (SELECT * FROM (SELECT * FROM {left} EXCEPT ALL SELECT * FROM {right}) differences)"
        ).fetchone()[0])
    if counts[0] != counts[1] or any(differences):
        raise IntegrityError("Candidate target table differs from the source (exact EXCEPT ALL validation)")
    return {"source_rows": counts[0], "candidate_rows": counts[1],
            "method": "bidirectional EXCEPT ALL", "equal": True}


def build_candidate(votes_dir, candidate_id, output_dir, memory_limit="4GB"):
    votes_dir = Path(votes_dir).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if output_dir.exists():
        raise ValueError("Output directory already exists; choose a new layout directory")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?\s*(?:KB|MB|GB|TB)", memory_limit, re.I):
        raise ValueError("Use a bounded memory limit such as 4GB or 512MB")
    report_path = votes_dir / "candidate_votes.json"
    shortlist_path = votes_dir / "layout_candidates.json"
    report = json.loads(report_path.read_text())
    shortlist = json.loads(shortlist_path.read_text())
    provenance = report["provenance"]
    run_dir = Path(provenance["source_run_dir"]).resolve(strict=True)
    if output_dir.is_relative_to(run_dir) or output_dir.is_relative_to(votes_dir):
        raise ValueError("Keep layout output outside the source run and votes directories")
    manifest, _, _ = load_run(run_dir, verify_runtime=False)
    if (digest(manifest) != provenance["source_manifest_sha256"]
            or shortlist["source_manifest_sha256"] != digest(manifest)
            or provenance["database"] != manifest["database"]):
        raise IntegrityError("Vote provenance differs from the frozen workload manifest")
    if shortlist["candidates"] != report["layout_candidates"]:
        raise IntegrityError("Shortlist differs from the detailed voting report")
    matches = [item for item in shortlist["candidates"] if item["id"] == candidate_id]
    if len(matches) != 1:
        raise ValueError(f"Unknown or duplicate candidate ID: {candidate_id}")
    candidate = matches[0]
    table, keys = candidate["table"], candidate["order_by"]
    if (candidate["direction"] != "ASC" or candidate["nulls"] != "LAST"
            or not isinstance(keys, list) or len(set(keys)) != len(keys)
            or not all(isinstance(key, str) for key in keys)
            or table != report["target_table"]
            or candidate["kind"] not in {"original", "single", "ordered_pair"}
            or len(keys) != {"original": 0, "single": 1, "ordered_pair": 2}.get(candidate["kind"], -1)):
        raise ValueError("Unsupported candidate definition")
    source = Path(manifest["database"]["path"])
    started = time.perf_counter()
    identity = database_identity(source)
    if identity != manifest["database"]:
        raise IntegrityError("Database fingerprint differs from the frozen workload manifest")
    # Hold a read-only connection while copying: DuckDB excludes a separate writer.
    with duckdb.connect(str(source), read_only=True) as original:
        before_catalog = catalog(original)
        tables = {(schema, name) for schema, name, _ in before_catalog["tables"]}
        if ("main", table) not in tables:
            raise ValueError("Target must be a physical table in main")
        columns = original.execute("""
            SELECT column_name, column_default FROM information_schema.columns
            WHERE table_catalog=current_database() AND table_schema='main' AND table_name=?
            ORDER BY ordinal_position
        """, [table]).fetchall()
        if not set(keys).issubset({name for name, _ in columns}):
            raise ValueError("Candidate has an unknown sort column")
        if keys:
            constraints = original.execute("""
                SELECT table_name, constraint_type FROM duckdb_constraints()
                WHERE constraint_type='FOREIGN KEY'
                   OR (schema_name='main' AND table_name=? AND constraint_type NOT IN ('NOT NULL','CHECK'))
            """, [table]).fetchall()
            indexes = original.execute("SELECT index_name FROM duckdb_indexes() WHERE schema_name='main' AND table_name=?", [table]).fetchall()
            if constraints or indexes or any(default is not None for _, default in columns):
                raise ValueError("Initial builder supports NOT NULL/CHECK targets without indexes/defaults and databases without foreign keys")
        counts = {f"{schema}.{name}": original.execute(
            f"SELECT count(*) FROM {identifier(schema)}.{identifier(name)}"
        ).fetchone()[0] for schema, name in sorted(tables)}
        output_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f".{output_dir.name}.build-", dir=output_dir.parent) as temporary:
            stage = Path(temporary)
            destination = stage / "layout.duckdb"
            copied_at = time.perf_counter()
            shutil.copyfile(source, destination)
            if file_hash(destination) != identity["sha256"]:
                raise IntegrityError("Database copy differs from the fingerprinted source")
            copy_seconds = time.perf_counter() - copied_at
            rewrite_seconds = 0.0
            with duckdb.connect(str(destination)) as connection:
                connection.execute("SET threads=1")
                connection.execute("SET preserve_insertion_order=true")
                connection.execute("SET memory_limit=?", [memory_limit])
                connection.execute("SET temp_directory=?", [str(stage / "spill")])
                if keys:
                    target = f"main.{identifier(table)}"
                    order = ", ".join(f"{identifier(key)} ASC NULLS LAST" for key in keys)
                    rewrite_at = time.perf_counter()
                    connection.execute("BEGIN")
                    # Retain the original table definition and dependent views.
                    connection.execute(f"CREATE TEMP TABLE advisor_sorted AS SELECT * FROM {target} ORDER BY {order}")
                    connection.execute(f"DELETE FROM {target}")
                    connection.execute(f"INSERT INTO {target} SELECT * FROM advisor_sorted ORDER BY {order}")
                    connection.execute("DROP TABLE advisor_sorted")
                    connection.execute("COMMIT")
                    connection.execute(f"ANALYZE {target}")
                    connection.execute("CHECKPOINT")
                    rewrite_seconds = time.perf_counter() - rewrite_at
            # Validation is read-only, after closing/checkpointing the writer.
            validation_at = time.perf_counter()
            with duckdb.connect(str(destination), read_only=True) as connection:
                connection.execute("SET threads=1")
                connection.execute("SET memory_limit=?", [memory_limit])
                connection.execute("SET temp_directory=?", [str(stage / "spill")])
                if catalog(connection) != before_catalog:
                    raise IntegrityError("Logical table/view/index definitions changed")
                for schema, name in sorted(tables):
                    actual = connection.execute(f"SELECT count(*) FROM {identifier(schema)}.{identifier(name)}").fetchone()[0]
                    if actual != counts[f"{schema}.{name}"]:
                        raise IntegrityError(f"Row count changed: {schema}.{name}")
                connection.execute("ATTACH ? AS advisor_source (READ_ONLY)", [str(source)])
                equivalence = verify_target(connection, table)
            validation_seconds = time.perf_counter() - validation_at
            if database_identity(source) != identity:
                raise IntegrityError("Source database changed during candidate construction")
            final_identity = database_identity(destination)
            final_identity["path"] = str(output_dir / "layout.duckdb")
            code = sorted(Path(__file__).parent.glob("*.py"))
            result = {
                "phase": "layout_build", "created_at": utc_now(), "candidate": candidate,
                "source_run_dir": str(run_dir), "source_manifest_sha256": digest(manifest),
                "source_database": identity, "database": final_identity,
                "vote_report_sha256": file_hash(report_path), "shortlist_sha256": file_hash(shortlist_path),
                "builder_code_sha256": digest({path.name: file_hash(path) for path in code}),
                "duckdb_version": duckdb.__version__,
                "settings": {"threads": 1, "memory_limit": memory_limit, "preserve_insertion_order": True},
                "timings_seconds": {"copy": copy_seconds, "rewrite_analyze_checkpoint": rewrite_seconds,
                                    "validation": validation_seconds, "total": time.perf_counter() - started},
                "validation": {"catalog_equal": True, "table_row_counts": counts, "target_bag": equivalence,
                               "other_tables": "Untouched in a SHA256-verified whole-database copy; row counts checked"},
                "measured": False, "recommended_layout": None,
                "limitations": ["Ordered insertion requested; pruning and speedup require measurement",
                                "File copy and delete/insert retain allocator history; file bytes are not a compact-layout storage estimate",
                                "Exact table equality is not independent validation of benchmark query answers"],
            }
            shutil.rmtree(stage / "spill", ignore_errors=True)
            with destination.open("rb") as database_file:
                os.fsync(database_file.fileno())
            atomic_json(stage / "build.json", result)
            os.rename(stage, output_dir)
            sync_directory(output_dir.parent)
    return result
