import json
import random
import re
import subprocess
import time
from urllib.parse import urlencode, urlsplit

from jobpilot.filters import (
    DEGREE_CODES,
    EXP_CODES,
    JUNK_ROLE_PATTERN,
    SCALE_CODES,
    STAGE_CODES,
    encode_filter_param as _encode_filter_param,
    evaluate_company_filter,
    evaluate_junk_filter,
    is_large_or_mid_company,
    is_micro_company,
    is_small_company,
    load_junk_companies,
    save_junk_company,
)

ORIGIN = "https://www.zhipin.com"

CITIES = {
    "全国": "100010000", "北京": "101010100", "上海": "101020100", "天津": "101030100",
    "重庆": "101040100", "广州": "101280100", "深圳": "101280600", "杭州": "101210100",
    "南京": "101190100", "苏州": "101190400", "无锡": "101190200", "常州": "101191100",
    "镇江": "101190300", "南通": "101190500", "扬州": "101190600", "徐州": "101190800",
    "湖州": "101210200", "嘉兴": "101210300", "宁波": "101210400", "绍兴": "101210500",
    "台州": "101210600", "温州": "101210700", "金华": "101210900", "合肥": "101220100",
    "芜湖": "101220300", "福州": "101230100", "厦门": "101230200", "泉州": "101230500",
    "南昌": "101240100", "济南": "101120100", "青岛": "101120200", "烟台": "101120500",
    "潍坊": "101120600", "威海": "101121300", "郑州": "101180100", "洛阳": "101180900",
    "武汉": "101200100", "襄阳": "101200200", "十堰": "101201100", "长沙": "101250100",
    "佛山": "101280800", "东莞": "101281600", "珠海": "101280700", "中山": "101281700",
    "惠州": "101280300", "南宁": "101300100", "海口": "101310100", "成都": "101270100",
    "绵阳": "101270400", "贵阳": "101260100", "昆明": "101290100", "西安": "101110100",
    "石家庄": "101090100", "太原": "101100100", "沈阳": "101070100", "大连": "101070200",
}


def _osa(script, *args, timeout=20):
    cmd = ["osascript", "-e", script]
    if args:
        cmd.append("--")
        cmd.extend(str(a) for a in args)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise ValueError(f"Safari 执行失败：{err}")
    return proc.stdout.strip()


def list_tabs():
    script = '''
tell application "Safari"
  if (count of windows) is 0 then return ""
  set out to {}
  repeat with wIdx from 1 to count of windows
    set w to window wIdx
    repeat with tIdx from 1 to count of tabs of w
      set t to tab tIdx of w
      set u to ""
      set n to ""
      try
        set u to URL of t
      end try
      try
        set n to name of t
      end try
      set end of out to (wIdx as text) & "|||" & (tIdx as text) & "|||" & u & "|||" & n
    end repeat
  end repeat
  set AppleScript's text item delimiters to linefeed
  return out as text
end tell
'''
    raw = _osa(script)
    tabs = []
    for line in raw.splitlines():
        parts = line.split("|||", 3)
        if len(parts) >= 3:
            tabs.append(
                {
                    "window": int(parts[0]),
                    "tab": int(parts[1]),
                    "url": parts[2],
                    "title": parts[3] if len(parts) > 3 else "",
                }
            )
    return tabs


def run_js(window_idx, tab_idx, js_code, timeout=20):
    # Note: NEVER activates Safari — runs completely in background without stealing focus
    script = f'''
on run argv
  tell application "Safari" to do JavaScript (item 1 of argv) in tab {tab_idx} of window {window_idx}
end run
'''
    out = _osa(script, js_code, timeout=timeout)
    if not out:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return out


def set_tab_url(window_idx, tab_idx, url):
    script = f'''
on run argv
  tell application "Safari" to set URL of tab {tab_idx} of window {window_idx} to (item 1 of argv)
end run
'''
    _osa(script, url)


def open_background_tab(window_idx, url):
    # Creates a new tab at end of window WITHOUT changing current tab or activating Safari
    script = f'''
on run argv
  tell application "Safari"
    tell window {window_idx}
      make new tab at end of tabs with properties {{URL:(item 1 of argv)}}
      return count of tabs
    end tell
  end tell
end run
'''
    return int(_osa(script, url))


def prune_extra_chat_tabs():
    """Keep at most one /web/geek/chat tab per window and restore a job tab if all became chat."""
    tabs = _boss_tabs()
    chat_tabs = [t for t in tabs if t["url"].startswith(ORIGIN + "/web/geek/chat")]
    if len(chat_tabs) <= 1:
        return 0
    # Keep the first chat tab; close duplicates from highest tab index down
    to_close = sorted(chat_tabs[1:], key=lambda t: (t["window"], t["tab"]), reverse=True)
    closed = 0
    for t in to_close:
        try:
            _osa(f'tell application "Safari" to close tab {t["tab"]} of window {t["window"]}')
            closed += 1
        except Exception:
            pass
    return closed


def _boss_tabs():
    return [t for t in list_tabs() if t["url"].startswith(ORIGIN + "/")]


def _get_or_open_tab(role):
    tabs = _boss_tabs()
    if not tabs:
        raise ValueError("未在 Safari 中找到已打开的 BOSS 直聘标签页，请先在 Safari 登录 BOSS")
    win = tabs[0]["window"]
    if role == "chat":
        for t in tabs:
            if t["url"].startswith(ORIGIN + "/web/geek/chat"):
                return t["window"], t["tab"]
        idx = open_background_tab(win, ORIGIN + "/web/geek/chat")
        time.sleep(2.5)
        return win, idx
    if role == "job":
        for t in tabs:
            if t["url"].startswith(ORIGIN + "/web/geek/jobs"):
                return t["window"], t["tab"]
        for t in tabs:
            if not t["url"].startswith(ORIGIN + "/web/geek/chat") and "privacy-set" not in t["url"]:
                return t["window"], t["tab"]
        idx = open_background_tab(win, ORIGIN + "/web/geek/jobs")
        time.sleep(2.5)
        return win, idx
    raise ValueError(f"未知标签页角色：{role}")


def _job_key(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme + "://" + parsed.netloc != ORIGIN:
            return None
        m = re.fullmatch(r"/job_detail/([\w-]+)\.html", parsed.path)
        return m.group(1) if m else None
    except ValueError:
        return None


def _norm(text):
    return re.sub(r"\s+", "", (text or "").lower())


def observe_tab(win, tab):
    js = '''(() => {
      const visible = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
      const exists = sel => [...document.querySelectorAll(sel)].some(visible);
      const account = exists('#header .user-nav .nav-figure img, #header a[href*="/web/geek/resume"], .nav-figure img');
      const login = [...document.querySelectorAll('#header a, .login-register-btn')].some(
        el => visible(el) && /^(登录|登录\\/注册|登录注册)$/.test((el.textContent || '').trim())
      ) || (/^\\/web\\/user\\//.test(location.pathname) && /扫码登录|验证码登录|密码登录|手机号登录/.test(document.body.innerText));
      const bodyHead = (document.body ? document.body.innerText : '').slice(0, 300);
      const challenge = /安全验证|完成以下验证|请完成验证/.test(document.title + ' ' + bodyHead)
        || /\\/security-check\\//.test(location.pathname)
        || (/_security_check=/.test(location.search) && !account);
      return JSON.stringify({url: location.href, account, login, challenge});
    })()'''
    sig = run_js(win, tab, js) or {}
    if not isinstance(sig, dict):
        return "unknown"
    url = sig.get("url") or ""
    if not url.startswith(ORIGIN + "/"):
        return "unknown"
    if sig.get("challenge"):
        return "verification"
    if sig.get("login") and sig.get("account"):
        return "unknown"
    if sig.get("login"):
        return "signed_out"
    return "signed_in" if sig.get("account") else "unknown"


def _wait_js(win, tab, cond_js, timeout=12.0, interval=0.35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = run_js(win, tab, cond_js)
        if res:
            return res
        time.sleep(interval)
    return None


def _check_signed_in(win, tab):
    state = observe_tab(win, tab)
    if state == "verification":
        raise ValueError("平台触发安全验证，请在 Safari 窗口手动处理")
    if state == "signed_out":
        raise ValueError("BOSS 登录已失效，请在 Safari 窗口重新登录")
    return state


def do_status():
    tabs = _boss_tabs()
    if not tabs:
        return {"state": "disconnected", "driver": "safari", "tabs": []}
    chat = next((t for t in tabs if "/web/geek/chat" in t["url"]), tabs[0])
    state = observe_tab(chat["window"], chat["tab"])
    return {
        "state": state,
        "driver": "safari",
        "tabs": [f"{t['window']}:{t['tab']} {t['url']}" for t in tabs],
    }


def do_inspect():
    tabs = _boss_tabs()
    out = []
    for t in tabs:
        out.append({"window": t["window"], "tab": t["tab"], "url": t["url"], "title": t["title"], "state": observe_tab(t["window"], t["tab"])})
    return {"driver": "safari", "tabs": out}


def do_unread(max_scrolls=12):
    win, tab = _get_or_open_tab("chat")
    state = observe_tab(win, tab)
    if state != "signed_in":
        return {"state": state, "items": [], "error": "触发安全验证" if state == "verification" else "未处于已登录状态"}
    _wait_js(win, tab, 'document.querySelectorAll(".friend-content").length > 0', timeout=10.0)
    # Click the BOSS "未读" tab so virtual-list filters directly to all unread chats
    run_js(
        win,
        tab,
        '''(() => {
          const btn = [...document.querySelectorAll('.chat-user span, .user-container span, .label-list span, li, a')]
            .find(e => /^未读/.test((e.innerText || '').trim()));
          if (btn) btn.click();
          return 'ok';
        })()''',
    )
    time.sleep(1.2)
    for _ in range(max_scrolls):
        has_more = run_js(
            win,
            tab,
            '''(() => {
              const chatV = document.querySelector('.main-wrap')?.__vue__;
              let bl = null;
              function walk(v) {
                if (!v) return;
                const t = v.$options && (v.$options.name || v.$options._componentTag);
                if (t === 'boss-list' && v.list$ && !bl) bl = v;
                for (const c of (v.$children || [])) walk(c);
              }
              walk(chatV);
              if (!bl || !bl.hasMore$) return false;
              if (bl.loadMore) bl.loadMore();
              return true;
            })()''',
        )
        if not has_more:
            break
        time.sleep(0.8)

    items = run_js(
        win,
        tab,
        '''(() => {
          const chatV = document.querySelector('.main-wrap')?.__vue__;
          let bl = null;
          function walk(v) {
            if (!v) return;
            const t = v.$options && (v.$options.name || v.$options._componentTag);
            if (t === 'boss-list' && v.list$ && !bl) bl = v;
            for (const c of (v.$children || [])) walk(c);
          }
          walk(chatV);
          const list = (bl && bl.list$) || [];
          return JSON.stringify(list.map(f => ({
            chat_id: f.uniqueId || f.uid || (String(f.name || '') + '|' + String(f.brandName || '')),
            recruiter: f.name || '',
            company: f.brandName || '',
            role: f.jobName || '',
            preview: f.lastText || '',
            time_text: String(f.updateTime || ''),
            unread_count: f.unreadCount || 1,
            encrypt_job_id: f.encryptJobId || '',
            job_url: f.encryptJobId ? ('https://www.zhipin.com/job_detail/' + f.encryptJobId + '.html') : ''
          })));
        })()''',
    ) or []
    # Switch back to "全部" tab so normal UI state remains clean
    run_js(
        win,
        tab,
        '''(() => {
          const btn = [...document.querySelectorAll('.chat-user span, .user-container span, .label-list span, li, a')]
            .find(e => /^全部$/.test((e.innerText || '').trim()));
          if (btn) btn.click();
          return 'ok';
        })()''',
    )
    return {"state": "signed_in", "items": items}


def _open_chat_in_safari(win, tab, company="", recruiter="", reload_if_missing=False):
    recruiter_short = (recruiter or "").split()[0] if recruiter else ""
    needle = company or recruiter_short
    if not needle:
        raise ValueError("打开会话缺少公司或招聘者信息")

    for attempt in range(2):
        _wait_js(win, tab, 'document.querySelectorAll(".friend-content").length > 0', timeout=10.0)
        click_js = f'''(() => {{
          const company = {json.dumps(company or "")};
          const rec = {json.dumps(recruiter_short)};
          const nodes = [...document.querySelectorAll('.friend-content')];
          let match = nodes.find(n => (!company || n.innerText.includes(company)) && (!rec || n.innerText.includes(rec)));
          if (!match && company) match = nodes.find(n => n.innerText.includes(company));
          if (!match) return JSON.stringify({{found: false}});
          match.scrollIntoView({{block: 'center'}});
          match.click();
          return JSON.stringify({{found: true, text: match.innerText.replace(/\\s+/g, ' ').trim()}});
        }})()'''
        clicked = run_js(win, tab, click_js) or {}
        if not clicked.get("found"):
            if reload_if_missing and attempt == 0:
                run_js(win, tab, "location.reload()")
                time.sleep(2.5)
                continue
            raise ValueError(f"未在 Safari 聊天列表中找到对应会话：{needle}")

        hdr = _wait_js(
            win,
            tab,
            f'''(() => {{
              const h = (document.querySelector('.chat-conversation .top-info-content')?.innerText || '').replace(/\\s+/g, ' ').trim();
              return h.includes({json.dumps(needle)}) ? JSON.stringify(h) : '';
            }})()''',
            timeout=6.0,
        )
        if hdr:
            time.sleep(0.4)
            return hdr
    raise ValueError(f"打开会话后头部核验超时：{needle}")


def do_read_chat(task):
    win, tab = _get_or_open_tab("chat")
    _check_signed_in(win, tab)
    hdr = _open_chat_in_safari(win, tab, task.get("company") or "", task.get("recruiter") or "")
    limit = int(task.get("limit") or 12)
    js = f'''(() => {{
      const nodes = [...document.querySelectorAll('.chat-conversation .message-item')];
      const out = nodes.map(el => ({{
        sender: el.className.includes('myself') ? 'me' : 'other',
        text: (el.innerText || '').replace(/\\s+/g, ' ').trim()
      }})).filter(x => x.text);
      return JSON.stringify(out.slice(-{limit}));
    }})()'''
    messages = run_js(win, tab, js) or []
    return {"header": hdr, "messages": messages}


def _send_text_in_open_chat(win, tab, message, company):
    # Insert text into #chat-input in a way Vue 2 reactive listeners pick up cleanly, then click btn-send
    js = f'''(() => {{
      const msg = {json.dumps(message)};
      const ed = document.querySelector('#chat-input, .chat-conversation .chat-input, .chat-conversation [contenteditable="true"]');
      if (!ed) return JSON.stringify({{ok: false, error: '无法定位会话输入框'}});
      ed.focus();
      try {{
        document.execCommand('selectAll', false, null);
        document.execCommand('insertText', false, msg);
      }} catch (e) {{
        ed.textContent = msg;
      }}
      if ((ed.innerText || '').trim() !== msg.trim()) {{
        ed.textContent = msg;
      }}
      ed.dispatchEvent(new Event('input', {{bubbles: true}}));
      ed.dispatchEvent(new Event('change', {{bubbles: true}}));
      return JSON.stringify({{ok: true, val: (ed.innerText || '').trim()}});
    }})()'''
    typed = run_js(win, tab, js) or {}
    if not typed.get("ok"):
        raise ValueError(typed.get("error") or "输入消息失败")
    time.sleep(0.35)

    send_js = '''(() => {
      const btn = document.querySelector('.chat-conversation button.btn-send, .chat-conversation .btn-send');
      if (!btn) return JSON.stringify({ok: false, error: '未找到发送按钮'});
      if (btn.classList.contains('disabled')) {
        const ed = document.querySelector('#chat-input');
        if (ed) ed.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertText'}));
      }
      btn.click();
      return JSON.stringify({ok: true, cls: btn.className});
    })()'''
    sent = run_js(win, tab, send_js) or {}
    if not sent.get("ok"):
        raise ValueError(sent.get("error") or "点击发送失败")

    snippet = message[:14]
    verify_js = f'''(() => {{
      const snippet = {json.dumps(snippet)};
      const company = {json.dumps(company or "")};
      const myMsgs = [...document.querySelectorAll('.chat-conversation .item-myself')].map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim());
      const hitBubble = myMsgs.reverse().find(t => t.includes(snippet));
      if (hitBubble) return JSON.stringify({{ok: true, evidence: '原会话气泡核验：' + hitBubble.slice(0, 120)}});
      const list = [...document.querySelectorAll('.friend-content')].slice(0, 8).map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim());
      const hitList = list.find(t => (!company || t.includes(company)) && t.includes(snippet) && /送达|已读/.test(t));
      if (hitList) return JSON.stringify({{ok: true, evidence: '原会话列表核验：' + hitList.slice(0, 120)}});
      return '';
    }})()'''
    verified = _wait_js(win, tab, verify_js, timeout=7.0, interval=0.5)
    if not verified or not isinstance(verified, dict) or not verified.get("ok"):
        raise ValueError("已点击发送，但未在原会话核验到新增本人消息")
    return verified["evidence"]


def do_text(task):
    win, tab = _get_or_open_tab("chat")
    _check_signed_in(win, tab)
    hdr = _open_chat_in_safari(win, tab, task.get("company") or "", task.get("recruiter") or "")
    if task.get("role") and task["role"] not in hdr and (task.get("company") or "") not in hdr:
        raise ValueError(f"会话头部岗位核验不足：{hdr[:80]}")
    evidence = _send_text_in_open_chat(win, tab, task["message"], task.get("company") or "")
    return {"evidence": evidence}


def do_job_detail(task):
    win, tab = _get_or_open_tab("job")
    url = task["url"]
    set_tab_url(win, tab, url)
    time.sleep(2.2)
    _check_signed_in(win, tab)
    _wait_js(win, tab, 'Boolean(document.querySelector(".job-banner h1"))', timeout=10.0)
    js = '''(() => {
      const role = (document.querySelector('.job-banner .name h1, .job-banner h1')?.textContent || '').trim();
      let company = '';
      for (const el of document.querySelectorAll('.sider-company .company-info a, .sider-company .company-name, .sider-company .company-info h3')) {
        const t = (el.textContent || '').trim();
        if (t) { company = t; break; }
      }
      if (!company) company = (document.querySelector('.sider-company .company-info a[title]')?.getAttribute('title') || '').trim();
      const sider = document.querySelector('.sider-company');
      const siderItems = sider ? [...sider.querySelectorAll('p, a, span')].map(e => (e.textContent || '').replace(/\\s+/g, ' ').trim()).filter(Boolean) : [];
      let company_scale = '';
      let funding_stage = '';
      let industry = '';
      for (const txt of siderItems) {
        if (!company_scale && /^(\\d+-\\d+人|\\d+人以上|<20人|20人以下)/.test(txt)) company_scale = txt;
        else if (!funding_stage && /(轮|上市|不需要融资|未融资)/.test(txt) && txt.length <= 15) funding_stage = txt;
      }
      const indLinks = sider ? [...sider.querySelectorAll('a[href*="industry"], p:last-of-type a, .icon-industry')].map(e => (e.textContent || '').trim()).filter(Boolean) : [];
      if (indLinks.length) industry = indLinks[0];
      else {
        const tail = siderItems.filter(t => t !== '公司基本信息' && t !== company && t !== company_scale && t !== funding_stage && t !== '查看全部职位');
        if (tail.length) industry = tail[0];
      }
      const compLink = document.querySelector('.sider-company a[href*="gongsi"], .company-info a[href*="gongsi"]');
      const company_url = compLink ? compLink.href : '';

      const jd = (document.querySelector('.job-sec-text, .job-detail-section .text')?.innerText || '').trim();
      const city = (document.querySelector('.job-area, .text-desc.text-city')?.textContent || '').trim();
      const salary = (document.querySelector('.job-banner .salary')?.textContent || '').trim();
      const exp = (document.querySelector('.text-experiece, .job-banner .text-desc')?.textContent || '').trim();
      const edu = (document.querySelector('.job-degree, .text-desc.text-degree')?.textContent || '').trim();
      const location_address = (document.querySelector('.location-address')?.textContent || '').trim();
      const recruiter = (document.querySelector('.boss-info .name, .job-boss-info .name')?.innerText || '').replace(/\\s+/g, ' ').trim();
      const btn = (document.querySelector('.btn-startchat')?.textContent || '').trim();

      const compSec = document.querySelector('.job-detail-company');
      const company_intro = (compSec?.querySelector('.job-sec-text, .fold-text, .text')?.innerText || '').replace(/\\s+/g, ' ').trim();
      const busItems = {};
      if (compSec) {
        for (const li of compSec.querySelectorAll('.level-list li, li')) {
          const sp = li.querySelector('span');
          const k = (sp?.textContent || '').replace(/[:：]/g, '').trim();
          const full = (li.textContent || '').replace(/\\s+/g, ' ').trim();
          const v = k ? full.replace(sp?.textContent || '', '').trim() : full;
          if (k && v) busItems[k] = v;
        }
      }
      return JSON.stringify({
        url: location.href,
        role,
        company,
        company_scale,
        funding_stage,
        industry,
        company_url,
        company_full_name: busItems['公司名称'] || busItems['企业名称'] || '',
        legal_representative: busItems['法定代表人'] || '',
        established_date: busItems['成立日期'] || busItems['成立时间'] || '',
        legal_status: busItems['经营状态'] || '',
        registered_capital: busItems['注册资金'] || busItems['注册资本'] || '',
        company_intro,
        location_address,
        city,
        salary_display: salary,
        experience_requirement: exp,
        education_requirement: edu,
        recruiter,
        jd_snapshot: jd,
        chat_button_text: btn
      });
    })()'''
    data = run_js(win, tab, js) or {}
    if task.get("fetch_company_page") and data.get("company_url"):
        try:
            set_tab_url(win, tab, data["company_url"])
            time.sleep(2.2)
            _check_signed_in(win, tab)
            cinfo = run_js(
                win,
                tab,
                '''(() => {
                  const intro = (document.querySelector('.company-intro, .fold-text, .job-sec-text, .detail-content .text')?.innerText || '').replace(/\\s+/g, ' ').trim();
                  const banner = (document.querySelector('.company-banner, .info-primary')?.innerText || '').replace(/\\s+/g, ' | ').trim();
                  const addr = (document.querySelector('.location-address, .company-address')?.innerText || '').trim();
                  const busText = (document.querySelector('.business-detail, .company-business, .level-list')?.innerText || '').replace(/\\s+/g, ' | ').trim();
                  return JSON.stringify({intro, banner, addr, busText});
                })()''',
            ) or {}
            if len(cinfo.get("intro") or "") > len(data.get("company_intro") or ""):
                data["company_intro"] = cinfo["intro"]
            if cinfo.get("banner"):
                data["company_banner"] = cinfo["banner"]
            if cinfo.get("addr") and not data.get("location_address"):
                data["location_address"] = cinfo["addr"]
            if cinfo.get("busText"):
                data["business_detail_raw"] = cinfo["busText"]
        except Exception:
            pass
    data["platform"] = "BOSS"
    data["platform_job_id"] = _job_key(data.get("url") or url)
    data["is_micro_company"] = is_micro_company(data.get("company_scale") or "")
    blocked, skip_stage, skip_reason = evaluate_company_filter(
        data.get("company_scale") or "",
        data.get("funding_stage") or "",
    )
    data["company_filter_blocked"] = blocked
    data["company_filter_stage"] = skip_stage
    data["company_filter_reason"] = skip_reason
    junk_blocked, junk_stage, junk_reason = evaluate_junk_filter(
        company=data.get("company") or "",
        role=data.get("role") or "",
        scale_text=data.get("company_scale") or "",
        stage_text=data.get("funding_stage") or "",
        junk_path=task.get("junk_path"),
    )
    data["junk_filter_blocked"] = junk_blocked
    data["junk_filter_stage"] = junk_stage
    data["junk_filter_reason"] = junk_reason
    return data


def do_search(task):
    win, tab = _get_or_open_tab("job")
    records = []
    problems = []
    seen = set()
    limit = int(task.get("limit") or 20)

    filter_company = bool(task.get("filter_company", True))
    allow_micro = bool(task.get("allow_micro"))
    allow_unfunded_small = bool(task.get("allow_unfunded_small"))
    allow_angel_small = bool(task.get("allow_angel_small"))

    extra_params = {}
    for key_name, code_map in (
        ("scale", SCALE_CODES),
        ("stage", STAGE_CODES),
        ("degree", DEGREE_CODES),
        ("experience", EXP_CODES),
    ):
        encoded = _encode_filter_param(task.get(key_name), code_map)
        if encoded:
            extra_params[key_name] = encoded

    first_query = True
    for city in task.get("cities") or []:
        city_clean = city.replace("市", "")
        code = CITIES.get(city_clean) or (city if re.fullmatch(r"\d{9}", city) else None)
        if not code:
            raise ValueError(f"城市暂未收录：{city}")
        for kw in task.get("keywords") or []:
            if len(records) >= limit:
                return {"records": records, "problems": problems}
            if not first_query:
                time.sleep(random.uniform(3.2, 5.2))
            first_query = False
            qparams = {"city": code, "query": kw}
            qparams.update(extra_params)
            url = f"{ORIGIN}/web/geek/jobs?{urlencode(qparams)}"
            set_tab_url(win, tab, url)
            time.sleep(random.uniform(2.5, 3.8))
            _check_signed_in(win, tab)
            has_cards = _wait_js(win, tab, 'document.querySelectorAll(".job-card-wrap").length > 0', timeout=12.0)
            if not has_cards:
                problems.append(f"{city}/{kw}：未加载到岗位卡片")
                continue
            time.sleep(0.6)
            total = int(run_js(win, tab, 'document.querySelectorAll(".job-card-wrap").length') or 0)
            for idx in range(total):
                if len(records) >= limit:
                    return {"records": records, "problems": problems}
                meta = run_js(
                    win,
                    tab,
                    f'''(() => {{
                      const el = document.querySelectorAll('.job-card-wrap')[{idx}];
                      if (!el) return '';
                      const a = el.querySelector('a.job-name');
                      const url = a ? a.href : '';
                      const role = (a?.textContent || '').trim();
                      const company = (el.querySelector('.boss-name')?.textContent || '').trim();
                      const loc = (el.querySelector('.company-location')?.textContent || '').trim();
                      const salary = (el.querySelector('.job-salary')?.textContent || '').trim();
                      const ctags = [...el.querySelectorAll('.company-tag-list li')].map(e => (e.textContent || '').trim()).filter(Boolean);
                      const vd = el.__vue__?.data || el.__vue__?.$props?.data || {{}};
                      return JSON.stringify({{
                        url,
                        role,
                        company,
                        loc,
                        salary,
                        ctags,
                        brand_scale: vd.brandScaleName || '',
                        brand_stage: vd.brandStageName || '',
                        brand_industry: vd.brandIndustry || ''
                      }});
                    }})()''',
                )
                if not isinstance(meta, dict) or not meta.get("url"):
                    continue
                key = _job_key(meta["url"])
                if not key or key in seen:
                    continue
                seen.add(key)

                ctags = meta.get("ctags") or []
                scale_val = (meta.get("brand_scale") or "").strip() or next(
                    (t for t in ctags if re.search(r"\d+-\d+人|\d+人以上|<20人|20人以下", t)),
                    "",
                )
                stage_val = (meta.get("brand_stage") or "").strip() or next(
                    (t for t in ctags if re.search(r"(轮|上市|不需要融资|未融资)", t)),
                    "",
                )
                if filter_company:
                    blocked, skip_stage, skip_reason = evaluate_junk_filter(
                        company=meta.get("company") or "",
                        role=meta.get("role") or "",
                        scale_text=scale_val,
                        stage_text=stage_val,
                        junk_path=task.get("junk_path"),
                        allow_micro=allow_micro,
                        allow_unfunded_small=allow_unfunded_small,
                        allow_angel_small=allow_angel_small,
                        allow_junk=bool(task.get("allow_junk")),
                    )
                    if blocked:
                        problems.append(f"{city}/{kw}：跳过 {meta.get('company')}（{skip_stage}：{skip_reason}）")
                        continue

                run_js(
                    win,
                    tab,
                    f'''(() => {{
                      const el = document.querySelectorAll('.job-card-wrap')[{idx}];
                      if (!el) return '';
                      el.scrollIntoView({{block: 'center'}});
                      const safe = el.querySelector('.tag-list') || el.querySelector('.job-salary') || el.querySelector('.job-info');
                      if (safe) safe.click();
                      return 'ok';
                    }})()''',
                )

                expected_norm = _norm(meta.get("role"))
                detail = _wait_js(
                    win,
                    tab,
                    f'''(() => {{
                      const box = document.querySelector('.job-detail-box');
                      if (!box) return '';
                      const role = (box.querySelector('.job-name, .name')?.textContent || '').trim();
                      const norm = s => (s || '').replace(/\\s+/g, '').toLowerCase();
                      const jd = (box.querySelector('.desc, .job-sec-text')?.innerText || '').trim();
                      if (jd.length < 15 || (norm(role) !== {json.dumps(expected_norm)})) return '';
                      const tags = [...box.querySelectorAll('.tag-list li')].map(e => (e.textContent || '').trim()).filter(Boolean);
                      const recruiter = (box.querySelector('.boss-info-attr, .job-boss-info .name, .boss-name')?.innerText || '').replace(/\\s+/g, ' ').trim();
                      const btn = (box.querySelector('.op-btn-chat, a[class*=chat]')?.textContent || '').trim();
                      return JSON.stringify({{role, tags, recruiter, jd, btn}});
                    }})()''',
                    timeout=4.0,
                    interval=0.35,
                )
                if not isinstance(detail, dict):
                    problems.append(f"{city}/{kw}：详情未切到 {meta.get('role')}，已跳过")
                    continue
                tags = detail.get("tags") or []
                city_val = tags[0] if len(tags) > 0 else (meta.get("loc") or city)
                exp_val = tags[1] if len(tags) > 1 else ""
                edu_val = tags[2] if len(tags) > 2 else next((t for t in tags if re.search(r"大专|本科|硕士|博士|学历|高中|中专", t)), "")
                records.append(
                    {
                        "platform": "BOSS",
                        "platform_job_id": key,
                        "url": meta["url"],
                        "role": detail["role"] or meta["role"],
                        "company": meta["company"],
                        "city": city_val,
                        "salary_display": meta.get("salary") or "",
                        "company_scale": scale_val,
                        "funding_stage": stage_val,
                        "industry": (meta.get("brand_industry") or "").strip(),
                        "experience_requirement": exp_val,
                        "education_requirement": edu_val,
                        "recruiter": detail.get("recruiter") or "",
                        "jd_snapshot": detail["jd"],
                        "chat_button_text": detail.get("btn") or "",
                        "search_city": city,
                        "search_keyword": kw,
                    }
                )
                time.sleep(random.uniform(1.0, 1.8))
    return {"records": records, "problems": problems}


def do_outreach(task):
    default_greeting = (task.get("default_greeting") or "").strip()
    require_greeting = bool(task.get("require_greeting") and default_greeting)
    intro = (task.get("intro") or "").strip()
    if not intro:
        raise ValueError("首联缺少针对 JD 的切入消息正文")
    url = task["url"]
    key = _job_key(url)
    if not key:
        raise ValueError("无效的 BOSS 岗位网址")

    job_win, job_tab = _get_or_open_tab("job")
    set_tab_url(job_win, job_tab, url)
    time.sleep(random.uniform(3.2, 4.8))
    _check_signed_in(job_win, job_tab)
    loaded = _wait_js(job_win, job_tab, 'Boolean(document.querySelector(".job-banner h1"))', timeout=10.0)
    if not loaded:
        raise ValueError("岗位详情页未加载完成，未点击立即沟通")

    verify_js = '''(() => {
      const role = (document.querySelector('.job-banner .name h1, .job-banner h1')?.textContent || '').trim();
      let company = '';
      for (const el of document.querySelectorAll('.sider-company .company-info a, .sider-company .company-name, .sider-company .company-info h3')) {
        const t = (el.textContent || '').trim();
        if (t) { company = t; break; }
      }
      if (!company) company = (document.querySelector('.sider-company .company-info a[title]')?.getAttribute('title') || '').trim();
      const btns = [...document.querySelectorAll('a.btn-startchat, .btn-startchat')].filter(e => e.getClientRects().length > 0);
      const btnText = btns.length ? (btns[0].textContent || '').trim() : '';
      const siderItems = [...document.querySelectorAll('.sider-company p, .sider-company a, .sider-company span')].map(e => (e.textContent || '').replace(/\\s+/g, ' ').trim());
      const scale = siderItems.find(t => /^(\\d+-\\d+人|\\d+人以上|<20人|20人以下)/.test(t)) || '';
      const funding_stage = siderItems.find(t => /(轮|上市|不需要融资|未融资)/.test(t) && t.length <= 15) || '';
      return JSON.stringify({url: location.href, role, company, btnText, scale, funding_stage});
    })()'''
    info = run_js(job_win, job_tab, verify_js) or {}
    blocked, skip_stage, skip_reason = evaluate_junk_filter(
        company=info.get("company") or task.get("company") or "",
        role=info.get("role") or task.get("role") or "",
        scale_text=info.get("scale") or "",
        stage_text=info.get("funding_stage") or "",
        junk_path=task.get("junk_path"),
        allow_micro=bool(task.get("allow_micro")),
        allow_unfunded_small=bool(task.get("allow_unfunded_small")),
        allow_angel_small=bool(task.get("allow_angel_small")),
        allow_junk=bool(task.get("allow_junk")),
    )
    if blocked:
        return {
            "status": "unknown",
            "stage": skip_stage,
            "error": skip_reason,
            "company_scale": info.get("scale") or "",
            "funding_stage": info.get("funding_stage") or "",
        }
    if _job_key(info.get("url") or "") != key:
        raise ValueError(f"岗位 URL 核验不一致：{info.get('url')}")
    if task.get("role") and _norm(info.get("role")) != _norm(task["role"]):
        raise ValueError(f"岗位名核验不一致（期望：{task['role']}，实际：{info.get('role')}）")
    actual_company = info.get("company") or ""
    if task.get("company") and actual_company and task["company"] not in actual_company and actual_company not in task["company"]:
        raise ValueError(f"公司名核验不一致（期望：{task['company']}，实际：{actual_company}）")

    btn_text = info.get("btnText") or ""
    if btn_text == "继续沟通":
        return {
            "status": "unknown",
            "stage": "already_chatting",
            "error": "该岗位入口已显示「继续沟通」，请先回查原会话避免重复首联",
        }
    if btn_text != "立即沟通":
        raise ValueError(f"未找到可点击的「立即沟通」按钮（当前：{btn_text}）")

    # Step 1: Click 立即沟通
    run_js(
        job_win,
        job_tab,
        '''(() => {
          const btns = [...document.querySelectorAll('a.btn-startchat, .btn-startchat')].filter(e => e.getClientRects().length > 0);
          if (btns[0]) btns[0].click();
          return 'ok';
        })()''',
    )
    time.sleep(random.uniform(2.8, 4.2))

    # Dismiss non-blocking "还剩N次沟通机会" reminder dialog if BOSS shows one around 120 chats
    reminded = run_js(
        job_win,
        job_tab,
        '''(() => {
          const modals = [...document.querySelectorAll('.dialog-wrap, .boss-dialog__wrapper, .boss-popup__wrapper, .dialog-container')]
            .filter(e => e.getClientRects().length > 0 && getComputedStyle(e).display !== 'none' && /还剩\\d+次沟通/.test(e.innerText || ''));
          if (!modals.length) return '';
          const m = modals[0];
          const okBtn = [...m.querySelectorAll('a, button, span')].find(e => e.getClientRects().length > 0 && /^(确定|知道了|我知道了|继续沟通|好的)$/.test((e.textContent || '').trim()));
          if (okBtn) okBtn.click();
          else {
            const sure = m.querySelector('.btn-sure, .btn-confirm, .boss-dialog__footer button, .dialog-footer a');
            if (sure) sure.click();
          }
          return JSON.stringify((m.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80));
        })()''',
    )
    if reminded:
        time.sleep(1.5)
        # If button still says 立即沟通 after closing reminder, click once more
        still_start = run_js(
            job_win,
            job_tab,
            '''(() => {
              const btns = [...document.querySelectorAll('a.btn-startchat, .btn-startchat')].filter(e => e.getClientRects().length > 0);
              if (btns[0] && (btns[0].textContent || '').trim() === '立即沟通') {
                btns[0].click();
                return 'clicked_again';
              }
              return '';
            })()''',
        )
        if still_start:
            time.sleep(2.0)

    # Check platform limit / verification modal (only active popups/toasts, never whole-page containers)
    limit_msg = run_js(
        job_win,
        job_tab,
        '''(() => {
          const txt = [...document.querySelectorAll('.boss-popup__content, .dialog-wrap.active, .boss-dialog__body, .dialog-container, .toast')]
            .filter(e => e.getClientRects().length > 0 && getComputedStyle(e).display !== 'none')
            .map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim())
            .filter(t => t.length < 400)
            .join(' | ');
          return /沟通次数已达上限|今日沟通.*上限|您已达到沟通上限|已与.*位BOSS沟通|次数已用完|安全验证|完成以下验证|请完成验证|操作过于频繁/.test(txt) ? JSON.stringify(txt.slice(0, 140)) : '';
        })()''',
    )
    if limit_msg:
        return {"status": "unknown", "stage": "platform_limit", "error": f"平台提示限制：{limit_msg}"}

    # Step 2: Locate opened chat (either current tab navigated to /web/geek/chat or background chat tab) & send direct intro
    company_key = task.get("company") or actual_company
    chat_win, chat_tab = None, None
    try:
        direct_chat = run_js(
            job_win,
            job_tab,
            f'''(() => {{
              const company = {json.dumps(company_key or "")};
              const ed = document.querySelector('#chat-input, .chat-conversation .chat-input');
              const hdr = (document.querySelector('.chat-conversation .base-info, .chat-conversation .header, .chat-conversation .title')?.innerText || '').replace(/\\s+/g, ' ').trim();
              const inChat = location.href.includes('/web/geek/chat') || Boolean(ed && ed.getClientRects().length > 0);
              return JSON.stringify({{inChat, hdr, matched: Boolean(inChat && ed && (!company || hdr.includes(company)))}});
            }})()''',
        ) or {}
        if direct_chat.get("matched"):
            chat_win, chat_tab = job_win, job_tab
            hdr = direct_chat.get("hdr") or ""
        else:
            chat_win, chat_tab = _get_or_open_tab("chat")
            _check_signed_in(chat_win, chat_tab)
            try:
                hdr = _open_chat_in_safari(chat_win, chat_tab, company_key, task.get("recruiter") or "", reload_if_missing=True)
            except ValueError as err:
                return {"status": "unknown", "stage": "pending_intro", "error": str(err)}

        my_msgs = run_js(
            chat_win,
            chat_tab,
            '''(() => JSON.stringify([...document.querySelectorAll('.chat-conversation .item-myself')].map(e => (e.innerText || '').replace(/\\s+/g, ' ').trim())))()''',
        ) or []
        greeting_hit = next((t for t in my_msgs if default_greeting and default_greeting in t), "")
        intro_hit = next((t for t in my_msgs if intro[:16] in t), "")
        if intro_hit:
            return {
                "status": "confirmed",
                "stage": "completed",
                "evidence": f"直发首联已核验：「{intro_hit[:100]}」",
            }
        if require_greeting and not greeting_hit:
            return {
                "status": "unknown",
                "stage": "greeting_unverified",
                "error": f"已点击立即沟通，但未在原会话核验到默认招呼「{default_greeting}」（会话头：{hdr[:60]}）",
            }

        try:
            intro_ev = _send_text_in_open_chat(chat_win, chat_tab, intro, company_key)
            ev = (
                f"两步首联核验通过：1) 默认招呼「{greeting_hit}」；2) {intro_ev}"
                if greeting_hit
                else f"直发首联核验通过：{intro_ev}"
            )
            return {
                "status": "confirmed",
                "stage": "completed",
                "greeting_evidence": greeting_hit,
                "intro_evidence": intro_ev,
                "evidence": ev,
            }
        except ValueError as err:
            return {
                "status": "unknown",
                "stage": "pending_intro",
                "greeting_evidence": greeting_hit,
                "error": f"已进入会话，但直发首联消息未核验（{err}），已记为待补介绍",
            }
    finally:
        # Prevent Safari tab leak when BOSS redirects job_tab or spawns new /web/geek/chat tabs
        try:
            job_url_now = run_js(job_win, job_tab, "location.href") or ""
            if str(job_url_now).startswith(ORIGIN + "/web/geek/chat") and (job_win, job_tab) != (chat_win, chat_tab):
                set_tab_url(job_win, job_tab, ORIGIN + "/web/geek/jobs")
        except Exception:
            pass
        prune_extra_chat_tabs()


def _select_chat_tab(win, tab, label_text: str):
    """Click a chat list filter tab (e.g. 全部, 未读, 新招呼, 不感兴趣)."""
    return run_js(
        win,
        tab,
        f'''(() => {{
          const target = {json.dumps(label_text)};
          const btn = [...document.querySelectorAll('.chat-user span, .user-container span, .label-list span, .label-list li, li, a')]
            .find(e => new RegExp('^' + target + '(\\\\(\\\\d+\\\\))?$').test((e.innerText || '').trim()));
          if (!btn) return false;
          btn.click();
          return true;
        }})()''',
    )


def do_mark_not_interested(task):
    """Mark an existing BOSS chat or 新招呼 greeting as 不感兴趣 without touching 屏蔽公司."""
    company = (task.get("company") or "").strip()
    recruiter = (task.get("recruiter") or "").strip()
    preview_hint = (task.get("preview_hint") or "").strip()
    tab_scope = (task.get("tab_scope") or "all").strip()
    preferred_reasons = task.get("preferred_reasons") or ["公司", "职位", "不合适", "重复推荐"]
    record_junk = bool(task.get("record_junk_company"))
    junk_reason = (task.get("junk_reason") or "").strip()
    junk_path = task.get("junk_path")
    load_scrolls = int(task.get("load_scrolls") or 8)

    recruiter_short = recruiter.split()[0] if recruiter else ""
    if not (company or recruiter_short):
        raise ValueError("标记不感兴趣缺少公司或招聘者信息")

    win, tab = _get_or_open_tab("chat")
    _check_signed_in(win, tab)
    _wait_js(win, tab, 'document.querySelectorAll(".chat-user, .main-wrap").length > 0', timeout=10.0)

    try:
        if tab_scope == "new_greeting":
            _select_chat_tab(win, tab, "新招呼")
            time.sleep(1.2)
        else:
            _select_chat_tab(win, tab, "全部")
            time.sleep(0.8)

        # Load list pages until target appears or list ends
        found_meta = None
        for _ in range(load_scrolls):
            found_meta = run_js(
                win,
                tab,
                f'''(() => {{
                  const comp = {json.dumps(company)};
                  const rec = {json.dumps(recruiter_short)};
                  const hint = {json.dumps(preview_hint)};
                  const chatV = document.querySelector('.main-wrap')?.__vue__;
                  let bl = null;
                  function walk(v) {{
                    if (!v) return;
                    const t = v.$options && (v.$options.name || v.$options._componentTag);
                    if (t === 'boss-list' && v.list$ && !bl) bl = v;
                    for (const c of (v.$children || [])) walk(c);
                  }}
                  walk(chatV);
                  const list = (bl && bl.list$) || [];
                  const idx = list.findIndex(f =>
                    (!comp || (f.brandName || '').includes(comp)) &&
                    (!rec || (f.name || '').includes(rec)) &&
                    (!hint || (f.lastText || '').includes(hint))
                  );
                  if (idx >= 0) {{
                    const hit = list[idx];
                    const vl = (bl.$children || []).find(c =>
                      c.$options && (c.$options.name === 'virtual-list' || c.$options._componentTag === 'virtual-list') && c.scrollToIndex
                    );
                    if (vl) vl.scrollToIndex(Math.max(0, idx - 2));
                    return JSON.stringify({{
                      found: true,
                      index: idx,
                      uniqueId: hit.uniqueId || '',
                      brandName: hit.brandName || '',
                      name: hit.name || '',
                      relationType: hit.relationType
                    }});
                  }}
                  if (!bl || !bl.hasMore$) return JSON.stringify({{found: false, hasMore: false}});
                  if (bl.loadMore) bl.loadMore();
                  return JSON.stringify({{found: false, hasMore: true}});
                }})()''',
            ) or {}
            if found_meta.get("found") or not found_meta.get("hasMore"):
                break
            time.sleep(0.8)

        if not found_meta or not found_meta.get("found"):
            raise ValueError(f"未在当前会话列表找到目标：{company or recruiter_short}")

        if found_meta.get("relationType") == 5:
            if record_junk and company:
                save_junk_company(company, junk_reason, path=junk_path)
            return {
                "status": "confirmed",
                "already_marked": True,
                "relation_type": 5,
                "evidence": f"该会话已为不感兴趣状态：{company or recruiter_short}",
            }

        # Wait briefly for virtual-list render after scrollToIndex, then click matching .friend-content
        time.sleep(0.45)
        needle = company or recruiter_short
        clicked_chat = _wait_js(
            win,
            tab,
            f'''(() => {{
              const comp = {json.dumps(company)};
              const rec = {json.dumps(recruiter_short)};
              const hint = {json.dumps(preview_hint)};
              const nodes = [...document.querySelectorAll('.friend-content')];
              let match = nodes.find(n =>
                (!comp || n.innerText.includes(comp)) &&
                (!rec || n.innerText.includes(rec)) &&
                (!hint || n.innerText.includes(hint))
              );
              if (!match && comp) match = nodes.find(n => n.innerText.includes(comp));
              if (!match) return '';
              match.scrollIntoView({{block: 'center'}});
              match.click();
              return JSON.stringify({{ok: true}});
            }})()''',
            timeout=3.0,
            interval=0.25,
        ) or {}
        if not clicked_chat.get("ok"):
            raise ValueError(f"未能在 DOM 中定位会话卡片：{needle}")

        hdr = _wait_js(
            win,
            tab,
            f'''(() => {{
              const h = (document.querySelector('.chat-conversation .top-info-content')?.innerText || '').replace(/\\s+/g, ' ').trim();
              return h.includes({json.dumps(needle)}) ? JSON.stringify(h) : '';
            }})()''',
            timeout=6.0,
        )
        if not hdr:
            raise ValueError(f"打开会话后头部核验超时：{needle}")
        time.sleep(0.4)

        # Open top-right menu and click ONLY 不感兴趣 (never 黑名单 / 屏蔽公司 / 删除 / 举报)
        menu_res = run_js(
            win,
            tab,
            '''(() => {
              const ul = document.querySelector('.chat-conversation .more-setting');
              let cur = ul, conv = null;
              while (cur) {
                if (cur.__vue__ && cur.__vue__.conversation$) { conv = cur.__vue__.conversation$; break; }
                cur = cur.parentElement;
              }
              if (conv && conv.relationType === 5) return JSON.stringify({ok: true, already: true});
              const lbl = document.querySelector('.chat-conversation .ui-dropmenu-label');
              if (lbl) lbl.click();
              const items = [...document.querySelectorAll('.chat-conversation .more-setting li, .chat-conversation .ui-dropmenu-list li')];
              if (items.some(e => (e.innerText || '').trim() === '取消不感兴趣')) {
                return JSON.stringify({ok: true, already: true});
              }
              const ni = items.find(e => (e.innerText || '').trim() === '不感兴趣');
              if (!ni) return JSON.stringify({ok: false, error: '未找到不感兴趣菜单项'});
              ni.click();
              return JSON.stringify({ok: true, already: false});
            })()''',
        ) or {}
        if not menu_res.get("ok"):
            raise ValueError(menu_res.get("error") or "打开不感兴趣菜单失败")
        if menu_res.get("already"):
            if record_junk and company:
                save_junk_company(company, junk_reason, path=junk_path)
            return {
                "status": "confirmed",
                "already_marked": True,
                "relation_type": 5,
                "evidence": f"该会话已为不感兴趣状态：{hdr[:80]}",
            }

        # Wait for reason modal (.zp-dialog with 选择原因)
        dlg_ready = _wait_js(
            win,
            tab,
            '''(() => {
              const dlg = [...document.querySelectorAll('.zp-dialog-wrap, .zp-dialog')]
                .find(d => d.getClientRects().length > 0 && (d.innerText || '').includes('选择原因'));
              return dlg ? true : false;
            })()''',
            timeout=4.5,
            interval=0.25,
        )
        if not dlg_ready:
            raise ValueError(f"点击不感兴趣后未弹出原因选择框：{needle}")

        # Pick safe reason (never anything containing 屏蔽)
        picked = run_js(
            win,
            tab,
            f'''(() => {{
              const prefs = {json.dumps(list(preferred_reasons))};
              const dlg = [...document.querySelectorAll('.zp-dialog-wrap, .zp-dialog')]
                .find(d => d.getClientRects().length > 0 && (d.innerText || '').includes('选择原因'));
              if (!dlg) return JSON.stringify({{ok: false, error: '弹窗已消失'}});
              const items = [...dlg.querySelectorAll('.zp-type-item')]
                .filter(i => !/屏蔽/.test(i.innerText || ''));
              let chosen = null;
              for (const p of prefs) {{
                const rx = new RegExp(p);
                chosen = items.find(i => rx.test((i.innerText || '').trim()) && !/停招|重复/.test(i.innerText || ''));
                if (chosen) break;
              }}
              if (!chosen) {{
                chosen = items.find(i => !/停招|重复/.test(i.innerText || '')) || items[0];
              }}
              if (!chosen) return JSON.stringify({{ok: false, error: '无可选安全反馈原因'}});
              chosen.click();
              return JSON.stringify({{ok: true, reason: (chosen.innerText || '').trim()}});
            }})()''',
        ) or {}
        if not picked.get("ok"):
            raise ValueError(picked.get("error") or "选择不感兴趣原因失败")

        time.sleep(0.3)
        submit_res = run_js(
            win,
            tab,
            '''(() => {
              const dlg = [...document.querySelectorAll('.zp-dialog-wrap, .zp-dialog')]
                .find(d => d.getClientRects().length > 0 && (d.innerText || '').includes('选择原因'));
              if (!dlg) return JSON.stringify({ok: false, error: '提交前弹窗消失'});
              const act = dlg.querySelector('.zp-type-item.actived');
              const btn = dlg.querySelector('.zp-btn-sure');
              if (!btn) return JSON.stringify({ok: false, error: '未找到确定按钮'});
              btn.click();
              return JSON.stringify({ok: true, actived: act ? (act.innerText || '').trim() : ''});
            })()''',
        ) or {}
        if not submit_res.get("ok"):
            raise ValueError(submit_res.get("error") or "点击确定提交失败")

        # Verify modal closed and conversation either flipped to relationType=5 or left 新招呼
        uid = found_meta.get("uniqueId") or ""
        verified = _wait_js(
            win,
            tab,
            f'''(() => {{
              const dlgOpen = [...document.querySelectorAll('.zp-dialog')]
                .some(d => d.getClientRects().length > 0 && (d.innerText || '').includes('选择原因'));
              if (dlgOpen) return '';
              const ul = document.querySelector('.chat-conversation .more-setting');
              let cur = ul, conv = null;
              while (cur) {{
                if (cur.__vue__ && cur.__vue__.conversation$) {{ conv = cur.__vue__.conversation$; break; }}
                cur = cur.parentElement;
              }}
              if (conv && conv.relationType === 5) {{
                return JSON.stringify({{ok: true, via: 'relationType_5'}});
              }}
              const cancelLi = [...document.querySelectorAll('.chat-conversation .more-setting li')]
                .some(e => (e.innerText || '').trim() === '取消不感兴趣');
              if (cancelLi) return JSON.stringify({{ok: true, via: 'cancel_menu'}});

              const uid = {json.dumps(uid)};
              const comp = {json.dumps(company)};
              const rec = {json.dumps(recruiter_short)};
              const chatV = document.querySelector('.main-wrap')?.__vue__;
              let bl = null;
              function walk(v) {{
                if (!v) return;
                const t = v.$options && (v.$options.name || v.$options._componentTag);
                if (t === 'boss-list' && v.list$ && !bl) bl = v;
                for (const c of (v.$children || [])) walk(c);
              }}
              walk(chatV);
              const list = (bl && bl.list$) || [];
              const stillActive = list.find(f =>
                (uid ? f.uniqueId === uid : ((!comp || (f.brandName || '').includes(comp)) && (!rec || (f.name || '').includes(rec))))
                && f.relationType !== 5
              );
              if (!stillActive) return JSON.stringify({{ok: true, via: 'removed_from_tab'}});
              return '';
            }})()''',
            timeout=5.5,
            interval=0.35,
        )
        if not verified or not isinstance(verified, dict) or not verified.get("ok"):
            raise ValueError(f"已提交不感兴趣，但状态未核验完成：{needle}")

        if record_junk and company:
            save_junk_company(company, junk_reason or picked.get("reason") or "不感兴趣", path=junk_path)

        time.sleep(random.uniform(1.2, 2.0))
        return {
            "status": "confirmed",
            "reason": submit_res.get("actived") or picked.get("reason") or "",
            "verified_via": verified.get("via") or "",
            "evidence": f"已标记「{company or recruiter_short}」为不感兴趣（原因：{submit_res.get('actived') or picked.get('reason')}，核验：{verified.get('via')}）",
        }
    finally:
        if tab_scope != "all":
            try:
                _select_chat_tab(win, tab, "全部")
            except Exception:
                pass


def run_safari(task):
    kind = task.get("kind")
    try:
        if kind == "status":
            return do_status()
        if kind == "inspect_dom":
            return do_inspect()
        if kind == "login":
            st = do_status()
            return {"state": st["state"], "evidence": "请直接在原有 Safari 窗口的 BOSS 标签页完成登录或验证（不新开浏览器）。"}
        if kind == "unread":
            return do_unread()
        if kind == "read_chat":
            return do_read_chat(task)
        if kind == "text":
            return do_text(task)
        if kind == "mark_not_interested":
            return do_mark_not_interested(task)
        if kind == "job_detail":
            return do_job_detail(task)
        if kind == "search":
            return do_search(task)
        if kind == "outreach":
            return do_outreach(task)
        return {"error": f"Safari 适配器暂不支持动作类型：{kind}"}
    except Exception as error:
        return {"error": str(error)}
