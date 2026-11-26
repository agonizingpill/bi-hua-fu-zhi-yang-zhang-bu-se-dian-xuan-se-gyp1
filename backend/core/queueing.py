import json
from uuid import uuid4

from fastapi import HTTPException
from redis import Redis

from core.config import REDIS_URL

broker = Redis.from_url(REDIS_URL, decode_responses=True)
QUEUE = 'compute_requests'
PROCESSING = f'{QUEUE}:processing'
_TTL = 86400


def _item(token, owner, payload):
    return {'token': token, 'owner': owner, 'input': payload}


def enqueue(token, owner, payload):
    """把一个计算任务写入状态键并排入队列。同一 token 复用同一状态键。"""
    item = _item(token, owner, payload)
    with broker.pipeline() as pipe:
        pipe.set(f'compute:{token}',
                 json.dumps({'owner': owner, 'status': 'queued'}), ex=_TTL)
        pipe.rpush(QUEUE, json.dumps(item))
        pipe.execute()


def submit(user, payload):
    token = uuid4().hex
    enqueue(token, user['sub'], payload)
    return {'token': token, 'status': 'queued'}


def is_active(token):
    """该任务是否仍在 Redis 队列或处理中列表里（小列表在客户端解析比对 token）。"""
    for list_key in (QUEUE, PROCESSING):
        for raw in broker.lrange(list_key, 0, -1):
            try:
                if json.loads(raw).get('token') == token:
                    return True
            except json.JSONDecodeError:
                continue
    return False


def requeue_processing():
    """worker 启动时把中断时仍在处理中的任务搬回队列，未存下预测的继续算。"""
    moved = 0
    for raw in broker.lrange(PROCESSING, 0, -1):
        with broker.pipeline() as pipe:
            pipe.lpush(QUEUE, raw)
            pipe.lrem(PROCESSING, 1, raw)
            pipe.execute()
        moved += 1
    return moved


def view(user, token):
    raw = broker.get(f'compute:{token}')
    if raw is None:
        raise HTTPException(404, detail='计算任务不存在或已过期')
    record = json.loads(raw)
    if record['owner'] != user['sub'] and user['role'] != 'reviewer':
        raise HTTPException(403, detail='仅提交人和复核员可查看计算')
    return {k: v for k, v in record.items() if k != 'owner'}


def result(user, token):
    data = view(user, token)
    if data['status'] != 'ready':
        raise HTTPException(409, detail='等待计算完成后再提交')
    return data
