const state = {
  health: null,
  signals: [],
  backtest: null,
  broker: null,
  snapshot: [],
  symbolAnalysis: null,
  symbolPeriod: "daily",
  homeChartMode: "minute",
  autoRefreshTimer: null,
  isAutoRefreshing: false,
  lastHomeQuery: null,
  hotRows: [],
  holdings: [],
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

document.addEventListener("DOMContentLoaded", () => {
  bindTabs();
  bindActions();
  refreshAll();
  startAutoRefresh();
  if (window.lucide) {
    window.lucide.createIcons();
  }
});

function bindTabs() {
  $$(".tab").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".tab").forEach((item) => item.classList.remove("active"));
      $$(".view").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      $(`#${button.dataset.tab}`).classList.add("active");
      if (button.dataset.tab === "dashboard") {
        renderEquityChart();
      }
    });
  });
}

function bindActions() {
  $("#refreshBtn").addEventListener("click", refreshAll);
  $("#updateDataBtn").addEventListener("click", withBusy("#updateDataBtn", updateData));
  $("#runSignalsBtn").addEventListener("click", withBusy("#runSignalsBtn", runSignals));
  $("#runBacktestBtn").addEventListener("click", withBusy("#runBacktestBtn", runBacktest));
  $("#analyzeSymbolBtn").addEventListener("click", withBusy("#analyzeSymbolBtn", analyzeSymbol));
  $("#homeAnalyzeBtn").addEventListener("click", withBusy("#homeAnalyzeBtn", analyzeHomeSymbol));
  $("#brokerRealtimeBtn")?.addEventListener("click", withBusy("#brokerRealtimeBtn", loadBrokerRealtime));
  $("#brokerAccountBtn")?.addEventListener("click", withBusy("#brokerAccountBtn", loadBrokerAccount));
  $("#homeSymbolInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      $("#homeAnalyzeBtn").click();
    }
  });
  $("#addHoldingBtn").addEventListener("click", addHolding);
  $("#symbolInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      $("#analyzeSymbolBtn").click();
    }
  });
  $$(".period-tab").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".period-tab").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      state.symbolPeriod = button.dataset.period || "daily";
      renderSymbolAnalysis();
    });
  });
  $$(".market-tab").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".market-tab").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      state.homeChartMode = button.dataset.homeChart || "minute";
      renderHomeTerminalView();
    });
  });
}

function withBusy(selector, fn) {
  return async () => {
    const button = $(selector);
    button.disabled = true;
    try {
      await fn();
    } catch (error) {
      console.error(error);
      toast(error.message || "操作失败");
    } finally {
      button.disabled = false;
    }
  };
}

async function refreshAll() {
  loadHoldings();
  await Promise.allSettled([loadHealth(), loadSnapshot(), loadLatestSignals(), loadLatestBacktest(), loadHotRows(), loadBrokerStatus()]);
  await loadPlan();
  renderHoldings();
}

async function loadHealth() {
  const data = await api("/api/health");
  state.health = data;
  const source = data.akshare_available ? "AkShare 可用" : "AkShare 不可用，使用缓存/模拟数据";
  const jobs = data.scheduler?.running ? "自动任务运行中" : "自动任务未运行";
  $("#healthText").textContent = `${source}；${jobs}`;
}

async function loadSnapshot() {
  const data = await api("/api/data/snapshot");
  state.snapshot = data.rows || [];
  renderSnapshot();
}

async function loadLatestSignals() {
  const data = await api("/api/signals/latest");
  state.signals = data.signals || [];
  renderSignals();
}

async function loadLatestBacktest() {
  const data = await api("/api/backtests/latest");
  state.backtest = data.backtest;
  renderBacktest();
}

async function updateData() {
  toast("正在更新历史数据，首次运行可能需要几分钟");
  const data = await api("/api/data/update", { method: "POST" });
  const okCount = data.updated?.length || 0;
  const failCount = data.failed?.length || 0;
  toast(`数据更新完成：成功 ${okCount}，失败 ${failCount}`);
  await loadSnapshot();
}

async function runSignals() {
  toast("正在计算多因子信号");
  const data = await api("/api/signals/run", {
    method: "POST",
    body: JSON.stringify({ settings: {} }),
  });
  state.signals = data.signals || [];
  renderMarket(data.market);
  renderSignals();
  await loadPlan();
  toast("信号已生成");
}

async function runBacktest() {
  toast("正在运行回测");
  const data = await api("/api/backtest/run", {
    method: "POST",
    body: JSON.stringify({ settings: {} }),
  });
  state.backtest = data;
  renderBacktest();
  toast("回测完成");
}

async function loadPlan() {
  const data = await api("/api/portfolio/plan");
  renderPlan(data.plan || []);
}

async function loadHotRows() {
  const data = await api("/api/market/hot");
  state.hotRows = data.rows || [];
  renderHotRows();
}

async function loadBrokerStatus() {
  const data = await api("/api/broker/status");
  state.broker = data;
  renderBrokerStatus();
}

async function loadBrokerRealtime() {
  const raw = $("#brokerRealtimeSymbol")?.value.trim() || $("#homeSymbolInput")?.value.trim() || "510300";
  const data = await api(`/api/broker/realtime/${encodeURIComponent(raw)}`);
  renderBrokerRealtime(data);
}

async function loadBrokerAccount() {
  const data = await api("/api/broker/account");
  renderBrokerAccount(data);
}

async function analyzeSymbol() {
  const raw = $("#symbolInput").value.trim();
  if (!raw) {
    toast("请输入 6 位股票或 ETF 代码");
    return;
  }
  toast(`正在分析 ${raw}`);
  const data = await api(`/api/symbol/${encodeURIComponent(raw)}/analysis`);
  state.symbolAnalysis = data;
  renderSymbolAnalysis();
  toast(`${data.symbol} 分析完成`);
}

async function analyzeHomeSymbol(options = {}) {
  const raw = options.symbol || $("#homeSymbolInput").value.trim();
  const silent = Boolean(options.silent);
  const auto = Boolean(options.auto);
  if (!raw) {
    if (!silent) toast("请输入股票或 ETF 代码");
    return;
  }
  const cash = Number(options.cash || $("#homeCashInput").value || 15000);
  const strategy = options.strategy || $("#homeStrategySelect").value || "balanced";
  const runBacktest = options.runBacktest ?? $("#homeRunBacktest").checked;
  if (!silent) toast(`正在分析 ${raw}`);
  const params = new URLSearchParams({
    initial_cash: String(cash),
    strategy,
    run_backtest: String(auto ? false : runBacktest),
  });
  const data = await api(`/api/symbol/${encodeURIComponent(raw)}/analysis?${params.toString()}`);
  if (auto && state.symbolAnalysis?.data_freshness?.realtime && !data.data_freshness?.realtime) {
    const previousFreshness = state.symbolAnalysis.data_freshness || {};
    const stamp = previousFreshness.time
      ? `${previousFreshness.date} ${previousFreshness.time}`
      : (previousFreshness.date || "--");
    $("#homeDataFreshness").textContent = `数据：实时源暂断，保留 ${stamp}`;
    return;
  }
  state.symbolAnalysis = data;
  state.lastHomeQuery = { symbol: data.symbol, cash, strategy, runBacktest };
  $("#symbolInput").value = data.symbol;
  renderHomeResult(data, { preserveChartMode: auto });
  renderSymbolAnalysis();
  if (!silent) {
    toast(`${data.symbol} 分析完成`);
  }
}

function startAutoRefresh() {
  if (state.autoRefreshTimer) {
    window.clearInterval(state.autoRefreshTimer);
  }
  state.autoRefreshTimer = window.setInterval(async () => {
    if (state.isAutoRefreshing || !state.lastHomeQuery?.symbol) return;
    state.isAutoRefreshing = true;
    try {
      await analyzeHomeSymbol({ ...state.lastHomeQuery, silent: true, auto: true });
    } catch (error) {
      console.warn("自动刷新失败", error);
    } finally {
      state.isAutoRefreshing = false;
    }
  }, 60_000);
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  return response.json();
}

function renderSnapshot() {
  const rows = state.snapshot.map((row) => {
    const pct = fmtPct(row.pct_change / 100);
    const className = row.pct_change >= 0 ? "positive" : "negative";
    return `<tr>
      <td>${row.symbol}</td>
      <td>${row.name}</td>
      <td>${row.asset_type === "etf" ? "ETF" : "股票"}</td>
      <td>${fmt(row.price)}</td>
      <td class="${className}">${pct}</td>
      <td>${fmtAmount(row.amount)}</td>
    </tr>`;
  });
  $("#snapshotRows").innerHTML = rows.join("") || emptyRow(6, "暂无行情，点击更新数据");
}

function renderMarket(market) {
  if (!market) return;
  $("#marketState").textContent = `${market.state} / ${fmtPct(market.risk_score)}`;
  $("#marketReason").textContent = market.reason || "";
}

function renderSignals() {
  const signals = state.signals || [];
  $("#signalCount").textContent = `${signals.length} 条`;
  const rows = signals.map((row) => `<tr>
    <td><span class="tag ${row.action}">${row.action}</span></td>
    <td>${row.symbol}</td>
    <td>${row.name}</td>
    <td>${fmt(row.score)}</td>
    <td>${fmt(row.price)}</td>
    <td>${fmt(row.min_lot_cash)}</td>
    <td>${row.reason || ""}</td>
  </tr>`);
  $("#signalRows").innerHTML = rows.join("") || emptyRow(7, "暂无信号，点击生成信号");
}

function renderBacktest() {
  const data = state.backtest;
  if (!data) {
    $("#backtestMetrics").innerHTML = `<div><span>状态</span><strong>暂无回测</strong></div>`;
    $("#tradeRows").innerHTML = emptyRow(8, "暂无交易记录");
    $("#backtestSummary").textContent = "暂无回测";
    renderEquityChart();
    return;
  }
  $("#backtestSummary").textContent = `总收益 ${fmtPct(data.total_return)}，最大回撤 ${fmtPct(data.max_drawdown)}`;
  $("#testRange").textContent = `${data.start_date} 至 ${data.end_date}`;
  $("#tradeCount").textContent = `${data.trade_count || 0} 笔`;
  $("#backtestMetrics").innerHTML = [
    ["初始资金", fmtMoney(data.initial_cash)],
    ["最终权益", fmtMoney(data.final_equity)],
    ["总收益", fmtPct(data.total_return)],
    ["年化收益", fmtPct(data.annual_return)],
    ["最大回撤", fmtPct(data.max_drawdown)],
    ["夏普比率", fmt(data.sharpe)],
    ["胜率", fmtPct(data.win_rate)],
    ["交易次数", data.trade_count || 0],
  ].map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("");

  const trades = (data.trades || []).slice().reverse();
  $("#tradeRows").innerHTML = trades.map((trade) => `<tr>
    <td>${trade.date}</td>
    <td><span class="tag ${trade.side === "BUY" ? "BUY" : "SELL"}">${trade.side}</span></td>
    <td>${trade.symbol}</td>
    <td>${trade.name}</td>
    <td>${fmt(trade.price)}</td>
    <td>${trade.shares}</td>
    <td>${fmtMoney(trade.amount)}</td>
    <td>${trade.reason || ""}</td>
  </tr>`).join("") || emptyRow(8, "暂无交易记录");
  renderEquityChart();
}

function renderPlan(plan) {
  $("#planRows").innerHTML = plan.map((row) => `<tr>
    <td><span class="tag BUY">${row.action}</span></td>
    <td>${row.symbol}</td>
    <td>${row.name}</td>
    <td>${fmt(row.price_ref)}</td>
    <td>${row.shares}</td>
    <td>${fmtMoney(row.estimated_cash)}</td>
    <td>${row.reason}</td>
  </tr>`).join("") || emptyRow(7, "暂无买入计划，先生成今日信号");
}

function renderBrokerStatus() {
  const broker = state.broker || {};
  const statusText = $("#brokerStatusText");
  const cards = $("#brokerStatusCards");
  if (!statusText || !cards) return;
  statusText.textContent = broker.mode || "未连接";
  cards.innerHTML = [
    ["适配器", broker.adapter || "manual"],
    ["连接状态", broker.connected ? "已连接" : "未连接"],
    ["实盘开关", broker.live_enabled ? "已开启" : "锁定"],
    ["QMT包", broker.xtquant_available === undefined ? "不需要" : broker.xtquant_available ? "可用" : "未安装"],
    ["账号配置", broker.account_id_set === undefined ? "手动模式" : broker.account_id_set ? "已配置" : "未配置"],
    ["下单模式", broker.live_enabled ? "实盘需二次确认" : "只生成指令"],
  ].map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("");
}

function renderBrokerRealtime(data) {
  const target = $("#brokerRealtimeResult");
  if (!target) return;
  if (!data?.available) {
    target.innerHTML = `<div class="notice-box">${data?.message || "券商行情未连接"}</div>`;
    return;
  }
  const quote = data.quote || {};
  target.innerHTML = `
    <h3>券商实时行情 · ${data.symbol}</h3>
    <div class="broker-metrics">
      ${[
        ["最新价", fmt(quote.last_price)],
        ["今开", fmt(quote.open)],
        ["最高", fmt(quote.high)],
        ["最低", fmt(quote.low)],
        ["昨收", fmt(quote.previous_close)],
        ["成交量", fmtAmount(quote.volume)],
        ["成交额", fmtAmount(quote.amount)],
        ["时间", quote.time || "--"],
      ].map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("")}
    </div>
    <div class="broker-book">
      <div><strong>买盘</strong>${brokerLevels(quote.bid_price, quote.bid_volume, "买")}</div>
      <div><strong>卖盘</strong>${brokerLevels(quote.ask_price, quote.ask_volume, "卖")}</div>
    </div>
  `;
}

function renderBrokerAccount(data) {
  const target = $("#brokerAccountResult");
  if (!target) return;
  if (!data?.available) {
    target.innerHTML = `<div class="notice-box">${data?.message || "券商账户未连接"}</div>`;
    return;
  }
  const asset = data.asset || {};
  const positions = data.positions || [];
  target.innerHTML = `
    <h3>券商账户快照</h3>
    <div class="broker-metrics">
      ${Object.entries(asset).slice(0, 8).map(([label, value]) => `<div><span>${label}</span><strong>${fmtReadable(value)}</strong></div>`).join("") || `<div><span>账户</span><strong>暂无资产字段</strong></div>`}
    </div>
    <table class="terminal-table broker-position-table">
      <thead><tr><th>代码</th><th>名称</th><th>数量</th><th>可用</th><th>成本</th><th>市值/价格</th></tr></thead>
      <tbody>${positions.slice(0, 20).map((row) => `<tr>
        <td>${row.stock_code || row.code || row.symbol || "-"}</td>
        <td>${row.stock_name || row.name || "-"}</td>
        <td>${fmtReadable(row.volume ?? row.total_volume ?? row.m_nVolume)}</td>
        <td>${fmtReadable(row.can_use_volume ?? row.available_volume ?? row.m_nCanUseVolume)}</td>
        <td>${fmtReadable(row.open_price ?? row.cost_price ?? row.m_dOpenPrice)}</td>
        <td>${fmtReadable(row.market_value ?? row.last_price ?? row.m_dMarketValue)}</td>
      </tr>`).join("") || emptyRow(6, "券商未返回持仓")}</tbody>
    </table>
  `;
}

function brokerLevels(prices = [], volumes = [], prefix = "") {
  return (prices || []).slice(0, 5).map((price, index) => `
    <p><span>${prefix}${index + 1}</span><strong>${fmtReadable(price)}</strong><em>${fmtAmount((volumes || [])[index])}</em></p>
  `).join("") || `<p><span>--</span><strong>暂无</strong><em>--</em></p>`;
}

function renderHotRows() {
  $("#hotRows").innerHTML = (state.hotRows || []).slice(0, 8).map((row) => `<button class="hot-pill" data-symbol="${row.symbol}">
    <strong>${row.symbol}</strong><span>${row.name}</span>${row.score ? `<span>${fmt(row.score)}</span>` : ""}
  </button>`).join("") || `<span class="hot-pill">暂无热门候选</span>`;
  $$("#hotRows .hot-pill[data-symbol]").forEach((button) => {
    button.addEventListener("click", () => {
      $("#homeSymbolInput").value = button.dataset.symbol;
      $("#homeAnalyzeBtn").click();
    });
  });
}

function renderHomeResult(data, options = {}) {
  $("#homeResult").classList.remove("hidden");
  const signal = data.signal || {};
  const stats = data.stats || {};
  const settings = data.settings || {};
  $("#homeResultTitle").textContent = `${data.symbol} ${data.name}`;
  $("#homeResultSignal").textContent = `${settings.strategy_name || "策略"} / ${signal.action || "WAIT"} / ${fmt(signal.score)}`;
  const latest = data.latest || {};
  const changePct = Number(latest.pct_change ?? stats.return_5d ?? 0);
  const close = Number(latest.close ?? stats.latest_close ?? 0);
  const changeValue = latest.open ? close - Number(latest.open) : 0;
  const up = changePct >= 0;
  $("#homeQuotePrice").textContent = fmt(close);
  $("#homeQuotePrice").style.color = up ? "#ff4d57" : "#22b14c";
  $("#homeQuoteChange").textContent = `${changeValue >= 0 ? "+" : ""}${fmt(changeValue)}  ${changePct >= 0 ? "+" : ""}${fmtPctValue(changePct)}`;
  $("#homeQuoteChange").style.color = up ? "#ff4d57" : "#22b14c";
  $("#homeQuoteStats").innerHTML = [
    ["高", fmt(latest.high)],
    ["低", fmt(latest.low)],
    ["开", fmt(latest.open)],
    ["量", fmtAmount(latest.volume)],
    ["额", fmtAmount(latest.amount)],
    ["振幅", fmtPctValue(calcAmplitude(latest))],
    ["20日", fmtPctValue(stats.return_20d)],
    ["60日", fmtPctValue(stats.return_60d)],
    ["回测", data.backtest?.available ? fmtPct(data.backtest.total_return) : "未测"],
  ].map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("");
  $("#homeMainForce").textContent = `主力推断：${data.main_force?.label || "--"} ${data.main_force?.score ?? ""}`;
  $("#homePolicySummary").textContent = `政策/新闻：${data.policy_summary?.sentiment || "中性"}`;
  const freshness = data.data_freshness || {};
  const stamp = freshness.time ? `${freshness.date} ${freshness.time}` : (freshness.date || "--");
  const freshnessLabel = freshness.realtime ? (freshness.estimated ? "实时估算" : "实时") : "估算/缓存";
  $("#homeDataFreshness").textContent = `数据：${freshnessLabel} ${stamp}`;
  state.homeChartMode = options.preserveChartMode ? (state.homeChartMode || "minute") : "minute";
  $$(".market-tab").forEach((item) => item.classList.toggle("active", item.dataset.homeChart === state.homeChartMode));
  renderHomeTerminalView();
}

function renderHomeTerminalView() {
  const data = state.symbolAnalysis;
  if (!data) return;
  const mode = state.homeChartMode || "minute";
  $("#homeInfoPanel").classList.remove("active");
  $("#homeInfoPanel").innerHTML = "";
  $("#homeMarketChart").style.display = "block";
  if (mode === "minute") {
    renderHomeMinuteChart(data.intraday?.latest || [], data);
  } else if (mode === "five") {
    renderHomeMinuteChart(data.intraday?.five_day || [], data, true);
  } else if (["daily", "weekly", "monthly"].includes(mode)) {
    renderHomeKlineChart(data.charts?.[mode] || data.chart || [], data);
  } else {
    $("#homeMarketChart").style.display = "none";
    $("#homeInfoPanel").classList.add("active");
    if (mode === "funds") renderHomeFundsPanel(data);
    if (mode === "chips") renderHomeChipsPanel(data);
    if (mode === "news") renderHomeNewsPanel(data);
    if (mode === "strategy") renderHomeStrategyPanel(data);
  }
  renderHomeOrderBook(data);
}

function renderHomeMinuteChart(rows, data, isFiveDay = false) {
  const target = $("#homeMarketChart");
  if (!target || !window.echarts) return;
  window.echarts.dispose(target);
  const chart = window.echarts.init(target, "dark");
  const xData = rows.map((row) => isFiveDay ? row.datetime.slice(5) : row.time);
  const closeData = rows.map((row) => row.close);
  const avgData = rows.map((row) => row.avg || row.close);
  const volumeData = rows.map((row, index) => {
    const prev = rows[index - 1]?.close ?? row.open ?? row.close;
    return {
      value: row.volume,
      itemStyle: { color: Number(row.close) >= Number(prev) ? "#ff4d57" : "#22b14c" },
    };
  });
  const title = data.intraday?.source || "分时";
  chart.setOption({
    backgroundColor: "#0b0d0f",
    animation: false,
    title: { text: title, left: 12, top: 8, textStyle: { color: "#d7dce1", fontSize: 13 } },
    tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 58, right: 18, top: 42, height: 300 },
      { left: 58, right: 18, top: 382, height: 120 },
    ],
    xAxis: [
      { type: "category", data: xData, boundaryGap: false, axisLine: { lineStyle: { color: "#333a40" } }, axisLabel: { color: "#9aa3aa" } },
      { type: "category", gridIndex: 1, data: xData, boundaryGap: true, axisLine: { lineStyle: { color: "#333a40" } }, axisLabel: { color: "#9aa3aa" } },
    ],
    yAxis: [
      { scale: true, splitLine: { lineStyle: { color: "#242a30" } }, axisLabel: { color: "#9aa3aa" } },
      { scale: true, gridIndex: 1, splitLine: { lineStyle: { color: "#242a30" } }, axisLabel: { color: "#9aa3aa" } },
    ],
    dataZoom: isFiveDay ? [{ type: "inside", xAxisIndex: [0, 1], start: 55, end: 100 }] : [],
    series: [
      { name: "最新", type: "line", data: closeData, showSymbol: false, smooth: true, lineStyle: { color: "#d7b5ff", width: 1.5 } },
      { name: "均价", type: "line", data: avgData, showSymbol: false, smooth: true, lineStyle: { color: "#d99a31", width: 1.4 } },
      { name: "分时量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: volumeData },
    ],
  });
}

function renderHomeKlineChart(rows, data) {
  const target = $("#homeMarketChart");
  if (!target || !window.echarts) return;
  window.echarts.dispose(target);
  const chart = window.echarts.init(target, "dark");
  const dates = rows.map((row) => row.date);
  const kData = rows.map((row) => [row.open, row.close, row.low, row.high]);
  const volumes = rows.map((row) => ({
    value: row.volume,
    itemStyle: { color: Number(row.close) >= Number(row.open) ? "#ff4d57" : "#22b14c" },
  }));
  const macdBars = rows.map((row) => ({
    value: row.macd_hist,
    itemStyle: { color: Number(row.macd_hist || 0) >= 0 ? "#ff4d57" : "#22b14c" },
  }));
  chart.setOption({
    backgroundColor: "#0b0d0f",
    animation: false,
    legend: { top: 8, textStyle: { color: "#aab2b8" }, data: ["K线", "MA5", "MA20", "MA60", "成交量", "MACD", "DIF", "DEA"] },
    tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 58, right: 18, top: 44, height: 285 },
      { left: 58, right: 18, top: 365, height: 85 },
      { left: 58, right: 18, top: 485, height: 85 },
    ],
    xAxis: [
      { type: "category", data: dates, boundaryGap: false, axisLine: { lineStyle: { color: "#333a40" } }, axisLabel: { color: "#9aa3aa" } },
      { type: "category", gridIndex: 1, data: dates, boundaryGap: false, axisLabel: { show: false } },
      { type: "category", gridIndex: 2, data: dates, boundaryGap: false, axisLabel: { color: "#9aa3aa" } },
    ],
    yAxis: [
      { scale: true, splitLine: { lineStyle: { color: "#242a30" } }, axisLabel: { color: "#9aa3aa" } },
      { scale: true, gridIndex: 1, splitLine: { lineStyle: { color: "#242a30" } }, axisLabel: { color: "#9aa3aa" } },
      { scale: true, gridIndex: 2, splitLine: { lineStyle: { color: "#242a30" } }, axisLabel: { color: "#9aa3aa" } },
    ],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1, 2], start: 45, end: 100 }],
    series: [
      {
        name: "K线",
        type: "candlestick",
        data: kData,
        itemStyle: { color: "#ff4d57", color0: "#22b14c", borderColor: "#ff4d57", borderColor0: "#22b14c" },
      },
      homeLine("MA5", rows.map((row) => row.ma5), "#c6dcff"),
      homeLine("MA20", rows.map((row) => row.ma20), "#d99a31"),
      homeLine("MA60", rows.map((row) => row.ma60), "#af7cff"),
      { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: volumes },
      { name: "MACD", type: "bar", xAxisIndex: 2, yAxisIndex: 2, data: macdBars },
      homeLine("DIF", rows.map((row) => row.macd), "#80c7ff", 2, 2),
      homeLine("DEA", rows.map((row) => row.macd_signal), "#ff9d52", 2, 2),
    ],
  });
}

function homeLine(name, data, color, xAxisIndex = 0, yAxisIndex = 0) {
  return { name, type: "line", xAxisIndex, yAxisIndex, data, showSymbol: false, smooth: true, lineStyle: { color, width: 1.3 } };
}

function renderHomeOrderBook(data) {
  const rows = data.order_book?.rows || [];
  const latestPrice = Number(data.latest?.close || 0);
  const fallback = rows.slice(0, 10).map((row) => {
    const keys = Object.keys(row);
    return { label: row.item || row.项目 || keys[0], price: row.value || row.值 || row[keys[1]], amount: "" };
  });
  let bookRows = fallback;
  if (!data.order_book?.available) {
    bookRows = [];
    for (let i = 5; i >= 1; i--) bookRows.push({ label: `卖${i}`, price: latestPrice ? latestPrice + i * 0.001 : "--", amount: "--" });
    for (let i = 1; i <= 5; i++) bookRows.push({ label: `买${i}`, price: latestPrice ? latestPrice - i * 0.001 : "--", amount: "--" });
  }
  $("#homeOrderBook").innerHTML = bookRows.slice(0, 14).map((row) => {
    const price = Number(row.price);
    const up = !Number.isNaN(price) && price >= latestPrice;
    return `<div class="book-row">
      <span>${row.label || "-"}</span>
      <span class="price" style="color:${up ? "#ff4d57" : "#22b14c"}">${fmtReadable(row.price)}</span>
      <span class="amount">${fmtReadable(row.amount)}</span>
    </div>`;
  }).join("");
}

function renderHomeFundsPanel(data) {
  const rows = data.capital?.rows || [];
  const summary = data.capital?.summary || {};
  $("#homeInfoPanel").innerHTML = `
    <h3>资金流</h3>
    <p>近5日主力：${fmtAmount(summary.five_day_main_net)}，方向：${summary.direction || "--"}，强度：${fmt(summary.strength)}</p>
    <table class="terminal-table"><thead><tr><th>日期</th><th>主力净额</th><th>超大单</th><th>涨跌幅</th></tr></thead>
    <tbody>${rows.slice(-12).reverse().map((row) => `<tr><td>${row.date}</td><td>${fmtAmount(row.main_net)}</td><td>${fmtAmount(row.super_net)}</td><td>${fmtPctValue(row.pct_change)}</td></tr>`).join("")}</tbody></table>
  `;
}

function renderHomeChipsPanel(data) {
  const peaks = data.chips?.peaks || [];
  $("#homeInfoPanel").innerHTML = `
    <h3>筹码峰</h3>
    <p>来源：${data.chips?.source || "--"}。峰值可作为压力/支撑区参考。</p>
    <table class="terminal-table"><thead><tr><th>价格区</th><th>筹码强度</th><th>成交量估算</th></tr></thead>
    <tbody>${peaks.map((row) => `<tr><td>${fmt(row.price)}</td><td>${fmt(row.weight)}</td><td>${fmtAmount(row.volume)}</td></tr>`).join("")}</tbody></table>
  `;
}

function renderHomeNewsPanel(data) {
  const rows = data.news?.rows || [];
  $("#homeInfoPanel").innerHTML = `
    <h3>资讯 / 政策</h3>
    <p>${data.policy_summary?.summary || "暂无摘要"}</p>
    <div class="terminal-news">${rows.slice(0, 8).map((row) => `<article><strong>${row.title || "-"}</strong><span>${row.time || ""} ${row.source || ""} · ${row.sentiment || "中性"}</span><p>${truncate(row.content || "", 110)}</p></article>`).join("")}</div>
  `;
}

function renderHomeStrategyPanel(data) {
  const advice = data.advice || {};
  const force = data.main_force || {};
  const backtest = data.backtest || {};
  $("#homeInfoPanel").innerHTML = `
    <h3>AI策略 / 量化结论</h3>
    <p>${advice.summary || ""}</p>
    <p>${advice.trade || ""}</p>
    <p>综合信号：${data.signal?.action || "WAIT"}，分数 ${fmt(data.signal?.score)}。${data.signal?.reason || ""}</p>
    <p>主力推断：${force.label || "--"}，评分 ${fmt(force.score)}。${(force.reasons || []).join("；")}</p>
    <p>回测：${backtest.available ? `收益 ${fmtPct(backtest.total_return)}，最大回撤 ${fmtPct(backtest.max_drawdown)}，交易 ${backtest.trade_count || 0} 次` : (backtest.reason || "未回测")}</p>
  `;
}

function loadHoldings() {
  try {
    state.holdings = JSON.parse(localStorage.getItem("quant_holdings") || "[]");
  } catch {
    state.holdings = [];
  }
}

function saveHoldings() {
  localStorage.setItem("quant_holdings", JSON.stringify(state.holdings));
}

function addHolding() {
  const rawSymbol = $("#holdingSymbol").value.trim().replace(/\D/g, "");
  const symbol = rawSymbol ? rawSymbol.padStart(6, "0") : "";
  const name = $("#holdingName").value.trim() || symbol;
  const shares = Number($("#holdingShares").value || 0);
  const cost = Number($("#holdingCost").value || 0);
  if (!symbol || shares <= 0 || cost <= 0) {
    toast("请填写代码、数量和成本价");
    return;
  }
  const existing = state.holdings.find((row) => row.symbol === symbol);
  if (existing) {
    existing.name = name;
    existing.shares = shares;
    existing.cost = cost;
  } else {
    state.holdings.push({ symbol, name, shares, cost });
  }
  saveHoldings();
  renderHoldings();
  $("#holdingSymbol").value = "";
  $("#holdingName").value = "";
  $("#holdingShares").value = "";
  $("#holdingCost").value = "";
}

function renderHoldings() {
  const spotMap = new Map((state.snapshot || []).map((row) => [row.symbol, row]));
  $("#holdingRows").innerHTML = (state.holdings || []).map((row) => {
    const spot = spotMap.get(row.symbol);
    const price = Number(spot?.price || row.cost);
    const value = price * Number(row.shares);
    const pnl = (price - Number(row.cost)) * Number(row.shares);
    const pnlClass = pnl >= 0 ? "positive" : "negative";
    return `<tr>
      <td>${row.symbol}</td>
      <td>${row.name}</td>
      <td>${fmt(row.shares)}</td>
      <td>${fmt(row.cost)}</td>
      <td>${fmt(price)}</td>
      <td>${fmtMoney(value)}</td>
      <td class="${pnlClass}">${fmtMoney(pnl)}</td>
      <td><button data-remove-holding="${row.symbol}">删除</button></td>
    </tr>`;
  }).join("") || emptyRow(8, "暂无持仓，先在上方添加");
  $$("[data-remove-holding]").forEach((button) => {
    button.addEventListener("click", () => {
      state.holdings = state.holdings.filter((row) => row.symbol !== button.dataset.removeHolding);
      saveHoldings();
      renderHoldings();
    });
  });
}

function renderSymbolAnalysis() {
  const data = state.symbolAnalysis;
  if (!data) return;
  const signal = data.signal || {};
  const advice = data.advice || {};
  const stats = data.stats || {};
  const backtest = data.backtest || {};

  $("#symbolTitle").textContent = `${data.symbol} ${data.name} · ${data.asset_type === "etf" ? "ETF" : "股票"}`;
  $("#symbolSignal").textContent = `分数 ${fmt(signal.score)} / ${signal.action || "WAIT"}`;
  $("#symbolAction").textContent = signal.action || "WAIT";
  $("#symbolAction").className = `tag ${signal.action || "WAIT"}`;
  $("#symbolAdvice").innerHTML = `
    <strong>${advice.summary || ""}</strong>
    <p>${advice.trade || ""}</p>
    ${(advice.risk_notes || []).map((item) => `<p>${item}</p>`).join("")}
    <p>${signal.reason || ""}</p>
    ${data.main_force ? `<p>主力推断：${data.main_force.label}，评分 ${fmt(data.main_force.score)}。${(data.main_force.reasons || []).join("；")}。${data.main_force.notice || ""}</p>` : ""}
  `;
  $("#symbolStats").innerHTML = [
    ["最新日期", stats.latest_date || "-"],
    ["最新收盘", fmt(stats.latest_close)],
    ["5日收益", fmtPctValue(stats.return_5d)],
    ["20日收益", fmtPctValue(stats.return_20d)],
    ["60日收益", fmtPctValue(stats.return_60d)],
    ["52周高点", fmt(stats.high_52w)],
    ["距52周高点", fmtPctValue(stats.distance_to_52w_high)],
    ["单标的回测收益", backtest.available ? fmtPct(backtest.total_return) : "-"],
    ["单标的最大回撤", backtest.available ? fmtPct(backtest.max_drawdown) : "-"],
  ].map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("");

  $("#symbolBacktestRange").textContent = backtest.available
    ? `${backtest.start_date} 至 ${backtest.end_date}，总收益 ${fmtPct(backtest.total_return)}`
    : "暂无";
  const trades = (backtest.trades || []).slice().reverse();
  $("#symbolTradeRows").innerHTML = trades.map((trade) => `<tr>
    <td>${trade.date}</td>
    <td><span class="tag ${trade.side === "BUY" ? "BUY" : "SELL"}">${trade.side}</span></td>
    <td>${fmt(trade.price)}</td>
    <td>${trade.shares}</td>
    <td>${fmtMoney(trade.amount)}</td>
    <td>${trade.reason || ""}</td>
  </tr>`).join("") || emptyRow(6, "该标的暂无策略交易记录");

  const periodRows = data.charts?.[state.symbolPeriod] || data.chart || [];
  renderKlineChart(periodRows);
  renderMarketInfo(data);
}

function renderMarketInfo(data) {
  renderOrderBook(data.order_book || {});
  renderCapitalFlow(data.capital || {});
  renderChipChart(data.chips || {});
  renderNews(data.news || {});
}

function renderOrderBook(orderBook) {
  $("#orderBookSource").textContent = orderBook.source || "暂无";
  const rows = orderBook.rows || [];
  $("#orderBookRows").innerHTML = rows.slice(0, 24).map((row) => {
    const keys = Object.keys(row);
    const item = row.item || row.项目 || keys[0] || "-";
    const value = row.value || row.值 || row.数值 || row[keys[1]] || "-";
    return `<tr><td>${item}</td><td>${fmtReadable(value)}</td></tr>`;
  }).join("") || emptyRow(2, "盘口数据暂不可用");
}

function renderCapitalFlow(capital) {
  const summary = capital.summary || {};
  $("#capitalSummary").textContent = summary.direction
    ? `${summary.direction} / 5日主力 ${fmtAmount(summary.five_day_main_net)}`
    : capital.source || "暂无";
  const rows = capital.rows || [];
  $("#capitalRows").innerHTML = rows.slice(-12).reverse().map((row) => `<tr>
    <td>${row.date || "-"}</td>
    <td>${fmtAmount(row.main_net)}</td>
    <td>${fmtAmount(row.super_net)}</td>
    <td>${fmtAmount(row.big_net)}</td>
    <td>${fmtPctValue(row.pct_change)}</td>
  </tr>`).join("") || emptyRow(5, "资金流接口暂不可用");
}

function renderChipChart(chips) {
  $("#chipSource").textContent = chips.source || "暂无";
  const target = $("#chipChart");
  if (!target || !window.echarts) return;
  const chart = window.echarts.init(target);
  const profile = (chips.profile || []).slice(0, 18).sort((a, b) => a.price - b.price);
  chart.setOption({
    grid: { left: 64, right: 22, top: 24, bottom: 36 },
    tooltip: { trigger: "axis" },
    xAxis: { type: "value", name: "强度" },
    yAxis: { type: "category", data: profile.map((row) => fmt(row.price)) },
    series: [{
      name: "筹码峰",
      type: "bar",
      data: profile.map((row) => row.weight),
      itemStyle: { color: "#0f766e" },
    }],
  });
}

function renderNews(news) {
  $("#newsSource").textContent = news.source || "暂无";
  const rows = news.rows || [];
  const policy = state.symbolAnalysis?.policy_summary;
  const summary = policy?.available ? `<article class="news-item">
    <strong>政策/新闻摘要：${policy.sentiment || "中性"}</strong>
    <p>${policy.summary || ""}</p>
    <span>${policy.source || "本地摘要"}</span>
  </article>` : "";
  $("#newsRows").innerHTML = summary + (rows.slice(0, 8).map((row) => `<article class="news-item">
    <strong>${row.title || "-"}</strong>
    <span>${row.time || ""} ${row.source || ""} ${row.sentiment ? " · " + row.sentiment : ""}</span>
    <p>${truncate(row.content || "", 86)}</p>
  </article>`).join("") || `<div class="news-item"><strong>暂无新闻/政策数据</strong><p>接口不可用时，可先看资金、筹码和技术信号。</p></div>`);
}

function renderKlineChart(rows) {
  const target = $("#klineChart");
  if (!target || !window.echarts) return;
  const chart = window.echarts.init(target);
  const dates = rows.map((row) => row.date);
  const kData = rows.map((row) => [row.open, row.close, row.low, row.high]);
  const volumes = rows.map((row, index) => ({
    value: row.volume,
    itemStyle: { color: (row.close || 0) >= (row.open || 0) ? "#b42318" : "#087443" },
  }));
  const macdBars = rows.map((row) => ({
    value: row.macd_hist,
    itemStyle: { color: (row.macd_hist || 0) >= 0 ? "#b42318" : "#087443" },
  }));
  chart.setOption({
    animation: false,
    legend: { top: 8, data: ["K线", "MA5", "MA20", "MA60", "成交量", "MACD", "DIF", "DEA"] },
    tooltip: { trigger: "axis", axisPointer: { type: "cross" } },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    grid: [
      { left: 58, right: 24, top: 46, height: 310 },
      { left: 58, right: 24, top: 392, height: 80 },
      { left: 58, right: 24, top: 505, height: 80 },
    ],
    xAxis: [
      { type: "category", data: dates, boundaryGap: false, axisLine: { onZero: false } },
      { type: "category", gridIndex: 1, data: dates, boundaryGap: false, axisLabel: { show: false } },
      { type: "category", gridIndex: 2, data: dates, boundaryGap: false },
    ],
    yAxis: [
      { scale: true, splitArea: { show: true } },
      { scale: true, gridIndex: 1, splitNumber: 2 },
      { scale: true, gridIndex: 2, splitNumber: 2 },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1, 2], start: 45, end: 100 },
      { show: true, xAxisIndex: [0, 1, 2], bottom: 8, height: 22, start: 45, end: 100 },
    ],
    series: [
      {
        name: "K线",
        type: "candlestick",
        data: kData,
        itemStyle: {
          color: "#b42318",
          color0: "#087443",
          borderColor: "#b42318",
          borderColor0: "#087443",
        },
      },
      lineSeries("MA5", rows.map((row) => row.ma5), "#2563eb"),
      lineSeries("MA20", rows.map((row) => row.ma20), "#b45309"),
      lineSeries("MA60", rows.map((row) => row.ma60), "#7c3aed"),
      { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: volumes },
      { name: "MACD", type: "bar", xAxisIndex: 2, yAxisIndex: 2, data: macdBars },
      lineSeries("DIF", rows.map((row) => row.macd), "#2563eb", 2, 2),
      lineSeries("DEA", rows.map((row) => row.macd_signal), "#b45309", 2, 2),
    ],
  });
  window.addEventListener("resize", () => chart.resize(), { once: true });
}

function lineSeries(name, data, color, xAxisIndex = 0, yAxisIndex = 0) {
  return {
    name,
    type: "line",
    xAxisIndex,
    yAxisIndex,
    data,
    smooth: true,
    showSymbol: false,
    lineStyle: { width: 1.3, color },
  };
}

function renderEquityChart() {
  const target = $("#equityChart");
  if (!target || !window.echarts) {
    if (target) target.textContent = "图表库未加载";
    return;
  }
  const chart = window.echarts.init(target);
  const curve = state.backtest?.equity_curve || [];
  chart.setOption({
    grid: { left: 58, right: 24, top: 24, bottom: 42 },
    tooltip: { trigger: "axis" },
    xAxis: { type: "category", data: curve.map((row) => row.date), boundaryGap: false },
    yAxis: { type: "value", scale: true },
    series: [{
      name: "权益",
      type: "line",
      smooth: true,
      showSymbol: false,
      data: curve.map((row) => row.equity),
      lineStyle: { width: 2, color: "#0f766e" },
      areaStyle: { color: "rgba(15, 118, 110, 0.10)" },
    }],
  });
  window.addEventListener("resize", () => chart.resize(), { once: true });
}

function emptyRow(colspan, text) {
  return `<tr><td colspan="${colspan}">${text}</td></tr>`;
}

function fmt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  return Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 3 });
}

function fmtPct(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  return `${(Number(value) * 100).toFixed(2)}%`;
}

function fmtPctValue(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  return `${Number(value).toFixed(2)}%`;
}

function calcAmplitude(row) {
  const high = Number(row?.high);
  const low = Number(row?.low);
  const open = Number(row?.open || row?.close);
  if (!open || Number.isNaN(high) || Number.isNaN(low)) return null;
  return (high - low) / open * 100;
}

function fmtMoney(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  return `￥${Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 2 })}`;
}

function fmtAmount(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "-";
  const num = Number(value);
  if (Math.abs(num) >= 100000000) return `${(num / 100000000).toFixed(2)} 亿`;
  if (Math.abs(num) >= 10000) return `${(num / 10000).toFixed(2)} 万`;
  return fmt(num);
}

function fmtReadable(value) {
  if (typeof value === "number") return fmt(value);
  if (value === null || value === undefined || value === "") return "-";
  return String(value);
}

function truncate(text, length) {
  if (!text) return "";
  const value = String(text);
  return value.length > length ? `${value.slice(0, length)}...` : value;
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.classList.add("show");
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => node.classList.remove("show"), 3200);
}
