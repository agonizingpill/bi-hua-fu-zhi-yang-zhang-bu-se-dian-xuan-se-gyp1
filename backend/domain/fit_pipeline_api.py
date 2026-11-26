from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from domain import fit_pipeline_service as service
from domain.shade_studies_schemas import WithdrawOrder

router = APIRouter()


@router.get('/fit_orders')
def list_fit_orders(user=Depends(actor)):
    # 申请人用原单在工作台查各点进度；复核员可看全部。
    with transaction() as conn:
        return service.list_orders(conn, user)


@router.get('/fit_orders/{code}')
def fit_order_progress(code: str, user=Depends(actor)):
    with transaction() as conn:
        return service.order_progress(conn, user, code)


@router.post('/fit_orders/withdraw')
def withdraw_order(data: WithdrawOrder, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.withdraw_order(conn, user, data)
        record(conn, user, 'fit_orders.withdraw')
        return output
