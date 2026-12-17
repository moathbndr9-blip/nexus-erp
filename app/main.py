from __future__ import annotations

import csv
import io
import secrets
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import models, schemas
from .config import settings
from .database import Base, build_engine, build_session_factory
from .security import create_access_token, hash_password, read_access_token, verify_password
from .services import audit, create_purchase, create_sale, dashboard_data, money


def create_app(database_url: str | None = None, seed_demo: bool | None = None) -> FastAPI:
    engine = build_engine(database_url or settings.database_url)
    SessionLocal = build_session_factory(engine)
    should_seed = (not settings.production) if seed_demo is None else seed_demo
    if settings.production and settings.secret_key.startswith("development-only"):
        raise RuntimeError("Set a unique NEXUS_SECRET_KEY before running in production")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        Base.metadata.create_all(bind=engine)
        if should_seed:
            with SessionLocal() as db:
                seed_database(db)
        yield
        engine.dispose()

    app = FastAPI(
        title="NexusERP API",
        version="1.0.0",
        description="Inventory, sales, purchasing, expenses and business analytics in one workspace.",
        lifespan=lifespan,
    )
    app.state.SessionLocal = SessionLocal
    app.state.engine = engine
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    def get_db(request: Request):
        db = request.app.state.SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def current_user(request: Request, db: Session = Depends(get_db)) -> models.User:
        token = request.cookies.get("nexus_session")
        if not token:
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
        user_id = read_access_token(token) if token else None
        user = db.get(models.User, user_id) if user_id else None
        if user is None or not user.is_active:
            raise HTTPException(status_code=401, detail="Authentication required")
        return user

    def roles(*allowed: str) -> Callable:
        def dependency(user: models.User = Depends(current_user)) -> models.User:
            if user.role not in allowed:
                raise HTTPException(status_code=403, detail="You do not have permission to perform this action")
            return user
        return dependency

    def csrf_protect(request: Request) -> None:
        cookie = request.cookies.get("nexus_csrf", "")
        header = request.headers.get("x-csrf-token", "")
        if not cookie or not header or not secrets.compare_digest(cookie, header):
            raise HTTPException(status_code=403, detail="CSRF token missing or invalid")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(static_dir / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "NexusERP", "version": "1.0.0"}

    @app.get("/api/auth/csrf")
    def get_csrf(response: Response):
        token = secrets.token_urlsafe(32)
        response.set_cookie("nexus_csrf", token, httponly=False, secure=settings.production,
                            samesite="lax", max_age=60 * 60 * 12, path="/")
        return {"csrf_token": token}

    @app.post("/api/auth/login")
    def login(payload: schemas.LoginInput, response: Response, db: Session = Depends(get_db)):
        user = db.scalar(select(models.User).where(func.lower(models.User.email) == payload.email.lower().strip()))
        if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Email or password is incorrect")
        token = create_access_token(user.id)
        response.set_cookie("nexus_session", token, httponly=True, secure=settings.production,
                            samesite="lax", max_age=settings.session_hours * 3600, path="/")
        return {"id": user.id, "name": user.name, "email": user.email, "role": user.role}

    @app.post("/api/auth/logout", dependencies=[Depends(csrf_protect)])
    def logout(response: Response, _user: models.User = Depends(current_user)):
        response.delete_cookie("nexus_session", path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: models.User = Depends(current_user)):
        return {"id": user.id, "name": user.name, "email": user.email, "role": user.role}

    @app.get("/api/dashboard")
    def dashboard(db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        return dashboard_data(db)

    @app.get("/api/products", response_model=list[schemas.ProductOut])
    def list_products(q: str = "", low_stock: bool = False, db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        stmt = select(models.Product).where(models.Product.is_active.is_(True))
        if q.strip():
            term = f"%{q.strip()}%"
            stmt = stmt.where((models.Product.name.ilike(term)) | (models.Product.sku.ilike(term)) | (models.Product.category.ilike(term)))
        if low_stock:
            stmt = stmt.where(models.Product.stock_quantity <= models.Product.reorder_level)
        return db.scalars(stmt.order_by(models.Product.name)).all()

    @app.post("/api/products", response_model=schemas.ProductOut, status_code=201, dependencies=[Depends(csrf_protect)])
    def create_product(payload: schemas.ProductInput, db: Session = Depends(get_db), user: models.User = Depends(roles("owner", "manager"))):
        if db.scalar(select(models.Product).where(func.lower(models.Product.sku) == payload.sku.lower())):
            raise HTTPException(status_code=409, detail="SKU already exists")
        product = models.Product(**payload.model_dump())
        db.add(product)
        db.flush()
        if product.stock_quantity:
            db.add(models.StockMovement(product_id=product.id, movement_type="opening", quantity_delta=product.stock_quantity,
                                        reference="OPENING", note="Opening stock", user_id=user.id))
        audit(db, user.id, "product.created", "product", product.id, product.name)
        db.commit()
        db.refresh(product)
        return product

    @app.put("/api/products/{product_id}", response_model=schemas.ProductOut, dependencies=[Depends(csrf_protect)])
    def update_product(product_id: int, payload: schemas.ProductInput, db: Session = Depends(get_db), user: models.User = Depends(roles("owner", "manager"))):
        product = db.get(models.Product, product_id)
        if product is None or not product.is_active:
            raise HTTPException(status_code=404, detail="Product not found")
        duplicate = db.scalar(select(models.Product).where(models.Product.sku == payload.sku, models.Product.id != product_id))
        if duplicate:
            raise HTTPException(status_code=409, detail="SKU already exists")
        old_stock = product.stock_quantity
        for key, value in payload.model_dump().items():
            setattr(product, key, value)
        delta = product.stock_quantity - old_stock
        if delta:
            db.add(models.StockMovement(product_id=product.id, movement_type="adjustment", quantity_delta=delta,
                                        reference="MANUAL", note="Manual stock adjustment", user_id=user.id))
        audit(db, user.id, "product.updated", "product", product.id, product.name)
        db.commit()
        db.refresh(product)
        return product

    @app.delete("/api/products/{product_id}", dependencies=[Depends(csrf_protect)])
    def archive_product(product_id: int, db: Session = Depends(get_db), user: models.User = Depends(roles("owner", "manager"))):
        product = db.get(models.Product, product_id)
        if product is None or not product.is_active:
            raise HTTPException(status_code=404, detail="Product not found")
        product.is_active = False
        audit(db, user.id, "product.archived", "product", product.id, product.name)
        db.commit()
        return {"ok": True}

    @app.get("/api/customers", response_model=list[schemas.CustomerOut])
    def list_customers(db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        return db.scalars(select(models.Customer).order_by(models.Customer.name)).all()

    @app.post("/api/customers", response_model=schemas.CustomerOut, status_code=201, dependencies=[Depends(csrf_protect)])
    def create_customer(payload: schemas.CustomerInput, db: Session = Depends(get_db), user: models.User = Depends(current_user)):
        customer = models.Customer(**payload.model_dump())
        db.add(customer)
        db.flush()
        audit(db, user.id, "customer.created", "customer", customer.id, customer.name)
        db.commit()
        db.refresh(customer)
        return customer

    @app.get("/api/suppliers", response_model=list[schemas.SupplierOut])
    def list_suppliers(db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        return db.scalars(select(models.Supplier).order_by(models.Supplier.name)).all()

    @app.post("/api/suppliers", response_model=schemas.SupplierOut, status_code=201, dependencies=[Depends(csrf_protect)])
    def create_supplier(payload: schemas.SupplierInput, db: Session = Depends(get_db), user: models.User = Depends(current_user)):
        supplier = models.Supplier(**payload.model_dump())
        db.add(supplier)
        db.flush()
        audit(db, user.id, "supplier.created", "supplier", supplier.id, supplier.name)
        db.commit()
        db.refresh(supplier)
        return supplier

    @app.get("/api/sales")
    def list_sales(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        sales = db.scalars(select(models.Sale).options(selectinload(models.Sale.customer), selectinload(models.Sale.items).selectinload(models.SaleItem.product))
                           .order_by(models.Sale.created_at.desc()).limit(limit)).all()
        return [{"id": s.id, "invoice_number": s.invoice_number,
                 "customer": s.customer.name if s.customer else "Walk-in customer",
                 "subtotal": str(s.subtotal), "discount": str(s.discount), "tax": str(s.tax), "total": str(s.total),
                 "status": s.status, "created_at": s.created_at.isoformat(),
                 "items": [{"product": i.product.name, "quantity": i.quantity, "unit_price": str(i.unit_price), "line_total": str(i.line_total)} for i in s.items]}
                for s in sales]

    @app.post("/api/sales", status_code=201, dependencies=[Depends(csrf_protect)])
    def post_sale(payload: schemas.SaleInput, db: Session = Depends(get_db), user: models.User = Depends(current_user)):
        try:
            sale = create_sale(db, user, payload)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": sale.id, "invoice_number": sale.invoice_number, "subtotal": str(sale.subtotal),
                "discount": str(sale.discount), "tax": str(sale.tax), "total": str(sale.total)}

    @app.get("/api/purchases")
    def list_purchases(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        purchases = db.scalars(select(models.Purchase).options(selectinload(models.Purchase.supplier), selectinload(models.Purchase.items).selectinload(models.PurchaseItem.product))
                               .order_by(models.Purchase.created_at.desc()).limit(limit)).all()
        return [{"id": p.id, "reference": p.reference, "supplier": p.supplier.name if p.supplier else "Unassigned supplier",
                 "total": str(p.total), "status": p.status, "created_at": p.created_at.isoformat(),
                 "items": [{"product": i.product.name, "quantity": i.quantity, "unit_cost": str(i.unit_cost), "line_total": str(i.line_total)} for i in p.items]}
                for p in purchases]

    @app.post("/api/purchases", status_code=201, dependencies=[Depends(csrf_protect)])
    def post_purchase(payload: schemas.PurchaseInput, db: Session = Depends(get_db), user: models.User = Depends(roles("owner", "manager"))):
        try:
            purchase = create_purchase(db, user, payload)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": purchase.id, "reference": purchase.reference, "total": str(purchase.total)}

    @app.get("/api/expenses")
    def list_expenses(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        rows = db.scalars(select(models.Expense).order_by(models.Expense.expense_date.desc(), models.Expense.id.desc()).limit(limit)).all()
        return [{"id": x.id, "category": x.category, "description": x.description, "amount": str(x.amount),
                 "expense_date": x.expense_date.isoformat()} for x in rows]

    @app.post("/api/expenses", status_code=201, dependencies=[Depends(csrf_protect)])
    def create_expense(payload: schemas.ExpenseInput, db: Session = Depends(get_db), user: models.User = Depends(current_user)):
        expense = models.Expense(**payload.model_dump(), user_id=user.id)
        db.add(expense)
        db.flush()
        audit(db, user.id, "expense.created", "expense", expense.id, expense.description)
        db.commit()
        return {"id": expense.id, "category": expense.category, "amount": str(expense.amount)}

    @app.get("/api/stock/movements")
    def stock_movements(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        rows = db.scalars(select(models.StockMovement).options(selectinload(models.StockMovement.product))
                          .order_by(models.StockMovement.created_at.desc()).limit(limit)).all()
        return [{"id": m.id, "product": m.product.name, "type": m.movement_type,
                 "quantity_delta": m.quantity_delta, "reference": m.reference,
                 "note": m.note, "created_at": m.created_at.isoformat()} for m in rows]

    @app.get("/api/reports/summary")
    def report_summary(start_date: date = Query(default_factory=lambda: date.today().replace(day=1)),
                       end_date: date = Query(default_factory=date.today),
                       db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        if end_date < start_date:
            raise HTTPException(status_code=422, detail="end_date must be on or after start_date")
        start_dt = datetime.combine(start_date, time.min)
        end_dt = datetime.combine(end_date + timedelta(days=1), time.min)
        sales = db.scalar(select(func.coalesce(func.sum(models.Sale.total), 0)).where(models.Sale.created_at >= start_dt, models.Sale.created_at < end_dt)) or 0
        expenses = db.scalar(select(func.coalesce(func.sum(models.Expense.amount), 0)).where(models.Expense.expense_date >= start_date, models.Expense.expense_date <= end_date)) or 0
        cogs_query = select(func.coalesce(func.sum(models.SaleItem.quantity * models.Product.cost_price), 0)).join(models.Product, models.Product.id == models.SaleItem.product_id).join(models.Sale, models.Sale.id == models.SaleItem.sale_id).where(models.Sale.created_at >= start_dt, models.Sale.created_at < end_dt)
        cogs = db.scalar(cogs_query) or 0
        top_products = db.execute(select(models.Product.name, func.sum(models.SaleItem.quantity).label("units"), func.sum(models.SaleItem.line_total).label("revenue"))
            .join(models.SaleItem, models.SaleItem.product_id == models.Product.id)
            .join(models.Sale, models.Sale.id == models.SaleItem.sale_id)
            .where(models.Sale.created_at >= start_dt, models.Sale.created_at < end_dt)
            .group_by(models.Product.id).order_by(func.sum(models.SaleItem.quantity).desc()).limit(5)).all()
        return {"start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
                "sales": str(money(sales)), "expenses": str(money(expenses)),
                "cost_of_goods": str(money(cogs)), "gross_profit": str(money(Decimal(str(sales)) - Decimal(str(cogs)))),
                "net_after_expenses": str(money(Decimal(str(sales)) - Decimal(str(cogs)) - Decimal(str(expenses)))),
                "top_products": [{"name": row.name, "units": int(row.units or 0), "revenue": str(money(row.revenue or 0))} for row in top_products]}

    @app.get("/api/export/sales.csv")
    def export_sales(db: Session = Depends(get_db), _user: models.User = Depends(current_user)):
        rows = db.scalars(select(models.Sale).options(selectinload(models.Sale.customer)).order_by(models.Sale.created_at.desc())).all()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["invoice_number", "date", "customer", "subtotal", "discount", "tax", "total", "status"])
        for sale in rows:
            writer.writerow([sale.invoice_number, sale.created_at.isoformat(), sale.customer.name if sale.customer else "Walk-in customer",
                             sale.subtotal, sale.discount, sale.tax, sale.total, sale.status])
        return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv",
                                  headers={"Content-Disposition": "attachment; filename=nexus-sales.csv"})

    @app.get("/api/audit")
    def audit_trail(limit: int = Query(default=100, ge=1, le=500), db: Session = Depends(get_db), user: models.User = Depends(roles("owner", "manager"))):
        rows = db.scalars(select(models.AuditLog).options(selectinload(models.AuditLog.user)).order_by(models.AuditLog.created_at.desc()).limit(limit)).all()
        return [{"id": x.id, "user": x.user.name if x.user else "System", "action": x.action,
                 "entity": x.entity, "entity_id": x.entity_id, "details": x.details,
                 "created_at": x.created_at.isoformat()} for x in rows]

    return app


def seed_database(db: Session) -> None:
    admin = db.scalar(select(models.User).where(models.User.email == settings.admin_email.lower()))
    if admin is None:
        admin = models.User(name="Nexus Administrator", email=settings.admin_email.lower(),
                            password_hash=hash_password(settings.admin_password), role="owner")
        db.add(admin)
        db.flush()
    if db.scalar(select(func.count(models.Product.id))) == 0:
        demo_products = [
            models.Product(sku="NXS-001", name="Wireless Mouse", category="Electronics", description="Ergonomic wireless mouse", cost_price=Decimal("35.00"), selling_price=Decimal("59.00"), stock_quantity=42, reorder_level=10),
            models.Product(sku="NXS-002", name="Mechanical Keyboard", category="Electronics", description="Compact mechanical keyboard", cost_price=Decimal("120.00"), selling_price=Decimal("189.00"), stock_quantity=7, reorder_level=8),
            models.Product(sku="NXS-003", name="USB-C Hub", category="Accessories", description="7-in-1 USB-C hub", cost_price=Decimal("68.00"), selling_price=Decimal("109.00"), stock_quantity=4, reorder_level=6),
            models.Product(sku="NXS-004", name="Laptop Stand", category="Accessories", description="Adjustable aluminum stand", cost_price=Decimal("55.00"), selling_price=Decimal("95.00"), stock_quantity=25, reorder_level=5),
        ]
        db.add_all(demo_products)
    if db.scalar(select(func.count(models.Customer.id))) == 0:
        db.add(models.Customer(name="Walk-in Demo Customer", email="customer@example.test", phone="0500000000"))
    if db.scalar(select(func.count(models.Supplier.id))) == 0:
        db.add(models.Supplier(name="Gulf Tech Supplies", email="sales@example.test", phone="0550000000"))
    db.commit()


app = create_app()
