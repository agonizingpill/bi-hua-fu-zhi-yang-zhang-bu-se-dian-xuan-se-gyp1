import json
from pathlib import Path
from traceback import print_exc

from core.db import transaction
from core.queueing import PROCESSING, QUEUE, broker, requeue_processing
from domain.learning import calculate

pulse = Path('/tmp/compute-heartbeat')


def sync_job(token, status, result=None, detail=None):
    """把计算终态写回共享拟合任务，并同步所有引用该任务的补点原单。"""
    from sqlalchemy import update
    from domain.fit_pipeline_model import fit_jobs, fit_orders
    with transaction() as conn:
        conn.execute(update(fit_jobs).where(fit_jobs.c.token == token)
                     .values(status=status, result=result, detail=detail))
        if status in ('ready', 'rejected'):
            conn.execute(update(fit_orders)
                         .where((fit_orders.c.token == token)
                                & (fit_orders.c.withdrawn == False))  # noqa: E712
                         .values(status=status))


def handle(raw_item):
    job = json.loads(raw_item)
    token = job['token']
    status = {'owner': job['owner'], 'input': job['input']}
    try:
        result = calculate(job['input'])
        status.update(status='ready', result=result)
    except ValueError as exc:
        result, detail = None, str(exc)
        status.update(status='rejected', detail=detail)
    except Exception:
        print_exc()
        result, detail = None, '计算失败，请检查输入和 worker 日志'
        status.update(status='rejected', detail=detail)
    with broker.pipeline() as pipe:
        pipe.set(f'compute:{token}', json.dumps(status, allow_nan=False), ex=86400)
        pipe.lrem(PROCESSING, 1, raw_item)
        pipe.execute()
    # 已存下的预测落库；worker 中断恢复后无需重算即可继续签认。
    sync_job(token, status['status'], result=result,
             detail=status.get('detail'))


def serve():
    while True:
        broker.ping()
        pulse.touch()
        item = broker.blmove(QUEUE, PROCESSING, timeout=2, src='LEFT', dest='RIGHT')
        if item is None:
            continue
        handle(item)
        pulse.touch()


if __name__ == '__main__':
    # 中断恢复：处理中的任务搬回队列；已写库的 ready 预测仍可直接复用。
    requeue_processing()
    serve()
