import importlib

from fastapi.testclient import TestClient


def test_health_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'risk_alerts.db'}")

    import app.main as main

    main = importlib.reload(main)
    client = TestClient(main.app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
