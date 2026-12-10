"""Optional DataLad adapter for pinned public repository revisions."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from ..core.files import safe_relative
from .urls import datalad_repository


class DataLad:
    """Retrieve selected repository files using local DataLad tools."""

    def __init__(self, cache):
        """Choose where pinned repository checkouts will be cached."""
        self.cache = Path(cache)

    @staticmethod
    def _run(args, cancelled):
        """Run a DataLad or Git command while observing cancellation."""
        if cancelled():
            raise InterruptedError("DataLad operation cancelled")
        with tempfile.TemporaryFile() as log:
            with subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT) as process:
                while True:
                    try:
                        status = process.wait(timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        if cancelled():
                            process.terminate()
                            try:
                                process.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
                            raise InterruptedError("DataLad operation cancelled")
            if status:
                log.seek(0, 2)
                log.seek(max(0, log.tell() - 3000))
                raise OSError(log.read().decode("utf-8", errors="replace"))

    def get(self, url, commit, relative, cancelled):
        """Fetch one file; the cache is keyed by exact repository and commit."""
        owner, repository = datalad_repository(url)
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("DataLad requires an exact Git commit")
        safe_relative(relative)
        datalad, git = shutil.which("datalad"), shutil.which("git")
        if not datalad or not git or not shutil.which("git-annex"):
            raise OSError("Install DataLad, Git and git-annex to retrieve RBC repository data")
        repo = self.cache / owner / repository / commit
        if not repo.exists():
            repo.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".clone-", dir=repo.parent) as stage:
                checkout = Path(stage) / "repository"
                self._run([datalad, "clone", url, str(checkout)], cancelled)
                self._run([git, "-C", str(checkout), "checkout", "--detach", commit], cancelled)
                checkout.rename(repo)
        try:
            actual = subprocess.check_output(
                [git, "-C", str(repo), "rev-parse", "HEAD"], text=True
            ).strip()
        except subprocess.CalledProcessError as exc:
            raise OSError("Cannot verify DataLad repository revision") from exc
        if actual != commit:
            raise ValueError("DataLad cache revision changed")
        self._run([datalad, "get", "-d", str(repo), "--", relative], cancelled)
        source = repo / relative
        if not source.is_file() or repo.resolve() not in source.resolve().parents:
            raise ValueError("DataLad did not retrieve local file content")
        return source
