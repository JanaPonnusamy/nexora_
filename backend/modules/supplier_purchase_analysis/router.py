from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from dependencies.auth import get_current_user
from dependencies.store_scope import assert_tenant_access
from modules.supplier_purchase_analysis import service

router = APIRouter(prefix="/api/supplier-purchase-analysis", tags=["Supplier Purchase Analysis"])


@router.get("/suppliers")
def suppliers(tenant_id: str = Query(...), search: str = Query(""), months: int = Query(12, ge=1, le=36),
              refresh: bool = Query(False), current_user: dict = Depends(get_current_user)):
    assert_tenant_access(current_user, tenant_id)
    return service.suppliers(tenant_id, search, months, refresh)


@router.get("/analysis")
def analysis(tenant_id: str = Query(...), supplier_code: List[str] = Query(...), months: int = Query(6, ge=1, le=36),
             refresh: bool = Query(False), current_user: dict = Depends(get_current_user)):
    assert_tenant_access(current_user, tenant_id)
    return service.analysis(tenant_id, supplier_code, months, refresh)


@router.get("/product-detail")
def product_detail(tenant_id: str = Query(...), store_id: str = Query(...), product_code: int = Query(...),
                   months: int = Query(4, ge=1, le=12), refresh: bool = Query(False),
                   current_user: dict = Depends(get_current_user)):
    assert_tenant_access(current_user, tenant_id)
    return service.product_detail(tenant_id, store_id, product_code, months, refresh)


class ProductLookup(BaseModel):
    tenant_id: str
    store_id: str
    items: List[Dict[str, Any]] = Field(default_factory=list, max_length=5000)


@router.post("/lookup-products")
def lookup_products(body: ProductLookup, current_user: dict = Depends(get_current_user)):
    """Stock Analysis (MediQ > Procurement): resolve an Excel product list
    against one store's products."""
    assert_tenant_access(current_user, body.tenant_id)
    return service.lookup_products(body.tenant_id, body.store_id, body.items)


class QtyPlanRequest(BaseModel):
    tenant_id: str
    store_id: str
    product_codes: List[int] = Field(default_factory=list, max_length=5000)
    cover: Dict[str, int] = Field(default_factory=dict)
    refresh: bool = False


@router.post("/qty-plan")
def qty_plan(body: QtyPlanRequest, current_user: dict = Depends(get_current_user)):
    """Stock Analysis order qty engine: per product, each store's class,
    need and the order after the warehouse stock (modules/.../qty_engine)."""
    from modules.supplier_purchase_analysis import qty_engine
    assert_tenant_access(current_user, body.tenant_id)
    return {"plans": qty_engine.qty_plan(body.tenant_id, body.store_id, body.product_codes, body.cover, body.refresh),
            "cover": {**qty_engine.DEFAULT_COVER, **body.cover}}


class RateEvidenceRequest(BaseModel):
    tenant_id: str
    store_id: str
    product_code: int
    supplier: Optional[str] = None
    rate: Optional[float] = None


@router.post("/rate-evidence")
def rate_evidence(body: RateEvidenceRequest, current_user: dict = Depends(get_current_user)):
    """Stock Analysis: where a product's Low Rate comes from -- supplier
    stock-list quotes and the supply history (modules/.../qty_engine)."""
    from modules.supplier_purchase_analysis import qty_engine
    assert_tenant_access(current_user, body.tenant_id)
    return qty_engine.rate_evidence(body.tenant_id, body.store_id, body.product_code, body.supplier, body.rate)
