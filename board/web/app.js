'use strict';

const $ = id => document.getElementById(id);
const number = (value, digits) => Number.isFinite(value)
  ? value.toLocaleString('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits}) : '—';
const signed = value => (value > 0 ? '+' : '') + number(value, 2);
const direction = value => value > 0 ? 'up' : value < 0 ? 'down' : 'flat';
const escapes = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
const esc = value => String(value ?? '—').replace(/[&<>"']/g, character => escapes[character]);

const strategyBoard = {data: null, loading: false};
const boardView = $('boardView');
boardView.innerHTML = `
  <header class="board-heading">
    <div><h1 id="boardTitle">每日策略看板</h1><p id="boardDates">正在读取收盘行情与模拟账本…</p></div>
    <button id="boardReload" class="primary" type="button">↻ 刷新看板</button>
  </header>
  <p id="boardError" class="error-message" role="status" hidden></p>
  <div id="boardContent" hidden>
    <div class="board-metrics" id="boardMetrics"></div>
    <div class="board-context"><span id="boardAccount"></span><span id="boardMode"></span></div>
    <ul id="boardWarnings" class="board-warnings" hidden></ul>
    <section class="board-section panel" aria-labelledby="boardGroupTitle">
      <div class="board-section-head"><div><h2 id="boardGroupTitle">板块表现</h2><p>入选组合按组内目标权重计算。超额为组合涨跌减去对照涨跌。</p></div></div>
      <div id="boardGroups"></div>
    </section>
    <section class="board-section panel" aria-labelledby="boardMemberTitle">
      <div class="board-section-head"><div><h2 id="boardMemberTitle">策略标的</h2><p id="boardMemberCoverage"></p></div>
        <label class="board-order">排序 <select id="boardSort"><option value="day_return">日涨跌</option><option value="target_weight">目标权重</option><option value="industry">板块</option></select></label>
      </div>
      <div id="boardMembers"></div>
    </section>
    <details class="board-section panel board-sources">
      <summary>板块对照行情与数据来源</summary>
      <div id="boardBenchmarks"></div><p id="boardSource"></p>
    </details>
    <p id="boardPlan" class="board-plan"></p>
  </div>`;

function boardPercent(value) {
  return Number.isFinite(value) ? number(value * 100, 2) + '%' : '—';
}
function boardChange(value, unit = '%') {
  return Number.isFinite(value)
    ? `<span class="${direction(value)}">${signed(value * 100)}${unit}</span>`
    : '<span class="muted">—</span>';
}
function boardTable(label, headers, body) {
  if (!body.length) return '<p class="board-empty">尚无可列示的记录。</p>';
  return `<div class="board-scroll" role="region" aria-label="${label}" tabindex="0"><table aria-label="${label}">
    <thead><tr>${headers.map(h => `<th scope="col">${h}</th>`).join('')}</tr></thead>
    <tbody>${body.join('')}</tbody></table></div>`;
}
function boardQuotePrice(value, kind) {
  return number(value, String(kind).toUpperCase().includes('ETF') ? 3 : 2);
}
function renderBoardMembers(members) {
  const rows = [...members];
  const order = $('boardSort').value;
  rows.sort((a, b) => {
    if (order === 'industry') return String(a.industry || '').localeCompare(String(b.industry || ''), 'zh-CN');
    const av = Number.isFinite(a[order]) ? a[order] : -Infinity;
    const bv = Number.isFinite(b[order]) ? b[order] : -Infinity;
    return av === bv ? 0 : bv - av;
  });
  $('boardMembers').innerHTML = boardTable('策略标的行情', ['标的 / 代码','日涨跌','收盘','前收参考价','板块','策略角色','目标权重','持仓权重','行情日期 / 状态'],
    rows.map(row => `<tr>
      <th scope="row">${esc(row.name)}<small>${esc(row.code)}</small></th><td>${boardChange(row.day_return)}</td>
      <td>${boardQuotePrice(row.close, row.kind)}</td><td>${boardQuotePrice(row.previous_close, row.kind)}</td>
      <td>${esc(row.industry)}</td><td>${esc(row.roles.join('、') || '—')}</td>
      <td>${boardPercent(row.target_weight)}</td><td>${boardPercent(row.actual_weight)}</td>
      <td>${esc(row.quote_date)}<small>${esc(row.status)}</small></td></tr>`));
}
function boardCoverage(available, total) {
  return Number.isInteger(available) && Number.isInteger(total) ? `${available} / ${total}` : '待核验';
}
function boardUpdated(value) {
  if (!value) return '未记录';
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? String(value) :
    timestamp.toLocaleString('zh-CN', {timeZone:'Asia/Shanghai', hour12:false});
}
function renderStrategyBoard(data) {
  const {account, plan, coverage} = data;
  const today = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai'}).format(new Date());
  const weekday = new Intl.DateTimeFormat('en-US', {timeZone:'Asia/Shanghai', weekday:'short'}).format(new Date());
  const dateNote = data.dataset_mode === 'demo' ? '固定虚构示例' : data.expected_date && data.as_of && data.as_of < data.expected_date
    ? `行情待更新，应有收盘日 ${data.expected_date}` : data.as_of && data.as_of < today
    ? (['Sat','Sun'].includes(weekday) ? '周末休市，显示最近收盘' : '显示最近已采集收盘') : '';
  $('boardDates').textContent = [`行情日期 ${data.as_of || '待采集'}`, `上一交易日 ${data.previous_date || '待核验'}`, `北京时间采集 ${boardUpdated(data.quote_updated)}`, dateNote].filter(Boolean).join('　·　');
  $('boardMode').textContent = data.dataset_mode === 'demo' ? '演示模式 · 全部证券、行情与账户均为虚构'
    : data.dataset_mode === 'watchlist' ? '自选清单 · 本地行情' : '本地数据 · 只读';
  const watch = data.dataset_mode === 'watchlist';
  const settlement = watch ? '自选组合未接入模拟账本' : account.last_valuation ? `结算日 ${account.last_valuation}` : `首个交易日 ${account.first_session || '待定'} · 待首次结算`;
  const planPeriod = plan.valid_from && data.as_of && data.as_of < plan.valid_from
    ? `${plan.valid_from} 生效 · 生效前行情试算`
    : `目标仓位 ${boardPercent(plan.target_weight)} · 现金 ${boardPercent(plan.cash_weight)}`;
  const metrics = [
    ['模拟账户单日收益', account.day_return, settlement],
    ['模拟账户累计收益', account.total_return, watch ? '无结算记录' : `已结算 ${account.settled_sessions ?? '—'} 个交易日`],
    ['现计划按行情日回算', plan.day_return, planPeriod]
  ];
  $('boardMetrics').innerHTML = metrics.map(([label, value, caption]) =>
    `<div><span>${label}</span><strong>${boardChange(value)}</strong><small>${esc(caption)}</small></div>`).join('');
  $('boardAccount').textContent = [account.strategy, account.status, `账户权益 ${number(account.equity_yuan, 2)} 元`, `现金 ${number(account.cash_yuan, 2)} 元`, `持仓 ${account.positions_count ?? '—'} 只`].filter(Boolean).join('　·　');
  if (watch) $('boardAccount').textContent = '目标权重来自导入的自选清单，未分配的比例计为现金。';
  const warnings = data.warnings.filter(Boolean);
  $('boardWarnings').hidden = !warnings.length;
  $('boardWarnings').innerHTML = warnings.map(w => `<li>${esc(w)}</li>`).join('');
  $('boardGroups').innerHTML = boardTable('策略板块与行情对照', ['板块','入选组合','对照涨跌','超额（百分点）','对照名称','标的覆盖','目标权重','贡献（百分点）'],
    data.groups.map(group => `<tr><th scope="row">${esc(group.name)}</th><td>${boardChange(group.day_return)}</td>
      <td>${boardChange(group.benchmark_return)}</td><td>${boardChange(group.excess_return, '')}</td>
      <td>${esc(group.benchmark_name)}${group.benchmark_proxy ? '<small>代理指标</small>' : ''}</td>
      <td>${boardCoverage(group.available, group.count)}</td><td>${boardPercent(group.target_weight)}</td>
      <td>${boardChange(group.contribution, '')}</td></tr>`));
  $('boardMemberCoverage').textContent = `同日涨跌覆盖 ${boardCoverage(coverage.available, coverage.total)} 只。` +
    (watch ? '目标权重取自选清单。' : '持仓权重取最近账本，目标权重取登记计划。');
  renderBoardMembers(data.members);
  $('boardBenchmarks').innerHTML = boardTable('板块对照行情', ['对照 / 代码','日涨跌','收盘','前收','对应板块','对照口径','行情日期 / 状态'],
    data.benchmarks.map(b => `<tr><th scope="row">${esc(b.name)}<small>${esc(b.code)}</small></th>
      <td>${boardChange(b.day_return)}</td><td>${boardQuotePrice(b.close, b.kind || b.name)}</td><td>${boardQuotePrice(b.previous_close, b.kind || b.name)}</td>
      <td>${esc(b.industry)}</td><td>${esc(b.basis)}</td><td>${esc(b.quote_date)}<small>${esc(b.status)}</small></td></tr>`));
  $('boardSource').textContent = `来源 ${data.quote_source || '待核验'}。对照行情覆盖 ${boardCoverage(coverage.benchmarks_available, coverage.benchmarks_total)}。${data.return_basis || '股票、ETF 按行情源当日前收参考价计算，除权日可与上一日实际收盘不同。指数按相邻收盘点位计算。'}`;
  $('boardPlan').textContent = [`计划期 ${plan.period || '—'}`, `生效日 ${plan.valid_from || '—'}`, `风控信号日 ${plan.signal_day || '—'}`, `仓位系数 ${boardPercent(plan.scale)}`, `卫星仓 ${plan.satellite_status || '—'}`, plan.satellite_signal_day && `卫星信号日 ${plan.satellite_signal_day}`, plan.satellite_valid_from && `卫星生效日 ${plan.satellite_valid_from}`].filter(Boolean).join('　·　');
  $('boardPlan').hidden = watch;
  $('boardContent').hidden = false;
}
async function loadStrategyBoard() {
  if (strategyBoard.loading) return;
  strategyBoard.loading = true;
  $('boardReload').disabled = true;
  boardView.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch('/api/strategy-board', {cache:'no-store', signal:AbortSignal.timeout(15000)});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || `服务返回 HTTP ${response.status}`);
    }
    const data = await response.json();
    renderStrategyBoard(data);
    strategyBoard.data = data;
    $('boardError').hidden = true;
  } catch (error) {
    const hasData = !$('boardContent').hidden;
    $('boardError').textContent = `看板读取失败。${error.message}。${hasData ? '当前保留上次读取的看板。' : '可点击“刷新看板”重试。'}`;
    $('boardError').hidden = false;
    if (!hasData) $('boardDates').textContent = '收盘行情与模拟账本暂不可用';
  } finally {
    strategyBoard.loading = false;
    $('boardReload').disabled = false;
    boardView.setAttribute('aria-busy', 'false');
  }
}
$('boardReload').addEventListener('click', loadStrategyBoard);
$('boardSort').addEventListener('change', () => renderBoardMembers(strategyBoard.data.members));
setInterval(() => { if (!boardView.hidden && !document.hidden) loadStrategyBoard(); }, 60000);
loadStrategyBoard();
