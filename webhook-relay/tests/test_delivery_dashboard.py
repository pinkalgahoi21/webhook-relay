import uuid

from app.models.delivery import Delivery
from app.models.endpoint import Endpoint
from app.models.event import Event
from app.security.encryption import encrypt_secret


def test_summary_counts_beyond_page_limit_and_filters_by_tenant(client, create_account, db_session):
    owner = create_account("summary-owner@example.com")
    other = create_account("summary-other@example.com")
    owner_id = uuid.UUID(owner["id"])
    endpoints = [
        Endpoint(
            account_id=owner_id,
            url=f"https://example.com/hook/{idx}",
            secret_encrypted=encrypt_secret("whsec_test"),
            event_types=[],
            status="active",
        )
        for idx in range(105)
    ]
    event = Event(account_id=owner_id, type="test.event", payload={}, idempotency_key="summary")
    db_session.add_all([*endpoints, event])
    db_session.flush()
    db_session.add_all([Delivery(account_id=owner_id, event_id=event.id, endpoint_id=ep.id, status="succeeded") for ep in endpoints])
    db_session.commit()
    summary = client.get("/deliveries/summary", headers=owner["headers"])
    assert summary.status_code == 200
    assert summary.json() == {"succeeded": 105, "pending": 0, "in_flight": 0, "dead": 0}
    assert client.get("/deliveries/summary", headers=other["headers"]).json()["succeeded"] == 0
    assert len(client.get("/deliveries", headers=owner["headers"], params={"event_id": str(event.id), "limit": 100}).json()) == 100
    assert client.get("/deliveries", headers=other["headers"], params={"event_id": str(event.id)}).json() == []
    assert client.get("/deliveries", headers=owner["headers"], params={"event_id": str(uuid.uuid4())}).json() == []


def test_endpoint_dashboard_uses_live_breaker_state(client, create_account, db_session, fake_redis):
    owner = create_account("breaker-dashboard@example.com")
    endpoint = Endpoint(account_id=uuid.UUID(owner["id"]), url="https://example.com/hook",
                        secret_encrypted=encrypt_secret("whsec_test"), event_types=[], status="active")
    db_session.add(endpoint)
    db_session.commit()
    fake_redis.setex(f"cb:fail:{endpoint.id}", 600, 5)
    fake_redis.setex(f"cb:open:{endpoint.id}", 60, 1)
    response = client.get(f"/endpoints/{endpoint.id}", headers=owner["headers"])
    assert response.json()["consecutive_failures"] == 5
    assert response.json()["paused_until"] is not None
    assert client.get("/endpoints", headers=owner["headers"]).json()[0]["consecutive_failures"] == 5
    fake_redis.delete(f"cb:fail:{endpoint.id}", f"cb:open:{endpoint.id}")
    response = client.get(f"/endpoints/{endpoint.id}", headers=owner["headers"])
    assert response.json()["consecutive_failures"] == 0
    assert response.json()["paused_until"] is None
