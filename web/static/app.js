/* 月亮花选择 Web 版 — 前端逻辑 */

// ============================================================================
// Tab 切换
// ============================================================================
document.querySelectorAll('.tab-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('panel-' + btn.dataset.tab).classList.add('active');
    if (btn.dataset.tab === 'tracker') refreshWatchlist();
    if (btn.dataset.tab === 'profit') refreshHoldings();
  });
});

// ============================================================================
// SSE 任务流
// ============================================================================
function streamTask(taskId, onLog, onStatus, onResult) {
  const es = new EventSource('/api/tasks/' + taskId + '/stream');
  es.onmessage = (e) => {
    const d = JSON.parse(e.data);
    if (d.log && onLog) onLog(d.log);
    if (d.status && onStatus) onStatus(d.status, d.message, d.progress);
    if (d.result && onResult) { onResult(d.result); es.close(); }
    if (d.status === 'completed' || d.status === 'failed') es.close();
  };
  es.onerror = () => es.close();
  return es;
}

// ============================================================================
// 日志渲染
// ============================================================================
function appendLog(container, msg) {
  let cls = 'info';
  if (msg.includes('失败') || msg.includes('错误') || msg.includes('Error')) cls = 'error';
  else if (msg.includes('✅') || msg.includes('完成') || msg.includes('pass') || msg.includes('DONE')) cls = 'success';
  else if (msg.includes('⚠') || msg.includes('警告') || msg.includes('触发')) cls = 'warning';

  const div = document.createElement('div');
  div.className = 'log-line ' + cls;
  div.textContent = msg;
  container.appendChild(div);
  container.scrollTop = container.scrollHeight;
}

// ============================================================================
// 选股
// ============================================================================
document.getElementById('btnScreenStart').addEventListener('click', () => {
  const btn = document.getElementById('btnScreenStart');
  const progress = document.getElementById('screenProgress');
  const status = document.getElementById('screenStatus');
  const log = document.getElementById('screenLog');
  const table = document.querySelector('#screenTable tbody');

  btn.disabled = true;
  btn.textContent = '扫描中...';
  status.textContent = '正在获取全市场数据...';
  status.style.color = 'var(--accent)';
  progress.style.width = '5%';
  log.innerHTML = '';
  table.innerHTML = '';

  const params = {};
  const pEls = {
    roe_min: 'pRoeMin', pe_discount: 'pPeDiscount', pb_max: 'pPbMax',
    deducted_ratio_min: 'pDeductedMin', cashflow_ratio_min: 'pCashFlowMin',
    roe_years: 'pRoeYears', output_limit: 'pOutputLimit'
  };
  for (const [k, elId] of Object.entries(pEls)) {
    const v = parseFloat(document.getElementById(elId)?.value);
    if (!isNaN(v)) params[k] = v;
  }

  fetch('/api/screen', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ params: Object.keys(params).length ? params : null })
  }).then(r => r.json()).then(d => {
    streamTask(d.task_id,
      (msg) => appendLog(log, msg),
      (st, msg, pct) => {
        status.textContent = msg;
        progress.style.width = pct + '%';
        if (st === 'failed') {
          status.style.color = 'var(--red)';
          btn.disabled = false;
          btn.textContent = '🚀 开始扫描';
        }
      },
      (result) => {
        progress.style.width = '100%';
        btn.disabled = false;
        btn.textContent = '🚀 开始扫描';
        status.textContent = '扫描完成 — ' + result.count + ' 只符合条件';
        status.style.color = result.count > 0 ? 'var(--green)' : 'var(--text-dim)';
        document.getElementById('btnScreenExport').disabled = result.count === 0;

        result.candidates.forEach((r, i) => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td class="text-left">${r.symbol}</td>
            <td class="text-left">${r.name}</td>
            <td class="text-left">${r.industry || '-'}</td>
            <td>${r.pe ? r.pe.toFixed(1) : '-'}</td>
            <td>${r.pb ? r.pb.toFixed(1) : '-'}</td>
            <td>${r.roe_ttm ? r.roe_ttm.toFixed(1) : '-'}</td>
            <td>${r.deducted_ratio ? (r.deducted_ratio*100).toFixed(1)+'%' : '-'}</td>
            <td>${r.price ? r.price.toFixed(2) : '-'}</td>`;
          table.appendChild(tr);
        });
      }
    );
  });
});

// 导出 CSV
document.getElementById('btnScreenExport').addEventListener('click', () => {
  const rows = document.querySelectorAll('#screenTable tbody tr');
  if (!rows.length) return;
  let csv = '\uFEFF代码,名称,行业,PE,PB,ROE_TTM,扣非比,价格\n';
  rows.forEach(tr => {
    const cells = tr.querySelectorAll('td');
    csv += Array.from(cells).map(td => td.textContent).join(',') + '\n';
  });
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'golden_stocks_' + new Date().toISOString().slice(0,10) + '.csv';
  a.click();
  URL.revokeObjectURL(url);
});

// ============================================================================
// 持仓管理
// ============================================================================
function refreshHoldings() {
  fetch('/api/holdings').then(r => r.json()).then(data => {
    const tbody = document.querySelector('#holdingsTable tbody');
    tbody.innerHTML = '';
    Object.entries(data).forEach(([sym, h]) => {
      const profit = h.current_price && h.cost_price && h.cost_price > 0
        ? ((h.current_price - h.cost_price) / h.cost_price * 100) : null;
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td class="text-left">${sym}</td>
        <td class="text-left">${h.name || '-'}</td>
        <td>${h.quantity || 0}</td>
        <td>${h.cost_price || 0}</td>
        <td>${h.current_price || 0}</td>
        <td class="${profit !== null ? (profit >= 0 ? 'positive' : 'negative') : ''}">${profit !== null ? profit.toFixed(1) + '%' : '-'}</td>
        <td>${h.current_pe || '-'}</td>
        <td>
          <button class="action-btn" data-edit="${sym}">编辑</button>
          <button class="action-btn danger" data-del="${sym}">删除</button>
        </td>`;
      tbody.appendChild(tr);
    });
    // 绑定事件
    tbody.querySelectorAll('[data-edit]').forEach(b => b.addEventListener('click', () => editHolding(b.dataset.edit, data[b.dataset.edit])));
    tbody.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => deleteHolding(b.dataset.del)));
  });
}

// 持仓弹窗
document.getElementById('btnAddHolding').addEventListener('click', () => {
  document.getElementById('modalHoldingTitle').textContent = '添加持仓';
  ['mSymbol','mName','mQty','mInitQty','mCost','mPrice','mPe','mBatch'].forEach(id => {
    const el = document.getElementById(id);
    if (id === 'mSymbol' || id === 'mName' || id === 'mPe' || id === 'mBatch') el.value = '';
    else if (id === 'mQty' || id === 'mInitQty') el.value = '1000';
    else el.value = '10.00';
  });
  document.getElementById('mSymbol').dataset.edit = '';
  document.getElementById('modalHolding').classList.add('show');
});

function editHolding(sym, data) {
  document.getElementById('modalHoldingTitle').textContent = '编辑持仓 — ' + sym;
  document.getElementById('mSymbol').value = sym;
  document.getElementById('mSymbol').dataset.edit = sym;
  document.getElementById('mName').value = data.name || '';
  document.getElementById('mQty').value = data.quantity || 0;
  document.getElementById('mInitQty').value = data.initial_quantity || data.quantity || 0;
  document.getElementById('mCost').value = data.cost_price || 0;
  document.getElementById('mPrice').value = data.current_price || 0;
  document.getElementById('mPe').value = data.current_pe || '-';
  document.getElementById('mBatch').value = (data.batch_taken_levels || []).join(',');
  document.getElementById('modalHolding').classList.add('show');
}

function deleteHolding(sym) {
  if (!confirm('确定删除 ' + sym + ' 的持仓记录？')) return;
  fetch('/api/holdings').then(r => r.json()).then(data => {
    delete data[sym];
    return fetch('/api/holdings', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data) });
  }).then(() => refreshHoldings());
}

document.getElementById('btnModalSave').addEventListener('click', () => {
  const sym = document.getElementById('mSymbol').value.trim();
  const editSym = document.getElementById('mSymbol').dataset.edit;
  if (!sym) return alert('请输入股票代码');

  const peVal = document.getElementById('mPe').value.trim();
  const batchVal = document.getElementById('mBatch').value.trim();

  const data = {
    [sym]: {
      name: document.getElementById('mName').value.trim(),
      quantity: parseInt(document.getElementById('mQty').value) || 0,
      initial_quantity: parseInt(document.getElementById('mInitQty').value) || 0,
      cost_price: parseFloat(document.getElementById('mCost').value) || 0,
      current_price: parseFloat(document.getElementById('mPrice').value) || 0,
      current_pe: (peVal && peVal !== '-') ? parseFloat(peVal) : null,
      batch_taken_levels: batchVal ? batchVal.split(',').map(s => parseInt(s.trim())).filter(n => !isNaN(n)) : [],
    }
  };

  fetch('/api/holdings').then(r => r.json()).then(existing => {
    if (editSym && editSym !== sym) delete existing[editSym];
    Object.assign(existing, data);
    return fetch('/api/holdings', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(existing) });
  }).then(() => {
    document.getElementById('modalHolding').classList.remove('show');
    refreshHoldings();
  });
});

document.getElementById('btnModalCancel').addEventListener('click', () => {
  document.getElementById('modalHolding').classList.remove('show');
});

// 行情更新
document.getElementById('btnFetchPrices').addEventListener('click', () => {
  const status = document.getElementById('profitStatus');
  status.textContent = '正在获取行情...';
  status.style.color = 'var(--accent)';
  fetch('/api/fetch_prices', { method: 'POST' }).then(r => r.json()).then(d => {
    streamTask(d.task_id, null,
      (st, msg) => { status.textContent = msg; if (st === 'completed') status.style.color = 'var(--green)'; },
      () => setTimeout(refreshHoldings, 300)
    );
  });
});

// 止盈检查
document.getElementById('btnProfitCheck').addEventListener('click', () => {
  const status = document.getElementById('profitStatus');
  const progress = document.getElementById('profitProgress');
  const resultDiv = document.getElementById('profitResult');

  status.textContent = '正在检查止盈条件...';
  status.style.color = 'var(--accent)';
  progress.style.width = '10%';
  resultDiv.innerHTML = '';

  fetch('/api/profit_check', { method: 'POST' }).then(r => r.json()).then(d => {
    if (d.error) { resultDiv.innerHTML = '<div class="log-placeholder">' + d.error + '</div>'; return; }
    streamTask(d.task_id,
      (msg) => appendLog(resultDiv, msg),
      (st, msg, pct) => {
        status.textContent = msg;
        progress.style.width = pct + '%';
        if (st === 'failed') { status.style.color = 'var(--red)'; progress.style.width = '0%'; }
      },
      (result) => {
        progress.style.width = '100%';
        status.style.color = result.count > 0 ? 'var(--red)' : 'var(--green)';
        if (!result.alerts || result.alerts.length === 0) {
          resultDiv.innerHTML += '\n✅ 所有持仓均未触发止盈条件';
        } else {
          result.alerts.forEach(r => {
            const div = document.createElement('div');
            div.className = 'log-line warning';
            div.innerHTML = `<strong>${r.symbol} ${r.name}</strong> — ${r.action} ${r.sell_quantity}股 (${r.sell_ratio})<br>
              └ 触发: ${r.triggered_rules.join(', ') || '-'}<br>
              └ ${r.reasons.join('<br>└ ')}`;
            resultDiv.appendChild(div);
          });
        }
        refreshHoldings();
      }
    );
  });
});

// ============================================================================
// 复盘
// ============================================================================
document.getElementById('btnReview').addEventListener('click', () => {
  const symbol = document.getElementById('reviewSymbol').value.trim();
  const status = document.getElementById('reviewStatus');
  const progress = document.getElementById('reviewProgress');
  const resultDiv = document.getElementById('reviewResult');

  if (!symbol || symbol.length < 6) { alert('请输入6位股票代码'); return; }

  status.textContent = '正在复盘 ' + symbol + ' ...';
  status.style.color = 'var(--accent)';
  progress.style.width = '10%';
  resultDiv.innerHTML = '';

  fetch('/api/review', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({symbol}) })
    .then(r => r.json()).then(d => {
      if (d.error) { resultDiv.innerHTML = d.error; return; }
      streamTask(d.task_id,
        (msg) => appendLog(resultDiv, msg),
        (st, msg, pct) => {
          status.textContent = msg;
          progress.style.width = pct + '%';
        },
        (result) => {
          progress.style.width = '100%';
          status.textContent = result.summary || '复盘完成';
          status.style.color = 'var(--green)';
          if (result.text) {
            resultDiv.innerHTML += '\n\n' + result.text;
            resultDiv.scrollTop = resultDiv.scrollHeight;
          }
        }
      );
    });
});

// ============================================================================
// 追踪关注
// ============================================================================
function refreshWatchlist() {
  fetch('/api/watchlist').then(r => r.json()).then(data => {
    const tbody = document.querySelector('#watchlistTable tbody');
    tbody.innerHTML = '';
    Object.entries(data).forEach(([sym, info]) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td class="text-left">${sym}</td>
        <td class="text-left">${info.name || sym}</td>
        <td>${info.last_price ? info.last_price.toFixed(2) : '-'}</td>
        <td>${info.last_pe ? info.last_pe.toFixed(1) : '-'}</td>
        <td>${info.price_52w_high ? info.price_52w_high.toFixed(2) : '-'}</td>
        <td>${info.price_52w_low ? info.price_52w_low.toFixed(2) : '-'}</td>
        <td>${info.added_date || '-'}</td>
        <td><button class="action-btn danger" data-rm="${sym}">移除</button></td>`;
      tbody.appendChild(tr);
    });
    tbody.querySelectorAll('[data-rm]').forEach(b => {
      b.addEventListener('click', () => {
        if (!confirm('移除 ' + b.dataset.rm + ' 的关注？')) return;
        fetch('/api/watchlist/remove', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({symbol: b.dataset.rm}) })
          .then(() => refreshWatchlist());
      });
    });
  });
}

document.getElementById('btnAddTrack').addEventListener('click', () => {
  document.getElementById('tSymbol').value = '';
  document.getElementById('tName').value = '';
  document.getElementById('tNotes').value = '';
  document.getElementById('modalTrack').classList.add('show');
});

document.getElementById('btnTrackSave').addEventListener('click', () => {
  const sym = document.getElementById('tSymbol').value.trim();
  if (!sym) return alert('请输入股票代码');
  fetch('/api/watchlist/add', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ symbol: sym, name: document.getElementById('tName').value.trim(), notes: document.getElementById('tNotes').value.trim() })
  }).then(r => r.json()).then(() => {
    document.getElementById('modalTrack').classList.remove('show');
    refreshWatchlist();
  });
});

document.getElementById('btnTrackCancel').addEventListener('click', () => {
  document.getElementById('modalTrack').classList.remove('show');
});

document.getElementById('btnRefreshTrack').addEventListener('click', refreshWatchlist);

document.getElementById('btnTrackerCheck').addEventListener('click', () => {
  const status = document.getElementById('trackerStatus');
  const progress = document.getElementById('trackerProgress');
  const alertDiv = document.getElementById('trackerAlerts');

  status.textContent = '正在检查关注列表...';
  status.style.color = 'var(--accent)';
  progress.style.width = '20%';
  alertDiv.innerHTML = '';

  fetch('/api/tracker_check', { method: 'POST' }).then(r => r.json()).then(d => {
    streamTask(d.task_id,
      (msg) => appendLog(alertDiv, msg),
      (st, msg, pct) => {
        status.textContent = msg;
        progress.style.width = pct + '%';
      },
      (result) => {
        progress.style.width = '100%';
        if (!result.alerts || !Object.keys(result.alerts).length) {
          status.textContent = '检查完成 — 未触发告警';
          status.style.color = 'var(--green)';
          alertDiv.innerHTML += '\n所有关注股票未触发告警条件。';
        } else {
          const total = Object.values(result.alerts).reduce((s, a) => s + a.length, 0);
          status.textContent = '检查完成 — ' + Object.keys(result.alerts).length + ' 只有告警, 共 ' + total + ' 条';
          status.style.color = 'var(--red)';
          Object.entries(result.alerts).forEach(([sym, items]) => {
            const div = document.createElement('div');
            div.className = 'log-line warning';
            div.innerHTML = `<strong>[${sym}]</strong>`;
            alertDiv.appendChild(div);
            items.forEach(a => {
              const icon = a.level === 'danger' ? '⚠️' : a.level === 'warning' ? '⚡' : 'ℹ️';
              const d2 = document.createElement('div');
              d2.className = 'log-line ' + (a.level === 'danger' ? 'error' : a.level === 'warning' ? 'warning' : 'info');
              d2.textContent = '  ' + icon + ' [' + a.type + '] ' + a.message;
              alertDiv.appendChild(d2);
            });
          });
        }
        refreshWatchlist();
      }
    );
  });
});

// ============================================================================
// 回测
// ============================================================================
document.getElementById('btnBacktest').addEventListener('click', () => {
  const startYear = parseInt(document.getElementById('btStartYear').value);
  const endYear = parseInt(document.getElementById('btEndYear').value);
  const topN = parseInt(document.getElementById('btTopN').value);
  const status = document.getElementById('backtestStatus');
  const progress = document.getElementById('backtestProgress');
  const logDiv = document.getElementById('backtestLog');
  const resultDiv = document.getElementById('backtestResult');

  if (startYear >= endYear) { alert('起始年份必须小于结束年份'); return; }
  if (endYear - startYear > 10) { alert('回测区间不超过10年'); return; }

  const params = {};
  const pEls = { roe_min: 'pRoeMin', pe_discount: 'pPeDiscount', pb_max: 'pPbMax',
    deducted_ratio_min: 'pDeductedMin', cashflow_ratio_min: 'pCashFlowMin' };
  for (const [k, elId] of Object.entries(pEls)) {
    const v = parseFloat(document.getElementById(elId)?.value);
    if (!isNaN(v)) params[k] = v;
  }

  status.textContent = '正在回测 ' + startYear + '-' + endYear + ' ...';
  status.style.color = 'var(--accent)';
  progress.style.width = '5%';
  logDiv.innerHTML = '';
  resultDiv.innerHTML = '';

  fetch('/api/backtest', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ start_year: startYear, end_year: endYear, top_n: topN, params: Object.keys(params).length ? params : null })
  }).then(r => r.json()).then(d => {
    streamTask(d.task_id,
      (msg) => appendLog(logDiv, msg),
      (st, msg, pct) => {
        status.textContent = msg;
        progress.style.width = pct + '%';
      },
      (result) => {
        progress.style.width = '100%';
        const s = result.summary;
        status.textContent = '回测完成 — ' + s.total_periods + '期 | 年化' + (s.annual_return*100).toFixed(1) + '% | 胜率' + (s.win_rate*100).toFixed(0) + '%';
        status.style.color = 'var(--green)';
        let html = '<div style="padding:8px;font-family:Consolas,monospace;font-size:0.82rem;">';
        html += '回测期数: <b>' + s.total_periods + '</b><br>';
        html += '累计收益: <b style="color:' + (s.total_return>=0?'var(--green)':'var(--red)') + '">' + (s.total_return*100).toFixed(1) + '%</b><br>';
        html += '年化收益: <b>' + (s.annual_return*100).toFixed(1) + '%</b><br>';
        html += '胜率: <b>' + (s.win_rate*100).toFixed(0) + '%</b><br>';
        html += '最大回撤: <b style="color:var(--red)">' + (s.max_drawdown*100).toFixed(1) + '%</b><br>';
        html += '夏普比率: <b>' + s.sharpe_ratio.toFixed(2) + '</b><br>';
        if (s.benchmark_total_return != null) {
          const excess = s.total_return - s.benchmark_total_return;
          html += '基准累计: ' + (s.benchmark_total_return*100).toFixed(1) + '% (沪深300)<br>';
          html += '超额收益: <b style="color:' + (excess>=0?'var(--green)':'var(--red)') + '">' + (excess*100).toFixed(1) + '%</b><br>';
        }
        html += '年均候选: ' + s.avg_candidates_per_year + ' 只<br>';
        html += '<br><table style="width:100%;font-size:0.78rem;border-collapse:collapse">';
        html += '<tr style="color:var(--text-dim)"><th>年份</th><th>候选</th><th>组合收益</th><th>基准</th><th>超额</th></tr>';
        (result.periods || []).forEach(p => {
          html += '<tr>';
          html += '<td>' + p.year + '</td>';
          html += '<td>' + p.candidate_count + '</td>';
          html += '<td style="color:' + (p.portfolio_return>=0?'var(--green)':'var(--red)') + '">' + (p.portfolio_return*100).toFixed(1) + '%</td>';
          html += '<td>' + (p.benchmark_return != null ? (p.benchmark_return*100).toFixed(1) + '%' : '-') + '</td>';
          html += '<td style="color:' + ((p.excess_return||0)>=0?'var(--green)':'var(--red)') + '">' + (p.excess_return != null ? (p.excess_return*100).toFixed(1) + '%' : '-') + '</td>';
          html += '</tr>';
        });
        html += '</table></div>';
        resultDiv.innerHTML = html;
      }
    );
  });
});

// ============================================================================
// 参数管理
// ============================================================================
const presets = {
  default: { roe_min: 15, pe_discount: 0.80, pb_max: 5, deducted_ratio_min: 0.70, cashflow_ratio_min: 0.80, roe_years: 3, output_limit: 0 },
  loose: { roe_min: 10, pe_discount: 0.90, pb_max: 8, deducted_ratio_min: 0.50, cashflow_ratio_min: 0.60, roe_years: 3, output_limit: 0 },
  very_loose: { roe_min: 5, pe_discount: 1.0, pb_max: 10, deducted_ratio_min: 0.30, cashflow_ratio_min: 0.40, roe_years: 3, output_limit: 0 },
  deep_value: { roe_min: 20, pe_discount: 0.60, pb_max: 3, deducted_ratio_min: 0.80, cashflow_ratio_min: 1.0, roe_years: 3, output_limit: 0 }
};

const paramMap = { roe_min: 'pRoeMin', pe_discount: 'pPeDiscount', pb_max: 'pPbMax',
  deducted_ratio_min: 'pDeductedMin', cashflow_ratio_min: 'pCashFlowMin',
  roe_years: 'pRoeYears', output_limit: 'pOutputLimit' };

document.querySelectorAll('.preset-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const preset = presets[btn.dataset.preset];
    if (!preset) return;
    for (const [k, v] of Object.entries(preset)) {
      const el = document.getElementById(paramMap[k]);
      if (el) el.value = v;
    }
    document.getElementById('paramsStatus').textContent = '已加载: ' + btn.textContent;
    document.getElementById('paramsStatus').style.color = 'var(--accent)';
  });
});

document.getElementById('btnResetParams').addEventListener('click', () => {
  const d = presets.default;
  for (const [k, v] of Object.entries(d)) {
    const el = document.getElementById(paramMap[k]);
    if (el) el.value = v;
  }
  document.getElementById('paramsStatus').textContent = '已恢复默认参数';
  document.getElementById('paramsStatus').style.color = 'var(--green)';
});

document.getElementById('btnApplyParams').addEventListener('click', () => {
  let parts = [];
  for (const [k, elId] of Object.entries(paramMap)) {
    const v = document.getElementById(elId)?.value;
    if (v) parts.push(k + '=' + v);
  }
  document.getElementById('paramsStatus').textContent = '参数已应用: ' + parts.join(', ');
  document.getElementById('paramsStatus').style.color = 'var(--green)';
});

// ============================================================================
// 初始加载
// ============================================================================
refreshHoldings();
refreshWatchlist();
