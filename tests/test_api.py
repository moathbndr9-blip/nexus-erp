from fastapi.testclient import TestClient

from app.main import create_app


def make_client():
    app = create_app("sqlite://", seed_demo=True)
    return TestClient(app)


def login(client: TestClient):
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    response = client.post("/api/auth/login", json={"email": "admin@nexus.local", "password": "ChangeMe123!"})
    assert response.status_code == 200
    return {"X-CSRF-Token": csrf}


def test_health_and_authentication():
    with make_client() as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/dashboard").status_code == 401
        headers = login(client)
        assert client.get("/api/auth/me").json()["role"] == "owner"
        assert client.get("/api/dashboard").status_code == 200
        assert client.post("/api/auth/logout", headers=headers).status_code == 200
        assert client.get("/api/dashboard").status_code == 401


def test_product_sale_stock_and_csv_export():
    with make_client() as client:
        headers = login(client)
        products = client.get("/api/products").json()
        product = next(p for p in products if p["sku"] == "NXS-001")
        before = product["stock_quantity"]
        sale = client.post("/api/sales", headers=headers, json={
            "items": [{"product_id": product["id"], "quantity": 2}],
            "discount": "5.00", "tax_rate": "15.00",
        })
        assert sale.status_code == 201, sale.text
        assert float(sale.json()["total"]) == 129.95
        updated = next(p for p in client.get("/api/products").json() if p["id"] == product["id"])
        assert updated["stock_quantity"] == before - 2
        exported = client.get("/api/export/sales.csv")
        assert exported.status_code == 200
        assert sale.json()["invoice_number"] in exported.text


def test_sale_rejects_overselling_without_partial_stock_change():
    with make_client() as client:
        headers = login(client)
        product = next(p for p in client.get("/api/products").json() if p["sku"] == "NXS-003")
        before = product["stock_quantity"]
        response = client.post("/api/sales", headers=headers, json={
            "items": [{"product_id": product["id"], "quantity": before + 1}]
        })
        assert response.status_code == 422
        after = next(p for p in client.get("/api/products").json() if p["id"] == product["id"])
        assert after["stock_quantity"] == before


def test_purchase_receipt_increases_stock_and_records_movement():
    with make_client() as client:
        headers = login(client)
        product = next(p for p in client.get("/api/products").json() if p["sku"] == "NXS-002")
        before = product["stock_quantity"]
        response = client.post("/api/purchases", headers=headers, json={
            "items": [{"product_id": product["id"], "quantity": 12, "unit_cost": "111.25"}]
        })
        assert response.status_code == 201, response.text
        after = next(p for p in client.get("/api/products").json() if p["id"] == product["id"])
        assert after["stock_quantity"] == before + 12
        assert client.get("/api/stock/movements").status_code == 200


def test_csrf_required_for_mutations():
    with make_client() as client:
        login(client)
        response = client.post("/api/customers", json={"name": "No CSRF"})
        assert response.status_code == 403


def test_reports_and_expense_creation():
    with make_client() as client:
        headers = login(client)
        response = client.post("/api/expenses", headers=headers, json={
            "category": "Utilities", "description": "Internet", "amount": "250.00", "expense_date": "2026-12-17"
        })
        assert response.status_code == 201
        report = client.get("/api/reports/summary?start_date=2026-12-01&end_date=2026-12-31")
        assert report.status_code == 200
        assert float(report.json()["expenses"]) == 250.0


def test_create_product_and_audit_log():
    with make_client() as client:
        headers = login(client)
        response = client.post("/api/products", headers=headers, json={
            "sku": "NXS-NEW", "name": "Desk Lamp", "category": "Office",
            "cost_price": "30.00", "selling_price": "65.00",
            "stock_quantity": 9, "reorder_level": 3,
        })
        assert response.status_code == 201, response.text
        product = response.json()
        assert product["stock_quantity"] == 9
        movements = client.get("/api/stock/movements").json()
        assert any(m["product"] == "Desk Lamp" and m["quantity_delta"] == 9 for m in movements)
        audit = client.get("/api/audit").json()
        assert any(a["action"] == "product.created" and a["entity_id"] == str(product["id"]) for a in audit)


def test_customer_and_supplier_directories():
    with make_client() as client:
        headers = login(client)
        customer = client.post("/api/customers", headers=headers, json={
            "name": "Aisha Trading", "email": "aisha@example.test", "phone": "0501234567", "notes": "VIP"
        })
        supplier = client.post("/api/suppliers", headers=headers, json={
            "name": "Eastern Wholesale", "email": "orders@example.test", "phone": "0551234567"
        })
        assert customer.status_code == 201
        assert supplier.status_code == 201
        assert any(x["name"] == "Aisha Trading" for x in client.get("/api/customers").json())
        assert any(x["name"] == "Eastern Wholesale" for x in client.get("/api/suppliers").json())


def test_product_validation_and_duplicate_sku():
    with make_client() as client:
        headers = login(client)
        duplicate = client.post("/api/products", headers=headers, json={
            "sku": "NXS-001", "name": "Duplicate SKU", "category": "Test",
            "cost_price": "1.00", "selling_price": "2.00",
            "stock_quantity": 1, "reorder_level": 0,
        })
        assert duplicate.status_code == 409
        invalid = client.post("/api/products", headers=headers, json={
            "sku": "BAD-1", "name": "Negative Stock", "category": "Test",
            "cost_price": "1.00", "selling_price": "2.00",
            "stock_quantity": -1, "reorder_level": 0,
        })
        assert invalid.status_code == 422
