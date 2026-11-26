import {request} from '../api.js';
import {el, display} from '../dom.js';
import {COMPUTE_STATES} from '../store.js';
import {status, titleBlock} from '../widgets.js';

export const title = '拟合工作台 · 各补点进度';
export const key = 'fit_orders';

const COLUMNS = [
  ['code', '原单号'],
  ['point', '补点坐标'],
  ['revision', '边界版次'],
  ['ground_l', '底色亮度 L*'],
  ['token', '拟合凭证'],
  ['fit_status', '拟合状态'],
  ['result', '已存预测'],
  ['owner', '申请人'],
];

function resultText(row) {
  if (row.withdrawn) return '—';
  if (row.fit_status === 'rejected') return row.detail || '计算被拒绝';
  if (!row.result) return '—';
  const r = row.result;
  return `比例 ${r.fraction} · ΔE ${r.mean_de}（${r.lower_de}–${r.upper_de}）`;
}

function rowCells(row) {
  return [
    row.code + (row.withdrawn ? '（已撤销）' : ''),
    `${row.panel} (${row.x_mm}, ${row.y_mm})`,
    row.revision,
    row.ground_l,
    row.token,
    COMPUTE_STATES[row.fit_status] || row.fit_status,
    resultText(row),
    row.owner,
  ];
}

function table(orders) {
  if (!orders.length) return status('暂无补点原单。先在“色差区间签认”页提交一个补点计算。');
  return el('div', {class: 'scroll'},
    el('table', {},
      el('thead', {}, el('tr', {}, COLUMNS.map(([, label]) => el('th', {scope: 'col'}, label)))),
      el('tbody', {}, orders.map(row =>
        el('tr', {}, rowCells(row).map(cell => el('td', {}, display(cell))))))));
}

function withdrawForm(refresh, notice) {
  const button = el('button', {type: 'submit'}, '撤销该原单');
  const form = el('form', {class: 'action'},
    el('h3', {}, '撤销补点原单'),
    el('p', {}, '撤掉的一单不能再签认；共享拟合与其他原单照常出数。'),
    el('div', {class: 'fields'},
      el('label', {}, el('span', {}, '补点原单号'),
        el('input', {name: 'code', required: '', type: 'text', placeholder: 'FIT-…'}))),
    button, notice);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    button.disabled = true;
    notice.className = 'status';
    try {
      const code = new FormData(form).get('code');
      const data = await request('/fit_orders/withdraw', {code});
      notice.textContent = `原单 ${data.code} 已撤销`;
      notice.classList.add('ok');
      await refresh();
    } catch (error) {
      notice.textContent = error.message;
      notice.classList.add('error');
    } finally { button.disabled = false; }
  });
  return form;
}

export async function render(root, role) {
  let timer = null;
  const ledger = el('section', {class: 'ledger', 'aria-label': '各补点拟合进度'});
  const notice = status('');

  const refresh = async () => {
    try {
      const orders = await request('/fit_orders');
      ledger.replaceChildren(el('h2', {}, '各补点进度'), table(orders));
      if (timer && !orders.some(o => o.fit_status === 'queued' && !o.withdrawn)) {
        clearInterval(timer); timer = null;
      }
    } catch (error) {
      ledger.replaceChildren(status(error.message, 'error'));
    }
  };

  const canWithdraw = role === 'operator' || role === 'reviewer';
  root.replaceChildren(
    titleBlock('色差区间签认', title,
      '同一色样册、底色亮度与同一套已验真干样的补点共用一份拟合、只排一次队；每个补点凭自己的原单（坐标与边界版次）签认。'),
    el('div', {class: 'work'},
      ledger,
      canWithdraw ? el('section', {class: 'actions'}, withdrawForm(refresh, notice)) : null));

  await refresh();
  // 有排队中的拟合时自动轮询各点进度，计算中断恢复后也能看到状态继续推进。
  timer = setInterval(refresh, 2000);
  const stop = () => { if (timer) { clearInterval(timer); timer = null; } window.removeEventListener('hashchange', stop); };
  window.addEventListener('hashchange', stop);
}
