"use strict";

const state = {
  frames: [
    { s0: 40, s1: 100 },
    { s0: 101, s1: 160 },
  ],
  flips: { 0: [17, 18, 20] },
};

const $ = (sel) => document.querySelector(sel);

function codeBits(frame) {
  // Encoder, MSB-first, 8+8 bits, tail 00, then the differential pair.
  const payload = [];
  for (const v of [frame.s0, frame.s1]) {
    for (let i = 7; i >= 0; i--) payload.push((v >> i) & 1);
  }
  payload.push(0, 0);
  const bits = [];
  let b = 0, c = 0;
  for (const a of payload) {
    bits.push(a ^ b ^ c, a ^ c);
    c = b; b = a;
  }
  return bits;
}

function flipsOf(i) {
  return state.flips[i] || (state.flips[i] = []);
}

function renderFrames() {
  const host = $("#frames");
  host.innerHTML = "";
  state.frames.forEach((frame, i) => {
    const el = document.createElement("div");
    el.className = "frame";

    const head = document.createElement("div");
    head.className = "frame-head";
    head.innerHTML = `<strong>第 ${i + 1} 帧</strong>`;

    for (const key of ["s0", "s1"]) {
      const label = document.createElement("label");
      label.textContent = key === "s0" ? "样点 1" : "样点 2";
      const input = document.createElement("input");
      input.type = "number";
      input.min = "0"; input.max = "255"; input.value = String(frame[key]);
      input.addEventListener("change", () => {
        const v = parseInt(input.value, 10);
        frame[key] = Number.isFinite(v) ? Math.max(0, Math.min(255, v)) : 0;
        input.value = String(frame[key]);
        renderFrames();
      });
      label.appendChild(document.createTextNode(" "));
      label.appendChild(input);
      head.appendChild(label);
    }

    const clear = document.createElement("button");
    clear.textContent = "清除本帧翻转";
    clear.addEventListener("click", () => {
      state.flips[i] = [];
      renderFrames();
    });
    head.appendChild(clear);

    if (state.frames.length > 1) {
      const del = document.createElement("button");
      del.textContent = "删除";
      del.addEventListener("click", () => {
        state.frames.splice(i, 1);
        state.flips = {};
        renderFrames();
      });
      head.appendChild(del);
    }
    el.appendChild(head);

    const bits = codeBits(frame);
    const flipped = new Set(flipsOf(i));
    const grid = document.createElement("div");
    grid.className = "bits";
    bits.forEach((v, pos) => {
      const oneBased = pos + 1;
      const btn = document.createElement("button");
      btn.className = "bit" + (flipped.has(oneBased) ? " on" : "") +
        (oneBased >= 17 ? " tail" : "");
      btn.title = `第 ${oneBased} 位，发送值 ${v}` +
        (oneBased >= 17 ? "（帧尾零）" : "");
      btn.innerHTML = `<span class="n">${oneBased}</span>` +
        `<span class="v">${v ^ (flipped.has(oneBased) ? 1 : 0)}</span>`;
      btn.addEventListener("click", () => {
        const set = new Set(flipsOf(i));
        if (set.has(oneBased)) set.delete(oneBased); else set.add(oneBased);
        state.flips[i] = Array.from(set).sort((x, y) => x - y);
        renderFrames();
      });
      grid.appendChild(btn);
    });
    el.appendChild(grid);
    host.appendChild(el);
  });
}

function renderResult(res) {
  const summary = $("#summary");
  summary.innerHTML = "";
  const add = (label, value) => {
    const d = document.createElement("div");
    d.innerHTML = `<span>${label}</span><b>${value}</b>`;
    summary.appendChild(d);
  };
  add("仿真来源", res.source === "verilog" ? "Verilog 接收模块" : "Python 参考模型");
  add("首帧完成→首点", res.latency === null ? "—" : `${res.latency} 拍`);
  add("补音点数", res.played.filter((p) => p.patched).length);

  const tbody = $("#beats tbody");
  tbody.innerHTML = "";
  res.played.forEach((p) => {
    const tr = document.createElement("tr");
    if (p.patched) tr.className = "patched";
    const source = p.source === "mean" ? "前后均值"
      : p.source === "128" ? "缺邻点 → 128" : "原样";
    tr.innerHTML = `<td>${p.index + 1}</td><td>${p.value}</td>` +
      `<td>${p.patched ? "是" : "否"}</td><td>${source}</td>`;
    tbody.appendChild(tr);
  });

  const detail = $("#detail");
  detail.innerHTML = "";
  res.detail.forEach((d) => {
    const el = document.createElement("div");
    el.className = "frame-detail";
    const disp = d.disputed_bits.length
      ? `<span class="disp">有分歧的码位：${d.disputed_bits.join(", ")}</span>`
      : "无分歧码位";
    const flipped = d.distance_bits.length
      ? `翻转位（1 起算）：${d.distance_bits.join(", ")}` : "未注入翻转";
    el.innerHTML =
      `<h3>第 ${d.frame + 1} 帧 · 最小距离 ${d.distance}</h3>` +
      `<p class="mono">实际码串 ${res.code_words[d.frame]}</p>` +
      `<p>${flipped}</p>` +
      `<p>样点 1 = ${d.sample0.value}（${d.sample0.agreed ? "取值一致" : "有分歧"}），` +
      `样点 2 = ${d.sample1.value}（${d.sample1.agreed ? "取值一致" : "有分歧"}）</p>` +
      `<p>${disp}</p>`;
    detail.appendChild(el);
  });
}

async function run() {
  const status = $("#status");
  status.className = "status";
  status.textContent = "仿真中…";
  try {
    const resp = await fetch("/api/decode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ frames: state.frames, flips: state.flips }),
    });
    const body = await resp.json();
    if (!resp.ok) throw new Error(body.error || resp.statusText);
    renderResult(body);
    status.textContent = `已输出 ${body.played.length} 个样点`;
  } catch (err) {
    status.className = "status bad";
    status.textContent = "出错：" + err.message;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("#add-frame").addEventListener("click", () => {
    state.frames.push({ s0: 0, s1: 0 });
    renderFrames();
  });
  $("#run").addEventListener("click", run);
  renderFrames();
  run();
});
