"""
Tests for the tasks and backlog purchase-order API endpoints.
"""
import pytest


class TestTaskEndpoints:
    """Test suite for task endpoints."""

    def test_get_tasks_empty_by_default(self, client):
        """Test that no API tasks exist initially."""
        response = client.get("/api/tasks")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_task(self, client):
        """Test creating a task returns 201 with an id that cannot collide with client mock tasks."""
        response = client.post(
            "/api/tasks",
            json={"title": "  Review stock  ", "priority": "high", "dueDate": "2026-12-20"},
        )
        assert response.status_code == 201

        task = response.json()
        assert task["title"] == "Review stock"
        assert task["priority"] == "high"
        assert task["dueDate"] == "2026-12-20"
        assert task["status"] == "pending"
        assert task["id"] >= 1000

    def test_create_task_blank_title(self, client):
        """Test that a blank title is rejected."""
        response = client.post("/api/tasks", json={"title": "   ", "dueDate": "2026-12-20"})
        assert response.status_code == 400

    def test_create_task_missing_due_date(self, client):
        """Test that a malformed body is a validation error."""
        response = client.post("/api/tasks", json={"title": "x"})
        assert response.status_code == 422

    def test_tasks_listed_newest_first(self, client):
        """Test that tasks are listed newest first."""
        first = client.post("/api/tasks", json={"title": "first", "dueDate": "2026-12-20"}).json()
        second = client.post("/api/tasks", json={"title": "second", "dueDate": "2026-12-21"}).json()
        assert second["id"] > first["id"]

        listed = client.get("/api/tasks").json()
        assert [t["id"] for t in listed] == [second["id"], first["id"]]

    def test_toggle_task(self, client):
        """Test toggling a task back and forth."""
        task = client.post("/api/tasks", json={"title": "t", "dueDate": "2026-12-20"}).json()

        toggled = client.patch(f"/api/tasks/{task['id']}")
        assert toggled.status_code == 200
        assert toggled.json()["status"] == "completed"

        toggled_back = client.patch(f"/api/tasks/{task['id']}")
        assert toggled_back.json()["status"] == "pending"

    def test_delete_task(self, client):
        """Test deleting a task."""
        task = client.post("/api/tasks", json={"title": "t", "dueDate": "2026-12-20"}).json()

        response = client.delete(f"/api/tasks/{task['id']}")
        assert response.status_code == 200
        assert client.get("/api/tasks").json() == []

    def test_toggle_and_delete_nonexistent_task(self, client):
        """Test 404 for unknown task ids."""
        for response in (client.patch("/api/tasks/99999"), client.delete("/api/tasks/99999")):
            assert response.status_code == 404
            assert "not found" in response.json()["detail"].lower()


class TestPurchaseOrderEndpoints:
    """Test suite for backlog purchase-order endpoints."""

    @staticmethod
    def _po_payload(backlog_item_id, **overrides):
        payload = {
            "backlog_item_id": backlog_item_id,
            "supplier_name": "Acme Supply",
            "quantity": 50,
            "unit_cost": 12.5,
            "expected_delivery_date": "2026-12-31",
            "notes": "rush",
        }
        payload.update(overrides)
        return payload

    @staticmethod
    def _unordered_backlog_item(client):
        items = client.get("/api/backlog").json()
        return next(i for i in items if not i["has_purchase_order"])

    def test_create_purchase_order(self, client):
        """Test creating a PO returns 201 and flags the backlog item."""
        item = self._unordered_backlog_item(client)

        response = client.post("/api/purchase-orders", json=self._po_payload(item["id"]))
        assert response.status_code == 201

        po = response.json()
        assert po["backlog_item_id"] == item["id"]
        assert po["status"] == "Pending"
        assert po["quantity"] == 50
        assert po["id"].startswith("PO-")

        updated = next(i for i in client.get("/api/backlog").json() if i["id"] == item["id"])
        assert updated["has_purchase_order"] is True
        assert updated["purchase_order_id"] == po["id"]

    def test_get_purchase_order_by_backlog_item(self, client):
        """Test fetching a PO by its backlog item id."""
        item = self._unordered_backlog_item(client)
        created = client.post("/api/purchase-orders", json=self._po_payload(item["id"])).json()

        response = client.get(f"/api/purchase-orders/{item['id']}")
        assert response.status_code == 200
        assert response.json()["id"] == created["id"]

    def test_duplicate_purchase_order_rejected(self, client):
        """Test that a backlog item can only have one PO."""
        item = self._unordered_backlog_item(client)
        client.post("/api/purchase-orders", json=self._po_payload(item["id"]))

        response = client.post("/api/purchase-orders", json=self._po_payload(item["id"]))
        assert response.status_code == 400

    def test_purchase_order_unknown_backlog_item(self, client):
        """Test 404 for an unknown backlog item."""
        response = client.post("/api/purchase-orders", json=self._po_payload("does-not-exist"))
        assert response.status_code == 404

    @pytest.mark.parametrize("overrides", [{"quantity": 0}, {"quantity": -5}, {"unit_cost": -1}, {"supplier_name": " "}])
    def test_purchase_order_invalid_values(self, client, overrides):
        """Test that bad quantities, costs and blank suppliers are rejected."""
        item = self._unordered_backlog_item(client)
        response = client.post("/api/purchase-orders", json=self._po_payload(item["id"], **overrides))
        assert response.status_code == 400

    def test_get_purchase_order_not_found(self, client):
        """Test 404 when a backlog item has no PO."""
        item = self._unordered_backlog_item(client)
        response = client.get(f"/api/purchase-orders/{item['id']}")
        assert response.status_code == 404
