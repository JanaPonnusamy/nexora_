from typing import List

from fastapi import APIRouter, Depends, Query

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
