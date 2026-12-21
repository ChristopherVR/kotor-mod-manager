"""The packaged backend can hold a copy of its log handle during teardown."""

import os
from contextlib import ExitStack
from unittest.mock import Mock

import pytest

from tools import smoke_backend


def test_child_log_handle_does_not_hide_startup_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(smoke_backend.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(smoke_backend.sys, "argv", ["smoke_backend.py", "backend"])
    with ExitStack() as child:
        def failed_start(args, *, stdout, **kwargs):
            # Keep the inherited handle open past the launcher's exit.
            child.callback(os.close, os.dup(stdout.fileno()))
            stdout.write("Backend startup failed\n")
            return Mock(returncode=1, poll=Mock(return_value=1))

        monkeypatch.setattr(smoke_backend.subprocess, "Popen", failed_start)
        with pytest.raises(RuntimeError, match="Packaged backend exited with 1"):
            smoke_backend.main()
        assert "Backend startup failed" in capsys.readouterr().err
        assert not list(tmp_path.glob("kotor-sidecar-check-*"))
    assert not list(tmp_path.iterdir())
