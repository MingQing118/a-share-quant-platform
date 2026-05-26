const state = {
  health: null,
  signals: [],
  backtest: null,
  snapshot: [],
  symbolAnalysis: null,
  symbolPeriod: "daily",
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

document.addEventListener("DOMContentLoaded", () => {
  bindTabs();
  bindActions();
  refreshAll();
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
  await Promise.allSettled([loadHealth(), loadSnapshot(), loadLatestSignals(), loadLatestBacktest()]);
  await loadPlan();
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
