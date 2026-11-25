"""An isolated, persistent DuckDB reader with coordinator-enforced deadlines."""

import ctypes
import multiprocessing
import os
import signal
import sys
import time


def worker_main(connection, database, settings, expected_parent):
    # Linux also kills a busy worker when its coordinator is killed with SIGKILL.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if sys.platform != "linux":
        connection.send({"kind": "startup_error", "error": "The initial runner supports Linux only"})
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:
        connection.send({"kind": "startup_error", "error": "Could not arm worker parent-death cleanup"})
        return
    if os.getppid() != expected_parent:
        return
    try:
        import duckdb

        database_connection = duckdb.connect(database, read_only=True, config={
            "threads": settings["threads"], "memory_limit": settings["memory_limit"],
        })
        connection.send({"kind": "ready", "pid": os.getpid()})
    except Exception as error:
        connection.send({"kind": "startup_error", "error": f"{type(error).__name__}: {error}"})
        return
    try:
        while True:
            request = connection.recv()
            if request["kind"] == "stop":
                break
            connection.send({"kind": "started"})
            started = time.perf_counter()
            try:
                cursor = database_connection.execute(request["sql"])
                rows = 0
                while batch := cursor.fetchmany(8192):
                    rows += len(batch)
                response = {"status": "SUCCESS", "rows": rows, "error": None}
            except Exception as error:
                response = {"status": "ERROR", "rows": None, "error": f"{type(error).__name__}: {error}"}
            response.update(kind="finished", elapsed_ms=(time.perf_counter() - started) * 1000)
            connection.send(response)
    except (EOFError, BrokenPipeError):
        pass
    finally:
        database_connection.close()
        connection.close()


class Worker:
    def __init__(self, database, settings, check_stop=lambda: None):
        context = multiprocessing.get_context("spawn")
        self.connection, child = context.Pipe()
        self.process = context.Process(target=worker_main, args=(
            child, database, settings, os.getpid(),
        ), daemon=True)
        started = time.perf_counter()
        self.process.start()
        child.close()
        try:
            deadline = time.perf_counter() + settings["startup_timeout_seconds"]
            while not self.connection.poll(0.05):
                check_stop()
                if time.perf_counter() >= deadline:
                    raise RuntimeError("Worker startup deadline exceeded")
            check_stop()
            message = self.connection.recv()
            if message["kind"] != "ready":
                raise RuntimeError(message.get("error", "Worker did not become ready"))
            self.startup_ms = (time.perf_counter() - started) * 1000
        except BaseException:
            self.close()
            raise

    def execute(self, sql, timeout_seconds, check_stop=lambda: None):
        dispatched = time.perf_counter()
        deadline = dispatched + timeout_seconds
        try:
            self.connection.send({"kind": "query", "sql": sql})
            while True:
                check_stop()
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    self.close()
                    return {
                        "status": "TIMEOUT", "elapsed_ms": None, "rows": None,
                        "error": f"Query deadline exceeded ({timeout_seconds:g} seconds)",
                        "dispatch_wall_ms": (time.perf_counter() - dispatched) * 1000,
                    }
                if not self.connection.poll(min(remaining, 0.05)):
                    continue
                message = self.connection.recv()
                if message["kind"] == "finished":
                    message.pop("kind")
                    message["dispatch_wall_ms"] = (time.perf_counter() - dispatched) * 1000
                    return message
        except (EOFError, BrokenPipeError, ConnectionResetError, OSError) as error:
            self.close()
            return {
                "status": "WORKER_CRASH", "elapsed_ms": None, "rows": None,
                "error": f"Worker communication failed: {error}",
                "dispatch_wall_ms": (time.perf_counter() - dispatched) * 1000,
            }

    def close(self):
        if self.process.is_alive():
            try:
                self.connection.send({"kind": "stop"})
            except (OSError, BrokenPipeError):
                pass
            self.process.join(0.1)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(2)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(2)
        self.connection.close()
        if self.process.is_alive():
            raise RuntimeError("Worker could not be stopped; refusing to continue")
