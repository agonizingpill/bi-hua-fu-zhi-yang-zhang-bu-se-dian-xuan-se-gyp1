from sqlalchemy import Boolean, CheckConstraint, Column, Float, ForeignKey, Integer, JSON, String, Table, UniqueConstraint

from core.db import metadata


# 共享拟合任务：同一色样册、同一底色亮度、同一套已验真干样、同一边界版次只拟合一次、只排一次队。
fit_jobs = Table('fit_jobs', metadata,
    Column('token', String(64), primary_key=True),
    Column('fit_key', String(64), nullable=False, unique=True),
    Column('family', String(160), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('ground_l', Float, nullable=False),
    # 参与拟合的已验真干样编号指纹，干样集合变化即产生新的拟合任务。
    Column('swatch_codes', JSON, nullable=False),
    Column('status', String(16), nullable=False),
    # 计算完成后把预测结果落库；worker 中断恢复后已存下的预测直接复用。
    Column('result', JSON, nullable=True),
    Column('detail', String(255), nullable=True),
    Column('owner', String(160), nullable=False),
    CheckConstraint("status IN ('queued','ready','rejected')"),
    CheckConstraint('revision >= 1'),
)


# 补点原单：每个补点凭自己的坐标和边界版次签认；共享同一个拟合任务。
fit_orders = Table('fit_orders', metadata,
    Column('code', String(64), primary_key=True),
    Column('token', String(64), ForeignKey('fit_jobs.token'), nullable=False),
    Column('owner', String(160), nullable=False),
    Column('panel', String(160), ForeignKey('proof_regions.code'), nullable=False),
    Column('revision', Integer, nullable=False),
    Column('x_mm', Integer, nullable=False),
    Column('y_mm', Integer, nullable=False),
    Column('ground_l', Float, nullable=False),
    Column('status', String(16), nullable=False),
    # 撤单后该原单不可再签认；不影响共享拟合任务和其他原单。
    Column('withdrawn', Boolean, nullable=False, default=False),
    Column('created_at', String(40), nullable=False),
    UniqueConstraint('panel', 'x_mm', 'y_mm', 'revision', name='uq_fit_order_point_revision'),
    CheckConstraint('x_mm >= 0'),
    CheckConstraint('y_mm >= 0'),
    CheckConstraint("status IN ('queued','ready','rejected','withdrawn')"),
    CheckConstraint('revision >= 1'),
)
