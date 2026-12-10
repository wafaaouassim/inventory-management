"""
Tests for restocking API endpoints (recommendations and restock orders).
"""
import pytest


class TestRestockRecommendations:
    """Test suite for the restocking recommendation endpoint."""

    def test_recommendations_structure(self, client):
        """Test the response shape and line fields."""
        response = client.get("/api/restocking/recommendations?budget=5000")
        assert response.status_code == 200

        data = response.json()
        for field in ("budget", "total", "remaining", "lines"):
            assert field in data
        assert len(data["lines"]) > 0

        for line in data["lines"]:
            for field in ("sku", "name", "quantity", "unit_cost", "line_total", "lead_time_days"):
                assert field in line
            assert isinstance(line["quantity"], int)
            assert line["quantity"] > 0
            assert line["lead_time_days"] > 0

    @pytest.mark.parametrize("budget", [100, 1000, 5000, 20000, 100000])
    def test_recommendations_never_exceed_budget(self, client, budget):
        """Test that the recommended total stays within the budget."""
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()

        assert data["total"] <= budget
        assert abs(data["total"] + data["remaining"] - budget) < 0.01
        line_sum = sum(line["line_total"] for line in data["lines"])
        assert abs(line_sum - data["total"]) < 0.01

    def test_zero_budget_returns_no_lines(self, client):
        """Test that a zero budget recommends nothing."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["lines"] == []
        assert data["total"] == 0

    def test_missing_budget_defaults_to_zero(self, client):
        """Test that omitting the budget behaves like a zero budget."""
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 200
        assert response.json()["lines"] == []

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget is a bad request."""
        response = client.get("/api/restocking/recommendations?budget=-5")
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_only_items_with_shortfall_are_recommended(self, client):
        """Test that items already covering their forecast are skipped."""
        forecasts = {f["item_sku"]: f["forecasted_demand"] for f in client.get("/api/demand").json()}
        stock = {i["sku"]: i["quantity_on_hand"] for i in client.get("/api/inventory").json()}

        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert len(data["lines"]) > 0
        for line in data["lines"]:
            shortfall = forecasts[line["sku"]] - stock[line["sku"]]
            assert shortfall > 0
            # Never order more than the shortfall
            assert line["quantity"] <= shortfall

    def test_most_urgent_item_is_first(self, client):
        """Test that lines are ordered by lowest stock cover first."""
        forecasts = {f["item_sku"]: f["forecasted_demand"] for f in client.get("/api/demand").json()}
        stock = {i["sku"]: i["quantity_on_hand"] for i in client.get("/api/inventory").json()}

        lines = client.get("/api/restocking/recommendations?budget=1000000").json()["lines"]
        covers = [stock[l["sku"]] / forecasts[l["sku"]] for l in lines]
        assert covers == sorted(covers)


class TestRestockOrders:
    """Test suite for submitting and listing restock orders."""

    def _order_payload(self, client, budget=5000):
        lines = client.get(f"/api/restocking/recommendations?budget={budget}").json()["lines"]
        return {"budget": budget, "lines": [{"sku": l["sku"], "quantity": l["quantity"]} for l in lines]}

    def test_create_order(self, client):
        """Test placing an order returns 201 with computed totals and lead time."""
        payload = self._order_payload(client)
        response = client.post("/api/restock-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["id"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert len(order["lines"]) == len(payload["lines"])
        assert abs(order["total"] - sum(l["line_total"] for l in order["lines"])) < 0.01
        # Order arrives when its slowest line arrives
        assert order["lead_time_days"] == max(l["lead_time_days"] for l in order["lines"])
        assert order["expected_delivery_date"] > order["created_at"][:10]

    def test_client_cannot_override_prices(self, client):
        """Test that totals come from server-side unit costs, not the request."""
        inventory = {i["sku"]: i for i in client.get("/api/inventory").json()}
        sku = "WDG-001"
        response = client.post(
            "/api/restock-orders",
            json={"budget": 100000, "lines": [{"sku": sku, "quantity": 2, "unit_cost": 0.01}]},
        )
        assert response.status_code == 201
        assert abs(response.json()["total"] - 2 * inventory[sku]["unit_cost"]) < 0.01

    def test_empty_order_rejected(self, client):
        """Test that an order without lines is rejected."""
        response = client.post("/api/restock-orders", json={"budget": 1000, "lines": []})
        assert response.status_code == 400
        assert "detail" in response.json()

    def test_non_positive_quantity_rejected(self, client):
        """Test that zero or negative quantities are rejected."""
        for quantity in (0, -3):
            response = client.post(
                "/api/restock-orders",
                json={"budget": 1000, "lines": [{"sku": "WDG-001", "quantity": quantity}]},
            )
            assert response.status_code == 400

    def test_unknown_sku_rejected(self, client):
        """Test that an unknown SKU is rejected."""
        response = client.post(
            "/api/restock-orders",
            json={"budget": 1000, "lines": [{"sku": "NOPE-999", "quantity": 1}]},
        )
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    def test_over_budget_rejected(self, client):
        """Test that an order costing more than its budget is rejected and not stored."""
        response = client.post(
            "/api/restock-orders",
            json={"budget": 1, "lines": [{"sku": "WDG-001", "quantity": 5}]},
        )
        assert response.status_code == 400
        assert "budget" in response.json()["detail"].lower()
        assert client.get("/api/restock-orders").json() == []

    def test_invalid_body_returns_validation_error(self, client):
        """Test that a malformed body returns 422."""
        response = client.post("/api/restock-orders", json={"lines": []})
        assert response.status_code == 422

    def test_list_orders_newest_first(self, client):
        """Test that submitted orders are listed newest first."""
        assert client.get("/api/restock-orders").json() == []

        first = client.post("/api/restock-orders", json=self._order_payload(client)).json()
        second = client.post("/api/restock-orders", json=self._order_payload(client, 2000)).json()

        listed = client.get("/api/restock-orders").json()
        assert [o["id"] for o in listed] == [second["id"], first["id"]]
