import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from core.queueing import broker, enqueue, is_active
from core.records import get, insert, need, scan
from domain.fit_pipeline_model import fit_jobs, fit_orders
from domain.proof_regions_model import proof_regions
from domain.dry_swatches_model import dry_swatches


def _witnessed_swatches(conn, family):
    rows = [row for row in scan(conn, dry_swatches)
            if row['witnessed'] and row['family'] == family]
    return sorted(rows, key=lambda row: row['code'])


def _fit_key(family, revision, ground_l, codes):
    digest = hashlib.sha256()
    digest.update(family.encode())
    digest.update(b'|')
    digest.update(str(revision).encode())
    digest.update(b'|')
    digest.update(repr(float(ground_l)).encode())
    digest.update(b'|')
    digest.update(','.join(codes).encode())
    return digest.hexdigest()


def _get_job(conn, fit_key, lock=False):
    query = select(fit_jobs).where(fit_jobs.c.fit_key == fit_key)
    if lock:
        query = query.with_for_update()
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def _job_by_token(conn, token, lock=False):
    query = select(fit_jobs).where(fit_jobs.c.token == token)
    if lock:
        query = query.with_for_update()
    row = conn.execute(query).mappings().first()
    if row is None:
        raise HTTPException(404, detail='找不到拟合任务')
    return dict(row)


def submit_fit(conn, user, data):
    from domain.proof_geometry import demand_point
    panel = get(conn, proof_regions, data.panel)
    # 每个补点凭自己的坐标签认：先做该点的边界几何校验。
    demand_point(panel, data.x_mm, data.y_mm)

    swatches = _witnessed_swatches(conn, panel['pigment_family'])
    need(len(swatches) >= 12, '同色样册已验真干样不足 12 条')
    low = min(r['ground_l'] for r in swatches)
    high = max(r['ground_l'] for r in swatches)
    need(low <= data.ground_l <= high, '该点底色亮度落在已测干样范围之外')

    codes = [row['code'] for row in swatches]
    fit_key = _fit_key(panel['pigment_family'], panel['revision'], data.ground_l, codes)
    now = datetime.now(timezone.utc).isoformat()

    # 同一补点（样张+坐标+边界版次）只保留一张原单，重复提交直接返回既有单。
    existing = conn.execute(
        select(fit_orders).where(
            (fit_orders.c.panel == data.panel)
            & (fit_orders.c.x_mm == data.x_mm)
            & (fit_orders.c.y_mm == data.y_mm)
            & (fit_orders.c.revision == panel['revision']))
    ).mappings().first()
    if existing is not None:
        order = dict(existing)
        return {'order': order['code'], 'token': order['token'],
                'status': order['status'], 'shared': True}

    # 行锁内检查/创建共享拟合任务，保证并发提交只排一份队列。
    job = _get_job(conn, fit_key, lock=True)
    if job is None:
        token = uuid4().hex
        payload = {'studies': swatches, 'panel': data.panel,
                   'revision': panel['revision'], 'x_mm': data.x_mm,
                   'y_mm': data.y_mm, 'ground_l': data.ground_l}
        insert(conn, fit_jobs, token=token, fit_key=fit_key,
               family=panel['pigment_family'], revision=panel['revision'],
               ground_l=float(data.ground_l), swatch_codes=codes,
               status='queued', result=None, detail=None, owner=user['sub'])
        enqueue(token, user['sub'], payload)
        status = 'queued'
    else:
        token = job['token']
        status = job['status']
        # Redis 状态键可能因过期/重启丢失：DB 已存终态就复用，否则任务仍需重排。
        if status == 'queued' and not is_active(token):
            payload = {'studies': swatches, 'panel': data.panel,
                       'revision': panel['revision'], 'x_mm': data.x_mm,
                       'y_mm': data.y_mm, 'ground_l': data.ground_l}
            enqueue(token, job['owner'], payload)

    code = 'FIT-' + uuid4().hex[:12].upper()
    insert(conn, fit_orders, code=code, token=token, owner=user['sub'],
           panel=data.panel, revision=panel['revision'],
           x_mm=data.x_mm, y_mm=data.y_mm, ground_l=float(data.ground_l),
           status=status, withdrawn=False, created_at=now)
    return {'order': code, 'token': token, 'status': status,
            'shared': job is not None}


def list_orders(conn, user):
    # 工作台一次返回各点进度：原单状态 + 共享拟合状态 + 已存预测。
    rows = scan(conn, fit_orders)
    if user['role'] != 'reviewer':
        rows = [row for row in rows if row['owner'] == user['sub']]
    job_rows = [dict(row) for row in conn.execute(
        select(fit_jobs).order_by(fit_jobs.c.token)).mappings()]
    jobs = {row['token']: row for row in job_rows}
    out = []
    for row in rows:
        job = jobs.get(row['token'], {})
        out.append({**row, 'fit_status': job.get('status'),
                    'result': job.get('result'), 'detail': job.get('detail')})
    return out


def get_order(conn, user, code, lock=False):
    order = get(conn, fit_orders, code, lock=lock)
    if order['owner'] != user['sub'] and user['role'] != 'reviewer':
        raise HTTPException(403, detail='仅原单申请人和复核员可查看该原单')
    return order


def withdraw_order(conn, user, data):
    order = get_order(conn, user, data.code, lock=True)
    need(not order['withdrawn'], '该原单已撤销')
    # 撤掉的一单不能签；共享拟合任务与其他原单照常出数。
    order['withdrawn'] = True
    order['status'] = 'withdrawn'
    from sqlalchemy import update
    conn.execute(update(fit_orders).where(fit_orders.c.code == data.code)
                 .values(withdrawn=True, status='withdrawn'))
    return get_order(conn, user, data.code)


def order_progress(conn, user, code):
    """申请人用原单在工作台查各点进度；ready 时附带已存下的预测。"""
    order = get_order(conn, user, code)
    job = _job_by_token(conn, order['token'])
    progress = {k: order[k] for k in
                ('code', 'panel', 'revision', 'x_mm', 'y_mm',
                 'ground_l', 'status', 'withdrawn', 'token', 'owner', 'created_at')}
    progress['fit_status'] = job['status']
    progress['result'] = job['result']
    progress['detail'] = job['detail']
    return progress


def can_access_token(conn, user, token):
    """任务 owner、持有该拟合凭证的原单申请人、复核员均可查看共享任务。"""
    if user['role'] == 'reviewer':
        return True
    job = conn.execute(
        select(fit_jobs).where(fit_jobs.c.token == token)
    ).mappings().first()
    if job is not None and job['owner'] == user['sub']:
        return True
    order = conn.execute(
        select(fit_orders).where(
            (fit_orders.c.token == token) & (fit_orders.c.owner == user['sub']))
    ).mappings().first()
    return order is not None


def ready_result(conn, user, token, order):
    """取共享拟合的预测结果。坐标/版次以当前原单为准（同一任务被多个补点共用）。"""
    try:
        raw = broker.get(f'compute:{token}')
    except Exception:
        raw = None
    if raw is not None:
        record = json.loads(raw)
        if record.get('status') == 'ready':
            inputs = dict(record['input'])
            inputs.update(panel=order['panel'], x_mm=order['x_mm'],
                          y_mm=order['y_mm'], revision=order['revision'],
                          ground_l=order['ground_l'])
            return inputs, record['result']
        raise HTTPException(409, detail='等待计算完成后再提交')
    job = _job_by_token(conn, token)
    if job['status'] == 'ready' and job['result'] is not None:
        inputs = {'panel': order['panel'], 'revision': order['revision'],
                  'ground_l': order['ground_l'],
                  'x_mm': order['x_mm'], 'y_mm': order['y_mm']}
        return inputs, job['result']
    raise HTTPException(409, detail='等待计算完成后再提交')
