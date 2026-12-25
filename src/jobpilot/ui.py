from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import webbrowser
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from jobpilot import db as jdb
from jobpilot import state_machine, store
from jobpilot.common import now, shanghai_today

UI_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>JobPilot · 实时监控台</title>
  <style>
    :root {
      --bg: #f6f7f9;
      --card: #ffffff;
      --border: #e5e7eb;
      --border-soft: #eef0f3;
      --fg: #111827;
      --muted: #6b7280;
      --primary: #2563eb;
      --primary-fg: #ffffff;
      --success: #16a34a;
      --warning: #d97706;
      --error: #dc2626;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #0f1115;
        --card: #171a21;
        --border: #262b36;
        --border-soft: #1f242e;
        --fg: #f3f4f6;
        --muted: #9ca3af;
        --primary: #3b82f6;
        --primary-fg: #ffffff;
        --success: #22c55e;
        --warning: #f59e0b;
        --error: #ef4444;
      }
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--fg);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", sans-serif;
      font-size: 14px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }
    .wrap { max-width: 1040px; margin: 0 auto; padding: 20px 16px 36px; display: flex; flex-direction: column; gap: 16px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 14px; }
    .status-bar { padding: 16px; display: flex; flex-direction: column; gap: 12px; }
    .status-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
    .status-left { display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1; }
    .dot-box {
      width: 36px; height: 36px; border-radius: 10px; background: var(--bg); border: 1px solid var(--border-soft);
      display: flex; align-items: center; justify-content: center; flex-shrink: 0;
    }
    .dot { width: 10px; height: 10px; border-radius: 999px; background: var(--success); animation: pulse 1.6s ease-in-out infinite; }
    .dot.warn { background: var(--warning); }
    .dot.err { background: var(--error); animation: none; }
    @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: .4; transform: scale(.8); } }
    .status-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-weight: 600; }
    .status-now { color: var(--primary); font-weight: 500; }
    .status-sub { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .pill-meta {
      font-size: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      color: var(--muted); background: var(--bg); border: 1px solid var(--border-soft);
      border-radius: 8px; padding: 4px 10px; white-space: nowrap;
    }
    .progress-row { display: flex; align-items: center; gap: 12px; }
    .bar-track { flex: 1; height: 8px; border-radius: 999px; background: var(--bg); border: 1px solid var(--border-soft); overflow: hidden; }
    .bar-fill { height: 100%; border-radius: 999px; background: var(--primary); transition: width .35s ease; }
    .bar-text { font-size: 12px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--muted); white-space: nowrap; }
    .bar-text strong { color: var(--fg); }

    .nav { display: flex; align-items: center; justify-content: space-between; gap: 10px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }
    .tabs { display: flex; gap: 6px; overflow-x: auto; }
    .tab-btn {
      border: 0; background: transparent; color: var(--muted); font-size: 14px; font-weight: 500;
      padding: 6px 14px; border-radius: 8px; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;
    }
    .tab-btn:hover { background: var(--card); color: var(--fg); }
    .tab-btn.active { background: var(--primary); color: var(--primary-fg); }
    .badge-red { background: var(--error); color: #fff; font-size: 11px; font-family: ui-monospace, monospace; border-radius: 999px; padding: 1px 6px; }
    .search {
      font-size: 12px; padding: 6px 12px; border-radius: 8px; background: var(--card);
      border: 1px solid var(--border); color: var(--fg); outline: none; width: 190px;
    }
    .search:focus { border-color: var(--primary); }

    .hidden { display: none !important; }
    .grid-feed { display: grid; grid-template-columns: 7fr 5fr; gap: 16px; align-items: start; }
    @media (max-width: 780px) { .grid-feed { grid-template-columns: 1fr; } .search { display: none; } }

    .filters { display: flex; gap: 6px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 8px; }
    .filter-pill {
      font-size: 12px; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border);
      background: transparent; color: var(--muted); cursor: pointer; white-space: nowrap;
    }
    .filter-pill.active { background: var(--card); border-color: var(--primary); color: var(--fg); font-weight: 500; }

    .job-list { display: flex; flex-direction: column; gap: 8px; }
    .job-row {
      width: 100%; text-align: left; background: var(--card); border: 1px solid var(--border); border-radius: 12px;
      padding: 12px 14px; cursor: pointer; display: flex; flex-direction: column; gap: 6px; color: var(--fg);
    }
    .job-row:hover, .job-row.selected { border-color: var(--primary); }
    .job-row-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .job-row-name { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
    .company { font-weight: 600; font-size: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .role { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .job-row-sub { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--muted); }
    .summary-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .meta-time { font-family: ui-monospace, monospace; flex-shrink: 0; }

    .tag { font-size: 12px; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border); white-space: nowrap; font-weight: 500; }
    .tag.primary { border-color: var(--primary); color: var(--primary); }
    .tag.success { border-color: var(--success); color: var(--success); }
    .tag.warning { border-color: var(--warning); color: var(--warning); }
    .tag.muted { border-color: var(--border); color: var(--muted); }

    .detail { padding: 16px; display: flex; flex-direction: column; gap: 14px; }
    .detail-box { background: var(--bg); border: 1px solid var(--border-soft); border-radius: 10px; padding: 10px 12px; font-size: 12px; line-height: 1.6; }
    .section-label { font-size: 12px; color: var(--muted); font-weight: 500; margin-bottom: 6px; }
    .stage-btns { display: flex; flex-wrap: wrap; gap: 6px; }
    .btn {
      font-size: 12px; padding: 6px 11px; border-radius: 8px; border: 1px solid var(--border);
      background: var(--bg); color: var(--fg); cursor: pointer;
    }
    .btn:hover { border-color: var(--primary); }
    .btn.primary { background: var(--primary); border-color: var(--primary); color: var(--primary-fg); font-weight: 500; }
    .btn.danger:hover { border-color: var(--error); color: var(--error); }
    .timeline { display: flex; flex-direction: column; gap: 8px; border-top: 1px solid var(--border-soft); padding-top: 12px; }
    .tl-item { display: flex; gap: 10px; font-size: 12px; }
    .tl-time { font-family: ui-monospace, monospace; color: var(--muted); flex-shrink: 0; }

    .inbox-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
    @media (max-width: 780px) { .inbox-grid { grid-template-columns: 1fr; } }
    .inbox-card { padding: 16px; display: flex; flex-direction: column; justify-content: space-between; gap: 12px; }
    .draft-area {
      width: 100%; border-radius: 10px; padding: 10px; font-size: 12px; line-height: 1.5;
      background: var(--bg); border: 1px solid var(--border); color: var(--fg); resize: vertical; font-family: inherit;
    }
    .draft-area:focus { outline: none; border-color: var(--primary); }
    .actions-end { display: flex; justify-content: flex-end; gap: 8px; }

    .kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
    @media (max-width: 640px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    .kpi { padding: 16px; }
    .kpi-val { font-size: 22px; font-weight: 600; font-family: ui-monospace, monospace; margin: 4px 0; }
    .funnel-card { padding: 18px; display: flex; flex-direction: column; gap: 14px; }
    .funnel-row { display: flex; flex-direction: column; gap: 4px; }
    .funnel-top { display: flex; justify-content: space-between; font-size: 12px; }
    .empty { padding: 36px 16px; text-align: center; color: var(--muted); font-size: 13px; }
    .toast {
      position: fixed; right: 18px; bottom: 18px; background: var(--fg); color: var(--bg);
      padding: 8px 14px; border-radius: 10px; font-size: 12px; opacity: 0; pointer-events: none; transition: opacity .2s;
    }
    .toast.show { opacity: 1; }
  </style>
</head>
<body>
  <div class="wrap">
    <section class="card status-bar">
      <div class="status-top">
        <div class="status-left">
          <div class="dot-box"><span id="statusDot" class="dot"></span></div>
          <div style="min-width:0">
            <div class="status-title">
              <span id="statusHeadline">实时同步中</span>
              <span id="statusNow" class="status-now">等待任务执行…</span>
            </div>
            <div id="statusSub" class="status-sub">只读 SSE 连接，不抢占浏览器全局锁</div>
          </div>
        </div>
        <span id="driverMeta" class="pill-meta">SSE · connecting</span>
      </div>
      <div class="progress-row">
        <div class="bar-track"><div id="barFill" class="bar-fill" style="width:0%"></div></div>
        <div id="barText" class="bar-text">今日已投 <strong>0</strong> / 150</div>
      </div>
    </section>

    <nav class="nav">
      <div class="tabs">
        <button class="tab-btn active" data-tab="feed">投递动态</button>
        <button class="tab-btn" data-tab="inbox">
          待我拍板
          <span id="inboxPill" class="badge-red hidden">0</span>
        </button>
        <button class="tab-btn" data-tab="funnel">整体进度</button>
      </div>
      <input id="searchBox" class="search" type="text" placeholder="搜公司 / 岗位 / 城市..." />
    </nav>

    <section id="panel-feed" class="grid-feed">
      <div>
        <div id="quickFilters" class="filters"></div>
        <div id="companyList" class="job-list"></div>
      </div>
      <aside id="detailCard" class="card detail"></aside>
    </section>

    <section id="panel-inbox" class="hidden">
      <div class="section-label">涉及报薪资、约面试、换联系方式等高风险动作时，AI 会停在这里等你拍板。可直接修改回复再点「就这么发」。</div>
      <div id="inboxCards" class="inbox-grid"></div>
    </section>

    <section id="panel-funnel" class="hidden" style="display:flex;flex-direction:column;gap:14px;">
      <div id="funnelKpis" class="kpi-grid"></div>
      <div class="card funnel-card">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <strong>岗位状态机转化漏斗</strong>
          <span style="font-size:12px;color:var(--muted);">实时同步 SQLite job_states</span>
        </div>
        <div id="funnelBars" style="display:flex;flex-direction:column;gap:12px;"></div>
      </div>
    </section>
  </div>

  <div id="toast" class="toast"></div>

  <script>
    const STAGE_META = {
      discovered:       { label: '已发现',   tone: 'muted'   },
      shortlisted:      { label: '已入选',   tone: 'primary' },
      contacted:        { label: '已首联',   tone: 'primary' },
      chatting:         { label: '对方已回', tone: 'success' },
      resume_requested: { label: '待收简历', tone: 'warning' },
      resume_sent:      { label: '简历送达', tone: 'success' },
      interview:        { label: '已约面试', tone: 'success' },
      offer:            { label: 'Offer',    tone: 'success' },
      rejected:         { label: '已结束',   tone: 'muted'   },
      skipped:          { label: '已跳过',   tone: 'muted'   },
      pending_intro:    { label: '待补介绍', tone: 'warning' },
    };

    const ui = {
      tab: 'feed',
      filter: 'all',
      query: '',
      selectedJobId: null,
      snapshot: null,
      draftEdits: {},
    };

    function esc(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function shortTime(ts) {
      const s = String(ts || '');
      return (s.length >= 16 && (s[10] === 'T' || s[10] === ' ')) ? s.slice(11, 16) : s.slice(-5);
    }

    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      setTimeout(() => el.classList.remove('show'), 2200);
    }

    function tagHtml(stage) {
      const m = STAGE_META[stage] || { label: stage || '未知', tone: 'muted' };
      return `<span class="tag ${m.tone}">${esc(m.label)}</span>`;
    }

    async function postJson(url, body) {
      const resp = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || '操作失败');
      return data;
    }

    function render() {
      const snap = ui.snapshot;
      if (!snap) return;

      // Tabs
      document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-tab') === ui.tab);
      });
      const approvals = snap.approvals || [];
      const pill = document.getElementById('inboxPill');
      pill.textContent = approvals.length;
      pill.classList.toggle('hidden', approvals.length === 0);
      document.getElementById('panel-feed').classList.toggle('hidden', ui.tab !== 'feed');
      document.getElementById('panel-inbox').classList.toggle('hidden', ui.tab !== 'inbox');
      document.getElementById('panel-funnel').classList.toggle('hidden', ui.tab !== 'funnel');

      // Top bar
      const stats = snap.stats || {};
      const watcher = snap.watcher || {};
      const running = snap.running_tasks || [];
      const dot = document.getElementById('statusDot');
      dot.className = 'dot';
      if (watcher.last_session_state === 'verification' || watcher.last_session_state === 'signed_out') {
        dot.classList.add('err');
      } else if (watcher.last_session_state === 'busy' || watcher.last_session_state === 'unknown') {
        dot.classList.add('warn');
      }

      if (running.length) {
        const cur = running[0];
        const p = cur.payload || {};
        document.getElementById('statusHeadline').textContent = '正在执行';
        document.getElementById('statusNow').textContent = `${p.company || '未知公司'} · ${p.role || cur.kind}${p.city ? '（' + p.city + '）' : ''}`;
        document.getElementById('statusSub').textContent = `任务 #${cur.id} 进行中 · 执行完自动回读气泡并刷新`;
      } else if (watcher.blocked_reason) {
        document.getElementById('statusHeadline').textContent = '需要人工处理';
        document.getElementById('statusNow').textContent = watcher.blocked_reason;
        document.getElementById('statusSub').textContent = '请在原浏览器窗口手动完成登录或验证后继续';
      } else {
        document.getElementById('statusHeadline').textContent = '待命中';
        document.getElementById('statusNow').textContent = `浏览器状态：${watcher.last_session_state || 'unknown'}`;
        document.getElementById('statusSub').textContent = `上次未读轮询：${watcher.last_checked_at || '尚未轮询'} · 只读 SSE 实时监听`;
      }

      document.getElementById('driverMeta').textContent = `driver=${snap.driver} · LIVE`;
      const done = stats.confirmed_outreach || 0;
      const cap = stats.target || 150;
      const pct = Math.min(100, (done / Math.max(1, cap)) * 100);
      document.getElementById('barFill').style.width = `${pct.toFixed(1)}%`;
      const funnel = (snap.pipeline && snap.pipeline.funnel) || {};
      document.getElementById('barText').innerHTML =
        `今日已投 <strong>${done}</strong> / ${cap} · 回复 <strong>${stats.replies_confirmed || 0}</strong> · 面试 <strong>${funnel.interview || 0}</strong>`;

      renderFeed(snap);
      renderInbox(snap);
      renderFunnel(snap);
    }

    function renderFeed(snap) {
      const filters = [
        { key: 'all', label: '全部' },
        { key: 'hot', label: '有进展（回复/简历/面试）' },
        { key: 'contacted', label: '已首联' },
        { key: 'discovered', label: '新发现' },
        { key: 'skipped', label: '已跳过' },
      ];
      const fEl = document.getElementById('quickFilters');
      fEl.innerHTML = filters.map(f =>
        `<button class="filter-pill ${ui.filter === f.key ? 'active' : ''}" data-filter="${f.key}">${f.label}</button>`
      ).join('');
      fEl.querySelectorAll('button').forEach(b => {
        b.addEventListener('click', () => { ui.filter = b.getAttribute('data-filter'); renderFeed(ui.snapshot); });
      });

      const jobs = snap.jobs || [];
      const q = ui.query.trim().toLowerCase();
      const rows = jobs.filter(j => {
        if (ui.filter === 'hot' && !['chatting', 'resume_requested', 'resume_sent', 'interview', 'offer'].includes(j.stage)) return false;
        if (!['all', 'hot'].includes(ui.filter) && j.stage !== ui.filter) return false;
        if (q && !`${j.company} ${j.role} ${j.city} ${j.recruiter}`.toLowerCase().includes(q)) return false;
        return true;
      });

      const listEl = document.getElementById('companyList');
      if (!rows.length) {
        listEl.innerHTML = `<div class="card empty">暂无符合条件的岗位记录（运行 jobpilot favorites、scan 或 wave-outreach 后会实时出现在这里）</div>`;
      } else {
        if (!rows.some(r => r.job_id === ui.selectedJobId)) ui.selectedJobId = rows[0].job_id;
        listEl.innerHTML = rows.map(j => `
          <button class="job-row ${j.job_id === ui.selectedJobId ? 'selected' : ''}" data-job="${j.job_id}">
            <div class="job-row-top">
              <div class="job-row-name">
                <span class="company">${esc(j.company || '未知公司')}</span>
                <span class="role">${esc(j.role || '')}</span>
              </div>
              ${tagHtml(j.pending_intro ? 'pending_intro' : j.stage)}
            </div>
            <div class="job-row-sub">
              <span class="summary-txt">${esc(j.summary || j.note || '已入库，等待后续动作')}</span>
              <span class="meta-time">${esc(j.city || '')}${j.city ? ' · ' : ''}${shortTime(j.updated_at)}</span>
            </div>
          </button>
        `).join('');
        listEl.querySelectorAll('button[data-job]').forEach(b => {
          b.addEventListener('click', () => { ui.selectedJobId = Number(b.getAttribute('data-job')); renderFeed(ui.snapshot); });
        });
      }

      const sel = rows.find(r => r.job_id === ui.selectedJobId);
      const dEl = document.getElementById('detailCard');
      if (!sel) {
        dEl.innerHTML = `<div class="empty">点击左侧任意公司查看话术与状态流转时间线</div>`;
        return;
      }
      const hist = sel.history || [];
      dEl.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div>
            <div style="font-size:16px;font-weight:600;">${esc(sel.company || '未知公司')}</div>
            <div style="font-size:12px;color:var(--muted);margin-top:2px;">${esc(sel.role || '')}${sel.city ? ' · ' + esc(sel.city) : ''}${sel.recruiter ? ' · ' + esc(sel.recruiter) : ''}</div>
          </div>
          ${tagHtml(sel.stage)}
        </div>

        ${sel.intro ? `
          <div>
            <div class="section-label">发给对方的定制自我介绍</div>
            <div class="detail-box">${esc(sel.intro)}</div>
          </div>
        ` : ''}

        <div>
          <div class="section-label">手动推进状态（立即写入状态机）</div>
          <div class="stage-btns">
            ${['chatting', 'resume_requested', 'resume_sent', 'interview', 'offer', 'rejected'].map(st => `
              <button class="btn ${sel.stage === st ? 'primary' : ''}" data-stage="${st}">${STAGE_META[st].label}</button>
            `).join('')}
          </div>
        </div>

        <div class="timeline">
          <div class="section-label" style="margin-bottom:2px;">状态流转时间线</div>
          ${hist.length ? hist.map(h => `
            <div class="tl-item">
              <span class="tl-time">${shortTime(h.changed_at)}</span>
              <span>${esc((STAGE_META[h.from_stage]?.label || h.from_stage) + ' → ' + (STAGE_META[h.to_stage]?.label || h.to_stage))}${h.reason ? '（' + esc(h.reason) + '）' : ''}</span>
            </div>
          `).join('') : '<div style="font-size:12px;color:var(--muted);">暂无流转历史</div>'}
        </div>
      `;

      dEl.querySelectorAll('button[data-stage]').forEach(btn => {
        btn.addEventListener('click', async () => {
          const toStage = btn.getAttribute('data-stage');
          try {
            await postJson(`/api/jobs/${sel.job_id}/stage`, { to_stage: toStage, reason: 'UI 手动更新' });
            showToast(`已更新为「${STAGE_META[toStage].label}」`);
            await fetchSnapshot();
          } catch (err) {
            showToast(err.message);
          }
        });
      });
    }

    function renderInbox(snap) {
      const approvals = snap.approvals || [];
      const el = document.getElementById('inboxCards');
      if (!approvals.length) {
        el.innerHTML = `<div class="card empty" style="grid-column:1/-1;">没有需要你拍板的事项 ✓</div>`;
        return;
      }
      el.innerHTML = approvals.map(t => {
        const p = t.payload || {};
        const draftVal = ui.draftEdits[t.id] !== undefined ? ui.draftEdits[t.id] : (t.draft_text || '');
        return `
          <div class="card inbox-card">
            <div style="display:flex;flex-direction:column;gap:10px;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <div>
                  <strong>${esc(p.company || '未知公司')}</strong>
                  <span style="font-size:12px;color:var(--muted);"> · ${esc(p.role || t.kind)}</span>
                </div>
                <span class="tag warning">${esc(t.approval_reason || '需确认')}</span>
              </div>
              ${p.preview ? `<div class="detail-box">对方消息：“${esc(p.preview)}”</div>` : ''}
              <div>
                <div class="section-label">待发草稿（可直接改字）：</div>
                <textarea class="draft-area" rows="3" data-draft-id="${t.id}">${esc(draftVal)}</textarea>
              </div>
            </div>
            <div class="actions-end">
              <button class="btn danger" data-reject="${t.id}">先不发</button>
              <button class="btn primary" data-approve="${t.id}">就这么发 ✓</button>
            </div>
          </div>
        `;
      }).join('');

      el.querySelectorAll('textarea[data-draft-id]').forEach(ta => {
        ta.addEventListener('input', e => {
          ui.draftEdits[Number(ta.getAttribute('data-draft-id'))] = e.target.value;
        });
      });
      el.querySelectorAll('button[data-approve]').forEach(btn => {
        btn.addEventListener('click', async () => {
          const id = Number(btn.getAttribute('data-approve'));
          const text = (el.querySelector(`textarea[data-draft-id="${id}"]`)?.value || '').trim();
          try {
            await postJson(`/api/tasks/${id}/approve`, { text, note: 'UI 批准' });
            delete ui.draftEdits[id];
            showToast(`任务 #${id} 已批准入队（运行 jobpilot drain 执行）`);
            await fetchSnapshot();
          } catch (err) {
            showToast(err.message);
          }
        });
      });
      el.querySelectorAll('button[data-reject]').forEach(btn => {
        btn.addEventListener('click', async () => {
          const id = Number(btn.getAttribute('data-reject'));
          try {
            await postJson(`/api/tasks/${id}/reject`, { reason: 'UI 取消' });
            delete ui.draftEdits[id];
            showToast(`任务 #${id} 已取消`);
            await fetchSnapshot();
          } catch (err) {
            showToast(err.message);
          }
        });
      });
    }

    function renderFunnel(snap) {
      const stats = snap.stats || {};
      const pipe = snap.pipeline || {};
      const f = pipe.funnel || {};
      const total = Math.max(1, pipe.total_jobs || 0);
      const contacted = (f.contacted || 0) + (f.chatting || 0) + (f.resume_requested || 0) + (f.resume_sent || 0) + (f.interview || 0) + (f.offer || 0);
      const replied = (f.chatting || 0) + (f.resume_requested || 0) + (f.resume_sent || 0) + (f.interview || 0) + (f.offer || 0);

      document.getElementById('funnelKpis').innerHTML = [
        { label: '今日首联', val: `${stats.confirmed_outreach || 0} / ${stats.target || 150}` },
        { label: '累计已首联', val: `${contacted} 家` },
        { label: '进入沟通/简历', val: `${replied} 家` },
        { label: '面试 / Offer', val: `${f.interview || 0} / ${f.offer || 0}` },
      ].map(k => `<div class="card kpi"><div class="section-label">${k.label}</div><div class="kpi-val">${k.val}</div></div>`).join('');

      const rows = [
        { label: '总岗位池', count: pipe.total_jobs || 0 },
        { label: '已完成首联（含后续阶段）', count: contacted },
        { label: '进入实质沟通', count: replied },
        { label: '附件简历已送达', count: (f.resume_sent || 0) + (f.interview || 0) + (f.offer || 0) },
        { label: '已约面试', count: (f.interview || 0) + (f.offer || 0) },
        { label: '已跳过（护栏过滤）', count: f.skipped || 0 },
      ];
      document.getElementById('funnelBars').innerHTML = rows.map(r => {
        const pct = r.count ? Math.max(4, Math.min(100, Math.round((r.count / total) * 100))) : 0;
        return `
          <div class="funnel-row">
            <div class="funnel-top"><span>${r.label}</span><span style="font-family:ui-monospace,monospace;color:var(--muted);">${r.count} 家</span></div>
            <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
          </div>
        `;
      }).join('');
    }

    async function fetchSnapshot() {
      const resp = await fetch('/api/snapshot');
      ui.snapshot = await resp.json();
      render();
    }

    document.querySelectorAll('.tab-btn').forEach(btn => {
      btn.addEventListener('click', () => { ui.tab = btn.getAttribute('data-tab'); render(); });
    });
    document.getElementById('searchBox').addEventListener('input', e => {
      ui.query = e.target.value;
      renderFeed(ui.snapshot);
    });

    function connectSSE() {
      const es = new EventSource('/api/events');
      es.onmessage = ev => {
        try {
          ui.snapshot = JSON.parse(ev.data);
          render();
        } catch (_) {}
      };
      es.onerror = () => {
        document.getElementById('driverMeta').textContent = 'SSE · reconnecting…';
      };
    }

    fetchSnapshot().then(connectSSE);
  </script>
</body>
</html>
"""


def build_ui_snapshot(
    db: sqlite3.Connection,
    *,
    daily_cap: int = 150,
    driver: str = "safari",
    jobs_limit: int = 80,
) -> dict[str, Any]:
    day = shanghai_today()
    stats = store.daily_stats(db, date_str=day, target=daily_cap)
    watcher_state = store.get_watcher_state(db)
    pipeline = state_machine.pipeline_summary(db, recent_limit=20)
    running_tasks = store.list_tasks(db, status="running", limit=3)
    approvals = store.list_tasks(db, status="awaiting_approval", limit=20)

    # Index latest outreach intro & pending_intro status per job_id
    latest_intro: dict[int, str] = {}
    pending_intro_jobs: set[int] = set()
    for row in db.execute(
        """SELECT job_id, status, stage, draft_text FROM task_queue
           WHERE job_id IS NOT NULL AND kind IN ('outreach', 'verify_unknown')
           ORDER BY id ASC"""
    ):
        jid = int(row["job_id"])
        if row["draft_text"]:
            latest_intro[jid] = str(row["draft_text"])
        if row["stage"] == "pending_intro" and row["status"] == "unknown":
            pending_intro_jobs.add(jid)
        elif row["status"] == "confirmed":
            pending_intro_jobs.discard(jid)

    # Index history per job_id
    history_map: dict[int, list[dict[str, Any]]] = {}
    for row in db.execute(
        """SELECT job_id, from_stage, to_stage, reason, changed_at
           FROM job_stage_history ORDER BY id DESC LIMIT 300"""
    ):
        jid = int(row["job_id"])
        bucket = history_map.setdefault(jid, [])
        if len(bucket) < 8:
            bucket.append(dict(row))

    jobs_out = []
    for row in db.execute(
        """SELECT j.id AS job_id, s.raw, s.imported_at,
                  COALESCE(js.stage, 'discovered') AS stage,
                  COALESCE(js.note, '') AS note,
                  COALESCE(js.updated_at, s.imported_at) AS updated_at
           FROM jobs j
           JOIN snapshots s ON s.id = (SELECT MAX(id) FROM snapshots WHERE job_id = j.id)
           LEFT JOIN job_states js ON js.job_id = j.id
           ORDER BY COALESCE(js.updated_at, s.imported_at) DESC, j.id DESC
           LIMIT ?""",
        (max(1, int(jobs_limit)),),
    ).fetchall():
        try:
            rec = json.loads(row["raw"])
        except ValueError:
            rec = {}
        jid = int(row["job_id"])
        hist = history_map.get(jid, [])
        latest_reason = hist[0]["reason"] if hist else ""
        jobs_out.append(
            {
                "job_id": jid,
                "company": str(rec.get("company") or ""),
                "role": str(rec.get("role") or ""),
                "city": str(rec.get("city") or ""),
                "recruiter": str(rec.get("recruiter") or ""),
                "url": str(rec.get("url") or ""),
                "stage": str(row["stage"]),
                "pending_intro": jid in pending_intro_jobs,
                "note": str(row["note"]),
                "summary": latest_reason or str(row["note"]) or "",
                "intro": latest_intro.get(jid, ""),
                "updated_at": str(row["updated_at"]),
                "history": hist,
            }
        )

    return {
        "captured_at": now(),
        "date": day,
        "driver": driver,
        "stats": stats,
        "watcher": watcher_state,
        "pipeline": pipeline,
        "running_tasks": running_tasks,
        "approvals": approvals,
        "jobs": jobs_out,
    }


def make_server(
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    daily_cap: int = 150,
    driver: str = "safari",
    poll_interval: float = 1.5,
) -> ThreadingHTTPServer:
    target_db = Path(db_path)
    jdb.migrate(target_db)
    stop_event = threading.Event()

    class GracefulHTTPServer(ThreadingHTTPServer):
        daemon_threads = True

        def shutdown(self) -> None:
            stop_event.set()
            super().shutdown()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}

        def _snapshot(self) -> dict[str, Any]:
            with closing(jdb.connect(target_db)) as db:
                return build_ui_snapshot(db, daily_cap=daily_cap, driver=driver)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in {"/", "/index.html"}:
                body = UI_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/snapshot":
                self._send_json(self._snapshot())
                return

            if path == "/api/events":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                last_digest = ""
                try:
                    while not stop_event.is_set():
                        if not target_db.exists():
                            return
                        snap = self._snapshot()
                        # Ignore captured_at when detecting real state changes
                        stable = {k: v for k, v in snap.items() if k != "captured_at"}
                        encoded = json.dumps(stable, ensure_ascii=False, sort_keys=True)
                        digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
                        if digest != last_digest:
                            payload = f"data: {json.dumps(snap, ensure_ascii=False)}\n\n".encode("utf-8")
                            self.wfile.write(payload)
                            self.wfile.flush()
                            last_digest = digest
                        else:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                        if stop_event.wait(max(0.5, float(poll_interval))):
                            return
                except (BrokenPipeError, ConnectionResetError, OSError, sqlite3.OperationalError):
                    return

            self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
            except ValueError:
                self._send_json({"error": "无效的 JSON 请求体"}, status=HTTPStatus.BAD_REQUEST)
                return

            m_stage = re.fullmatch(r"/api/jobs/(\d+)/stage", path)
            if m_stage:
                job_id = int(m_stage.group(1))
                to_stage = str(body.get("to_stage") or "").strip()
                reason = str(body.get("reason") or "UI 手动更新").strip()
                try:
                    with closing(jdb.connect(target_db)) as db:
                        with db:
                            res = state_machine.transition_job_stage(
                                db, job_id, to_stage, reason=reason, force=True
                            )
                    self._send_json(res)
                except ValueError as err:
                    self._send_json({"error": str(err)}, status=HTTPStatus.BAD_REQUEST)
                return

            m_app = re.fullmatch(r"/api/tasks/(\d+)/approve", path)
            if m_app:
                task_id = int(m_app.group(1))
                text = str(body.get("text") or "").strip()
                note = str(body.get("note") or "UI 批准").strip()
                try:
                    with closing(jdb.connect(target_db)) as db:
                        with db:
                            if text:
                                db.execute(
                                    "UPDATE task_queue SET draft_text=?, updated_at=? WHERE id=? AND status='awaiting_approval'",
                                    (text, now(), task_id),
                                )
                            res = store.approve_task(db, task_id, note=note)
                    self._send_json(res)
                except ValueError as err:
                    self._send_json({"error": str(err)}, status=HTTPStatus.BAD_REQUEST)
                return

            m_rej = re.fullmatch(r"/api/tasks/(\d+)/reject", path)
            if m_rej:
                task_id = int(m_rej.group(1))
                reason = str(body.get("reason") or "UI 取消").strip()
                try:
                    with closing(jdb.connect(target_db)) as db:
                        with db:
                            res = store.reject_task(db, task_id, reason=reason)
                    self._send_json(res)
                except ValueError as err:
                    self._send_json({"error": str(err)}, status=HTTPStatus.BAD_REQUEST)
                return

            self._send_json({"error": "Not Found"}, status=HTTPStatus.NOT_FOUND)

    return GracefulHTTPServer((host, int(port)), Handler)


def serve_ui(
    db_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    daily_cap: int = 150,
    driver: str = "safari",
    open_browser: bool = False,
) -> None:
    server = make_server(db_path, host=host, port=port, daily_cap=daily_cap, driver=driver)
    url = f"http://{host}:{server.server_port}"
    print(f"JobPilot 实时监控台已启动：{url}（仅本机可访问，不抢占浏览器全局锁，按 Ctrl+C 退出）", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
