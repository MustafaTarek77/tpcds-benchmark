"""Freeze workloads and coordinate recoverable read-only query trials."""

import csv
import importlib.metadata
import io
import json
import math
import os
import platform
import re
import signal
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

from .storage import (
    IntegrityError, Journal, atomic_bytes, atomic_json, digest, file_hash,
    run_lock, sync_directory, utc_now,
)
from .worker import Worker


FAILURES = {"ERROR", "TIMEOUT", "WORKER_CRASH"}


class StopToken:
    def __init__(self):
        self.requested = False

    def handle(self, *_):
        # Raise only at coordinator checkpoints, never inside a durable save.
        self.requested = True

    def check(self):
        if self.requested:
            raise KeyboardInterrupt


def runtime_identity():
    versions = {}
    for name in ("duckdb", "benchbox"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    try:
        provenance = importlib.metadata.distribution("benchbox").read_text("direct_url.json")
        versions["benchbox_source"] = json.loads(provenance) if provenance else None
    except importlib.metadata.PackageNotFoundError:
        versions["benchbox_source"] = None
    code_files = sorted(Path(__file__).parent.glob("*.py"))
    code_files.append(Path(__file__).parent.parent / "run_benchmark.py")
    return {
        "python": platform.python_version(), "platform": platform.platform(),
        "packages": versions,
        "runner_code_sha256": digest({p.name: file_hash(p) for p in code_files}),
    }


def database_identity(database):
    database = Path(database).resolve(strict=True)
    wal = Path(str(database) + ".wal")
    if wal.exists() and wal.stat().st_size:
        raise IntegrityError("Database has a nonempty WAL; checkpoint it before preparing/resuming")
    return {"path": str(database), "bytes": database.stat().st_size, "sha256": file_hash(database)}


def validate_settings(settings):
    for name in ("timeout_seconds", "startup_timeout_seconds"):
        value = settings[name]
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if settings["threads"] < 1 or settings["trials"] < 1 or settings["warmups"] < 0:
        raise ValueError("Threads/trials must be positive and warmups must be nonnegative")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?\s*(?:KB|MB|GB|TB)", settings["memory_limit"], re.I):
        raise ValueError("Use a bounded memory limit such as 4GB or 512MB")
    if settings["mode"] not in {"coverage", "performance"}:
        raise ValueError("Unknown execution mode")


def prepare(run_dir, database, queries, settings, workload_source):
    import duckdb

    run_dir = Path(run_dir).resolve()
    if run_dir.exists():
        raise IntegrityError("Run directory already exists; choose a new run ID")
    validate_settings(settings)
    if not queries or len({q["id"] for q in queries}) != len(queries):
        raise ValueError("Workload must contain uniquely identified queries")
    for query in queries:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", query["id"]):
            raise ValueError("Query IDs may contain only letters, digits, underscores, dots and hyphens")
        statements = duckdb.extract_statements(query["sql"])
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise ValueError(f"Query {query['id']} must be exactly one SELECT statement")
    identity = database_identity(database)
    with duckdb.connect(identity["path"], read_only=True, config={
        "threads": settings["threads"], "memory_limit": settings["memory_limit"],
    }):
        pass
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{run_dir.name}.prepare-", dir=run_dir.parent) as temporary:
        stage = Path(temporary)
        (stage / "workload").mkdir()
        frozen = []
        for index, query in enumerate(queries):
            relative = f"workload/{index + 1:04d}-{query['id']}.sql"
            atomic_bytes(stage / relative, query["sql"].encode())
            frozen.append({"id": query["id"], "path": relative, "sha256": file_hash(stage / relative)})
        manifest = {
            "schema_version": 1, "run_id": run_dir.name, "created_at": utc_now(),
            "database": identity, "runtime": runtime_identity(), "settings": settings,
            "workload_source": workload_source, "queries": frozen,
            "parameter_policy": "Frozen SQL is identical across warmups, trials and retries",
            "cache_policy": "No OS cache flush; one persistent worker until error, timeout or interruption",
            "timing_policy": "Worker execute and fetch-to-completion; startup, journal IO and IPC excluded from elapsed_ms",
            "timeout_policy": "Coordinator dispatch-to-response deadline; startup has a separate deadline",
        }
        atomic_json(stage / "manifest.json", manifest)
        journal = Journal(stage)
        journal.append("prepared", manifest_sha256=digest(manifest))
        write_reports(stage, manifest, journal)
        os.rename(stage, run_dir)
        sync_directory(run_dir.parent)
    return manifest


def schedule(manifest):
    return [
        {"task_id": f"{phase}:{trial}:{query['id']}", "phase": phase, "trial": trial, "query_id": query["id"]}
        for phase, repetitions in (("warmup", manifest["settings"]["warmups"]), ("measurement", manifest["settings"]["trials"]))
        for trial in range(1, repetitions + 1)
        for query in manifest["queries"]
    ]


def attempts(journal):
    history = {}
    for event in journal.events:
        if event["event"] == "attempt_started":
            if event["attempt_id"] in history:
                raise IntegrityError("Duplicate attempt ID")
            history[event["attempt_id"]] = {**event, "started_at": event["timestamp"], "finished_at": None, "status": "RUNNING"}
        elif event["event"] == "attempt_finished":
            if event["attempt_id"] not in history or history[event["attempt_id"]]["status"] != "RUNNING":
                raise IntegrityError("Outcome without a unique unfinished attempt")
            history[event["attempt_id"]].update(event)
            history[event["attempt_id"]]["finished_at"] = event["timestamp"]
    return list(history.values())


def write_reports(run_dir, manifest, journal):
    history = attempts(journal)
    latest = {attempt["task_id"]: attempt for attempt in history}
    tasks = [{**task, "status": latest.get(task["task_id"], {}).get("status", "PENDING")} for task in schedule(manifest)]
    all_success = all(task["status"] == "SUCCESS" for task in tasks)
    invocations = [event for event in journal.events if event["event"] == "invocation_started"]
    segments = [event for event in journal.events if event["event"] == "segment_started"]
    finished_invocations = {event["invocation_id"] for event in journal.events if event["event"] == "invocation_finished"}
    uninterrupted = (
        all_success and len(invocations) == 1 and invocations[0]["action"] == "run"
        and len(segments) == 1 and all(attempt["status"] == "SUCCESS" for attempt in history)
        and any(event["event"] == "invocation_finished" and event["status"] == "COMPLETED" for event in journal.events)
    )
    report = {
        "run_id": manifest["run_id"], "manifest_sha256": digest(manifest),
        "journal_sequence": len(journal.events), "tasks": tasks,
        "latest_status_counts": dict(Counter(task["status"] for task in tasks)),
        "attempt_status_counts": dict(Counter(attempt["status"] for attempt in history)),
        "attempt_count": len(history), "all_tasks_successful": all_success,
        "mode": manifest["settings"]["mode"], "uninterrupted": uninterrupted,
        "eligible_for_uninterrupted_performance_comparison": manifest["settings"]["mode"] == "performance" and uninterrupted,
        "eligibility_scope": "Structural execution checks only; no proof of answer correctness or controlled OS cache state",
        "worker_segments": len(segments), "invocations": len(invocations),
        "active_invocation_ids": [event["invocation_id"] for event in invocations if event["invocation_id"] not in finished_invocations],
        "last_invocation_status": next((event["status"] for event in reversed(journal.events) if event["event"] == "invocation_finished"), None),
        "pending_partial_journal_tail": journal.partial_tail,
    }
    if run_dir is not None:
        run_dir = Path(run_dir)
        atomic_json(run_dir / "state.json", report)
        atomic_json(run_dir / "report.json", report)
        fields = ["attempt_id", "task_id", "phase", "trial", "query_id", "action", "invocation_id", "segment_id", "started_at", "finished_at", "status", "elapsed_ms", "dispatch_wall_ms", "timeout_seconds", "rows", "error"]
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(history)
        atomic_bytes(run_dir / "attempts.csv", output.getvalue().encode())
    return report


def load_run(run_dir, verify_runtime=True):
    run_dir = Path(run_dir).resolve(strict=True)
    manifest = json.loads((run_dir / "manifest.json").read_text())
    if manifest["schema_version"] != 1:
        raise IntegrityError("Unsupported manifest schema")
    journal = Journal(run_dir)
    if not journal.events or journal.events[0]["event"] != "prepared" or journal.events[0]["manifest_sha256"] != digest(manifest):
        raise IntegrityError("Manifest differs from the prepared journal fingerprint")
    if verify_runtime:
        if manifest["runtime"] != runtime_identity():
            raise IntegrityError("Runner code, Python, platform or engine/upstream version changed; prepare a new run")
        if manifest["database"] != database_identity(manifest["database"]["path"]):
            raise IntegrityError("Database fingerprint changed; prepare a new run")
    queries = {}
    for query in manifest["queries"]:
        path = (run_dir / query["path"]).resolve(strict=True)
        if not path.is_relative_to(run_dir / "workload") or file_hash(path) != query["sha256"]:
            raise IntegrityError(f"Frozen SQL changed: {query['id']}")
        queries[query["id"]] = path.read_text()
    return manifest, journal, queries


def execute(run_dir, action, retry_queries=None, timeout_override=None):
    run_dir = Path(run_dir).resolve(strict=True)
    with run_lock(run_dir):
        manifest, journal, queries = load_run(run_dir)
        if journal.partial_tail:
            journal = Journal(run_dir, repair=True)
        started_before = any(event["event"] == "invocation_started" for event in journal.events)
        if action == "run" and started_before:
            raise IntegrityError("Run already started; use resume or retry")
        if action != "run" and not started_before:
            raise IntegrityError("Run has not started; use run")
        for attempt in attempts(journal):
            if attempt["status"] == "RUNNING":
                journal.append("attempt_finished", attempt_id=attempt["attempt_id"], status="INTERRUPTED", elapsed_ms=None, rows=None, error="Previous coordinator stopped before committing an outcome")
        finished = {event["invocation_id"] for event in journal.events if event["event"] == "invocation_finished"}
        for event in list(journal.events):
            if event["event"] == "invocation_started" and event["invocation_id"] not in finished:
                journal.append("invocation_finished", invocation_id=event["invocation_id"], status="INTERRUPTED", reason="Recovered after previous coordinator stopped")
        latest = {attempt["task_id"]: attempt for attempt in attempts(journal)}
        tasks = schedule(manifest)
        if action == "retry":
            if retry_queries and not set(retry_queries) <= set(queries):
                raise ValueError("Retry names must identify frozen query parts")
            selected = [task for task in tasks if latest.get(task["task_id"], {}).get("status") in FAILURES and (not retry_queries or task["query_id"] in retry_queries)]
        else:
            selected = [task for task in tasks if latest.get(task["task_id"], {}).get("status", "PENDING") in {"PENDING", "INTERRUPTED"}]
        settings = manifest["settings"]
        timeout = settings["timeout_seconds"] if timeout_override is None else timeout_override
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be finite and positive")
        if not selected:
            return write_reports(run_dir, manifest, journal)
        invocation = uuid.uuid4().hex
        journal.append("invocation_started", invocation_id=invocation, action=action, pid=os.getpid(), timeout_seconds=timeout, selected_task_ids=[task["task_id"] for task in selected])
        worker = None
        segment = None
        active = None
        invocation_status = "COMPLETED"
        stop = StopToken()
        previous_handlers = {sig: signal.signal(sig, stop.handle) for sig in (signal.SIGINT, signal.SIGTERM)}

        def log(message):
            line = f"{utc_now()} {message}"
            with (run_dir / "console.log").open("a") as output:
                output.write(line + "\n")
            print(line, flush=True)

        try:
            for task in selected:
                stop.check()
                if worker is None:
                    worker = Worker(manifest["database"]["path"], settings, stop.check)
                    segment = uuid.uuid4().hex
                    journal.append("segment_started", invocation_id=invocation, segment_id=segment, worker_pid=worker.process.pid, startup_ms=worker.startup_ms)
                stop.check()
                active = uuid.uuid4().hex
                journal.append("attempt_started", **task, attempt_id=active, action=action, invocation_id=invocation, segment_id=segment, timeout_seconds=timeout)
                write_reports(run_dir, manifest, journal)
                stop.check()
                outcome = worker.execute(queries[task["query_id"]], timeout, stop.check)
                journal.append("attempt_finished", attempt_id=active, **outcome)
                active = None
                write_reports(run_dir, manifest, journal)
                log(f"{task['task_id']} {outcome['status']} elapsed_ms={outcome['elapsed_ms']}")
                if outcome["status"] != "SUCCESS":
                    worker.close()
                    worker = None
                stop.check()
        except KeyboardInterrupt:
            invocation_status = "INTERRUPTED"
            log("Coordinator interrupted; completed attempts remain durable")
        except Exception as error:
            invocation_status = "ERROR"
            log(f"Coordinator error: {type(error).__name__}: {error}")
            raise
        finally:
            try:
                if worker is not None:
                    worker.close()
                if stop.requested:
                    invocation_status = "INTERRUPTED"
                if active is not None and any(a["attempt_id"] == active and a["status"] == "RUNNING" for a in attempts(journal)):
                    journal.append("attempt_finished", attempt_id=active, status="INTERRUPTED", elapsed_ms=None, rows=None, error=f"Coordinator ended with status {invocation_status}")
                journal.append("invocation_finished", invocation_id=invocation, status=invocation_status)
                report = write_reports(run_dir, manifest, journal)
            finally:
                for sig, handler in previous_handlers.items():
                    signal.signal(sig, handler)
        return report
