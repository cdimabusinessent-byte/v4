"""The hosting platform probes /health from the private network.

That request carries the Machine's own address as the Host header, which the
strict host check rejects with 400. This is the reason a Fly deploy reports
"timeout reached waiting for health checks to pass".
"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.trusted_host import PlatformProbeTrustedHostMiddleware

MACHINE_ADDRESS = "fdaa:147:a8f:a7b:505:cf50:649a:2"


def build_client() -> TestClient:
    app = FastAPI()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/")
    def root() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(
        PlatformProbeTrustedHostMiddleware,
        allowed_hosts=["beacon-go4wealth.fly.dev"],
    )
    return TestClient(app)


def test_health_answers_the_probe_with_the_machine_address_as_host():
    response = build_client().get("/health", headers={"host": f"[{MACHINE_ADDRESS}]"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_other_paths_still_refuse_an_unknown_host():
    response = build_client().get("/", headers={"host": f"[{MACHINE_ADDRESS}]"})

    assert response.status_code == 400


def test_a_trusted_host_still_reaches_every_path():
    client = build_client()

    assert client.get("/", headers={"host": "beacon-go4wealth.fly.dev"}).status_code == 200
