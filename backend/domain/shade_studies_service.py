from core.records import get, insert, need
from domain.proof_regions_model import proof_regions
from domain.fit_pipeline_model import fit_orders
from domain.shade_studies_model import shade_studies
from domain import fit_pipeline_service as pipeline


def fit_at_point(conn, user, data):
    # 同色样册、同底色亮度、同一套已验真干样共用一份拟合，同时提交只排一份队列；
    # 每个补点仍生成自己的原单，凭自身坐标和边界版次签认。
    return pipeline.submit_fit(conn, user, data)


def confirm_color(conn, user, data):
    from domain.proof_geometry import demand_point
    order = get(conn, fit_orders, data.code, lock=True)
    # 撤掉的一单不能签；别的单照常出数。
    need(not order['withdrawn'], '该原单已撤销，不能签认')
    need(order['token'] == data.token, '拟合凭证与原单不一致')

    # 预测结果取自共享拟合任务；坐标与边界版次以该补点自己的原单为准。
    inputs, metric = pipeline.ready_result(conn, user, data.token, order)
    need((inputs['x_mm'], inputs['y_mm']) == (order['x_mm'], order['y_mm']),
         '拟合坐标与原单坐标不一致')
    need(inputs['revision'] == order['revision'], '拟合边界版次与原单不一致')

    panel = get(conn, proof_regions, order['panel'], lock=True)
    need(panel['revision'] == order['revision'], '样张保护边界已修订，请重算')
    demand_point(panel, order['x_mm'], order['y_mm'])
    need(metric['upper_de'] - metric['lower_de'] <= 3.0, '预测区间过宽，先补采干样')

    return insert(conn, shade_studies, code=data.code, token=data.token,
        panel=order['panel'], revision=order['revision'],
        x_mm=order['x_mm'], y_mm=order['y_mm'], ground_l=order['ground_l'],
        **{k: metric[k] for k in ('fraction', 'mean_de', 'lower_de', 'upper_de', 'test_mae')})
