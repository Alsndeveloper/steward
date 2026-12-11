import importlib

import agentdesk.config as config
from agentdesk.config import Workspace


def test_workspace_create_makes_all_folders(tmp_path):
    ws = Workspace(tmp_path / "ws").create()
    assert all(p.is_dir() for p in (ws.root, ws.inputs, ws.outputs, ws.outbox))


def test_database_lives_outside_inputs_and_outputs(tmp_path):
    ws = Workspace(tmp_path / "ws")
    assert ws.db_path.parent == ws.root


def test_workspace_env_path_is_made_absolute(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTDESK_WORKSPACE", "relative-ws")
    try:
        reloaded = importlib.reload(config)
        assert reloaded.DEFAULT_WORKSPACE.root == tmp_path.resolve() / "relative-ws"
    finally:
        monkeypatch.delenv("AGENTDESK_WORKSPACE")
        importlib.reload(config)
