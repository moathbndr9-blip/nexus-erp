from __future__ import annotations

from datetime import date
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginInput(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=200)


class ProductInput(BaseModel):
    sku: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=180)
    category: str = Field(default="General", max_length=100)
    description: str = Field(default="", max_length=2000)
    cost_price: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    selling_price: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    stock_quantity: int = Field(default=0, ge=0, le=2_000_000_000)
    reorder_level: int = Field(default=5, ge=0, le=2_000_000_000)

    @field_validator("sku", "name", "category")
    @classmethod
    def trim_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be blank")
        return value


class CustomerInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)
    notes: str = Field(default="", max_length=2000)


class SupplierInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=50)


class SaleLineInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)


class SaleInput(BaseModel):
    customer_id: int | None = Field(default=None, gt=0)
    items: list[SaleLineInput] = Field(min_length=1, max_length=100)
    discount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    tax_rate: Decimal = Field(default=Decimal("0.00"), ge=0, le=100, max_digits=5, decimal_places=2)


class PurchaseLineInput(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=1_000_000)
    unit_cost: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class PurchaseInput(BaseModel):
    supplier_id: int | None = Field(default=None, gt=0)
    items: list[PurchaseLineInput] = Field(min_length=1, max_length=100)


class ExpenseInput(BaseModel):
    category: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=240)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    expense_date: date


class ProductOut(ORMModel):
    id: int
    sku: str
    name: str
    category: str
    description: str
    cost_price: Decimal
    selling_price: Decimal
    stock_quantity: int
    reorder_level: int
    is_active: bool


class CustomerOut(ORMModel):
    id: int
    name: str
    email: str | None
    phone: str | None
    notes: str


class SupplierOut(ORMModel):
    id: int
    name: str
    email: str | None
    phone: str | None
