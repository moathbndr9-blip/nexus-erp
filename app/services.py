from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import models

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Decimal | int | float) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def audit(db: Session, user_id: int | None, action: str, entity: str, entity_id: object = "", details: str = "") -> None:
    db.add(models.AuditLog(
        user_id=user_id, action=action, entity=entity,
        entity_id=str(entity_id), details=details[:4000],
    ))


def create_sale(db: Session, user: models.User, payload) -> models.Sale:
    if payload.customer_id is not None and db.get(models.Customer, payload.customer_id) is None:
        raise ValueError("Customer not found")
    # Aggregate duplicate product lines before checking stock to prevent overselling.
    quantities: dict[int, int] = {}
    for line in payload.items:
        quantities[line.product_id] = quantities.get(line.product_id, 0) + line.quantity
    products: dict[int, models.Product] = {}
    subtotal = ZERO
    prepared = []
    for product_id, quantity in quantities.items():
        product = db.get(models.Product, product_id)
        if product is None or not product.is_active:
            raise ValueError(f"Product {product_id} is unavailable")
        if product.stock_quantity < quantity:
            raise ValueError(f"Insufficient stock for {product.name}; available: {product.stock_quantity}")
        line_total = money(product.selling_price * quantity)
        subtotal += line_total
        products[product_id] = product
        prepared.append((product, quantity, line_total))
    subtotal = money(subtotal)
    discount = money(payload.discount)
    if discount > subtotal:
        raise ValueError("Discount cannot exceed the subtotal")
    taxable = subtotal - discount
    tax = money(taxable * payload.tax_rate / Decimal("100"))
    total = money(taxable + tax)
    invoice = f"INV-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(3).upper()}"
    sale = models.Sale(
        invoice_number=invoice, customer_id=payload.customer_id, user_id=user.id,
        subtotal=subtotal, discount=discount, tax=tax, total=total,
    )
    db.add(sale)
    db.flush()
    for product, quantity, line_total in prepared:
        product.stock_quantity -= quantity
        db.add(models.SaleItem(
            sale_id=sale.id, product_id=product.id, quantity=quantity,
            unit_price=product.selling_price, line_total=line_total,
        ))
        db.add(models.StockMovement(
            product_id=product.id, movement_type="sale", quantity_delta=-quantity,
            reference=invoice, note=f"Sale {invoice}", user_id=user.id,
        ))
    audit(db, user.id, "sale.created", "sale", sale.id, f"Invoice {invoice}; total {total}")
    db.commit()
    db.refresh(sale)
    return sale


def create_purchase(db: Session, user: models.User, payload) -> models.Purchase:
    if payload.supplier_id is not None and db.get(models.Supplier, payload.supplier_id) is None:
        raise ValueError("Supplier not found")
    quantities: dict[int, tuple[int, Decimal]] = {}
    for line in payload.items:
        old_qty, _ = quantities.get(line.product_id, (0, ZERO))
        quantities[line.product_id] = (old_qty + line.quantity, money(line.unit_cost))
    prepared = []
    total = ZERO
    for product_id, (quantity, unit_cost) in quantities.items():
        product = db.get(models.Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")
        line_total = money(unit_cost * quantity)
        total += line_total
        prepared.append((product, quantity, unit_cost, line_total))
    reference = f"PO-{datetime.now(timezone.utc):%Y%m%d}-{secrets.token_hex(3).upper()}"
    purchase = models.Purchase(
        reference=reference, supplier_id=payload.supplier_id,
        user_id=user.id, total=money(total),
    )
    db.add(purchase)
    db.flush()
    for product, quantity, unit_cost, line_total in prepared:
        product.stock_quantity += quantity
        product.cost_price = unit_cost
        db.add(models.PurchaseItem(
            purchase_id=purchase.id, product_id=product.id,
            quantity=quantity, unit_cost=unit_cost, line_total=line_total,
        ))
        db.add(models.StockMovement(
            product_id=product.id, movement_type="purchase", quantity_delta=quantity,
            reference=reference, note=f"Purchase {reference}", user_id=user.id,
        ))
    audit(db, user.id, "purchase.received", "purchase", purchase.id, f"Reference {reference}; total {total}")
    db.commit()
    db.refresh(purchase)
    return purchase


def dashboard_data(db: Session) -> dict:
    today = date.today()
    month_start = today.replace(day=1)
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    sales_total = db.scalar(select(func.coalesce(func.sum(models.Sale.total), 0)).where(
        models.Sale.created_at >= datetime.combine(month_start, datetime.min.time()),
        models.Sale.created_at < datetime.combine(next_month, datetime.min.time()),
    )) or ZERO
    expenses_total = db.scalar(select(func.coalesce(func.sum(models.Expense.amount), 0)).where(
        models.Expense.expense_date >= month_start, models.Expense.expense_date < next_month,
    )) or ZERO
    product_count = db.scalar(select(func.count(models.Product.id)).where(models.Product.is_active.is_(True))) or 0
    low_stock = db.scalar(select(func.count(models.Product.id)).where(
        models.Product.is_active.is_(True), models.Product.stock_quantity <= models.Product.reorder_level,
    )) or 0
    sales_count = db.scalar(select(func.count(models.Sale.id)).where(
        models.Sale.created_at >= datetime.combine(month_start, datetime.min.time()),
        models.Sale.created_at < datetime.combine(next_month, datetime.min.time()),
    )) or 0
    recent = db.scalars(select(models.Sale).options(selectinload(models.Sale.customer)).order_by(
        models.Sale.created_at.desc()).limit(6)).all()
    low_products = db.scalars(select(models.Product).where(
        models.Product.is_active.is_(True), models.Product.stock_quantity <= models.Product.reorder_level,
    ).order_by(models.Product.stock_quantity.asc()).limit(6)).all()
    trend = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        start = datetime.combine(day, datetime.min.time())
        end = start + timedelta(days=1)
        amount = db.scalar(select(func.coalesce(func.sum(models.Sale.total), 0)).where(
            models.Sale.created_at >= start, models.Sale.created_at < end,
        )) or ZERO
        trend.append({"date": day.isoformat(), "total": str(money(amount))})
    return {
        "sales_this_month": str(money(sales_total)),
        "expenses_this_month": str(money(expenses_total)),
        "net_this_month": str(money(Decimal(str(sales_total)) - Decimal(str(expenses_total)))),
        "sales_count_this_month": sales_count,
        "product_count": product_count,
        "low_stock_count": low_stock,
        "sales_trend": trend,
        "recent_sales": [{
            "id": s.id, "invoice_number": s.invoice_number,
            "customer": s.customer.name if s.customer else "Walk-in customer",
            "total": str(s.total), "created_at": s.created_at.isoformat(),
        } for s in recent],
        "low_stock_products": [{
            "id": p.id, "sku": p.sku, "name": p.name,
            "stock_quantity": p.stock_quantity, "reorder_level": p.reorder_level,
        } for p in low_products],
    }
