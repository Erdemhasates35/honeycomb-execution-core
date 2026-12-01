import json

from orchestrator import control_plane as cp


def test_remote_control_plane_requires_bearer_token():
    assert cp.authorize_client("127.0.0.1", "", "") is True
    assert cp.authorize_client("10.0.0.8", "", "secret") is False
    assert cp.authorize_client("10.0.0.8", "Bearer wrong", "secret") is False
    assert cp.authorize_client("10.0.0.8", "Bearer secret", "secret") is True


def test_inventory_is_read_only_unless_persistence_is_requested(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "orchestrator").mkdir(parents=True)
    (root / "orchestrator" / "registry.json").write_text(
        json.dumps({"engines": ["existing"]}), encoding="utf-8"
    )
    (root / "example.py").write_text('"""sample"""\nprint("ok")\n', encoding="utf-8")
    monkeypatch.setattr(cp, "ROOT", root)
    monkeypatch.setattr(cp, "REGISTRY", root / "orchestrator" / "registry.json")

    cp.inventory()
    assert not (root / "runtime" / "inventory.json").exists()
    assert json.loads((root / "orchestrator" / "registry.json").read_text()) == {
        "engines": ["existing"]
    }

    cp.inventory(persist=True)
    assert (root / "runtime" / "inventory.json").is_file()
    assert isinstance(json.loads((root / "orchestrator" / "registry.json").read_text())["engines"], list)
