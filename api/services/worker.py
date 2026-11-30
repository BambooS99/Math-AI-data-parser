"""Runs solvers in a separate process, because some SymPy calls never return
and a thread can't be killed."""
import multiprocessing
import threading

from api import schemas

TIMEOUT_SECONDS = 8  # the frontend gives up after 60s in total
STARTUP_SECONDS = 60


def failed(solver_used: str, error: str) -> schemas.SolverResult:
    return schemas.SolverResult(solver_used=solver_used, success=False, error_message=error)


def _serve(connection):
    from api.services.problem_router import route_problem
    from api.services.rule_classifier import classify
    from api.solvers.parser import LimitError

    connection.send("ready")
    while True:
        try:
            job = connection.recv()
        except EOFError:
            return
        if isinstance(job, str):
            try:
                connection.send(classify(job))
            except LimitError as e:
                connection.send(failed("N/A", str(e)))
        else:
            connection.send(route_problem(job))


class SolverWorker:
    def __init__(self):
        self._lock = threading.Lock()
        self._process = None
        self._connection = None

    def _start(self):
        context = multiprocessing.get_context("spawn")
        self._connection, child = context.Pipe()
        self._process = context.Process(target=_serve, args=(child,), daemon=True)
        self._process.start()
        child.close()
        if not self._connection.poll(STARTUP_SECONDS):
            raise EOFError
        self._connection.recv()

    def stop(self):
        if self._process is not None:
            self._process.kill()
            self._process.join()
            self._connection.close()
        self._process = self._connection = None

    def warm_up(self):
        with self._lock:
            if self._process is None:
                self._start()

    def classify(self, message: str) -> schemas.ClassificationResult | schemas.SolverResult | None:
        """None means no rule matched. A SolverResult means the problem can't be attempted."""
        return self._run(message, "N/A")

    def solve(self, classification: schemas.ClassificationResult) -> schemas.SolverResult:
        return self._run(classification, classification.problem_type)

    def _run(self, job, name):
        with self._lock:
            try:
                if self._process is None or not self._process.is_alive():
                    self.stop()
                    self._start()
                self._connection.send(job)
                if self._connection.poll(TIMEOUT_SECONDS):
                    return self._connection.recv()
                error = "That problem is taking too long to solve. Try a simpler version."
            except (EOFError, OSError):
                error = "The solver ran into a problem with that one. Try a simpler version."
            self.stop()
        return failed(name, error)
