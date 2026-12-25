import json
import random
import re
import subprocess
import time
from urllib.parse import urlencode, urlsplit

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
      // 平台限流页：/web/passport/zp/403.html（账户异常行为，暂时限制访问）
      const restricted = /\\/web\\/passport\\/zp\\/403\\.html/.test(location.pathname)
        || /访问受限|暂时被限制访问|暂时无法访问此页面/.test(bodyHead);
      return JSON.stringify({url: location.href, account, login, challenge, restricted});
    })()'''
    sig = run_js(win, tab, js) or {}
    if not isinstance(sig, dict):
        return "unknown"
    url = sig.get("url") or ""
    if not url.startswith(ORIGIN + "/"):
        return "unknown"
    if sig.get("challenge"):
        return "verification"
    if sig.get("restricted"):
        return "restricted"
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


RESTRICTED_STOP = "BOSS 账户访问受限"


def _restricted_error(win, tab):
    # 限流页写明恢复时间，原样带回，提醒用户在此之前不要重试
    until = run_js(
        win,
        tab,
        "((document.body.innerText.match(/将于\\s*(\\d{4}-\\d{2}-\\d{2}\\s+\\d{2}:\\d{2})\\s*恢复/) || [])[1] || '')",
    )
    when = f"，将于 {until} 恢复正常" if until else ""
    return ValueError(f"{RESTRICTED_STOP}（平台判定账户存在异常行为）{when}，已立即停止，恢复前请勿重试")


def _check_signed_in(win, tab):
    state = observe_tab(win, tab)
    if state == "verification":
        raise ValueError("平台触发安全验证，请在 Safari 窗口手动处理")
    if state == "restricted":
        raise _restricted_error(win, tab)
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


def is_micro_company(scale_text: str) -> bool:
    s = (scale_text or "").replace(" ", "").strip()
    return bool(re.search(r"0-20人|<20人|20人以下", s))


def parse_company_scale_range(scale_text: str) -> tuple[int, int | None] | None:
    """解析 BOSS 直聘公司规模文案为 (下限, 上限)，无法识别时返回 None。"""
    s = (scale_text or "").replace(" ", "").strip()
    if not s:
        return None
    m_range = re.search(r"(\d+)-(\d+)人", s)
    if m_range:
        return int(m_range.group(1)), int(m_range.group(2))
    m_below = re.search(r"(?:<|低于)(\d+)人|(\d+)人以下", s)
    if m_below:
        val = int(m_below.group(1) or m_below.group(2))
        return 0, val
    m_above = re.search(r"(\d+)人以上", s)
    if m_above:
        return int(m_above.group(1)), None
    return None


def is_company_scale_allowed(
    scale_text: str,
    min_scale: int | None = None,
    max_scale: int | None = None,
) -> bool:
    """校验公司规模是否落在 [min_scale, max_scale] 区间内；未标明规模时默认保留。"""
    if min_scale is None and max_scale is None:
        return True
    parsed = parse_company_scale_range(scale_text)
    if parsed is None:
        return True
    lo, hi = parsed
    if min_scale is not None and lo < min_scale and (hi is None or hi <= min_scale):
        return False
    if max_scale is not None and lo > max_scale:
        return False
    return True


def do_unread(max_scrolls=12):
    win, tab = _get_or_open_tab("chat")
    state = observe_tab(win, tab)
    if state != "signed_in":
        return {"state": state, "items": [], "error": RESTRICTED_STOP if state == "restricted" else "触发安全验证" if state == "verification" else "未处于已登录状态"}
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
      const hitBubble = myMsgs.reverse().find(t => t.includes(snippet) && /送达|已读/.test(t));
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
    return data


def do_search(task):
    win, tab = _get_or_open_tab("job")
    records = []
    problems = []
    seen = set()
    limit = int(task.get("limit") or 20)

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
            url = f"{ORIGIN}/web/geek/jobs?{urlencode({'city': code, 'query': kw})}"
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
                      el.scrollIntoView({{block: 'center'}});
                      const safe = el.querySelector('.tag-list') || el.querySelector('.job-salary') || el.querySelector('.job-info');
                      if (safe) safe.click();
                      return JSON.stringify({{url, role, company, loc, salary, ctags}});
                    }})()''',
                )
                if not isinstance(meta, dict) or not meta.get("url"):
                    continue
                key = _job_key(meta["url"])
                if not key or key in seen:
                    continue
                seen.add(key)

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
                ctags = meta.get("ctags") or []
                scale_val = next((t for t in ctags if re.search(r"\d+-\d+人|\d+人以上|<20人|20人以下", t)), "")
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


def do_favorites():
    """读取个人中心「感兴趣」Tab（职位收藏）当前页的全部岗位卡片。"""
    win, tab = _get_or_open_tab("job")
    set_tab_url(win, tab, ORIGIN + "/web/geek/recommend")
    time.sleep(3.0)
    _check_signed_in(win, tab)
    clicked = run_js(win, tab, '''(() => {
      const t = document.querySelector('span[ka="personal_top_interest"]');
      if (!t) return '';
      t.click();
      return 'ok';
    })()''')
    if clicked != "ok":
        raise ValueError("个人中心未找到「感兴趣」Tab，页面结构可能已变化")
    _wait_js(
        win,
        tab,
        '''(() => {
          const list = document.querySelector('.user-jobs-tab-nav')?.nextElementSibling;
          return list && list.querySelector('li.item-boss, .data-blank-wrap') ? 'ok' : '';
        })()''',
        timeout=10.0,
    )
    items = run_js(
        win,
        tab,
        '''(() => {
          const txt = el => el ? (el.innerText || '').replace(/\\s+/g, ' ').trim() : '';
          const list = document.querySelector('.user-jobs-tab-nav')?.nextElementSibling;
          const cards = list ? [...list.querySelectorAll('li.item-boss')] : [];
          return JSON.stringify(cards.map(li => {
            const a = li.querySelector('.job-info .job-name a[href*="/job_detail/"]');
            const tags = [...li.querySelectorAll('.company-info .text .gray span')].map(txt);
            const gray = txt(li.querySelector('.job-info .gray'));
            return {
              url: a.href.split('?')[0],
              role: txt(li.querySelector('.job-name-text')),
              city: (txt(li.querySelector('.location em')) || '').split('·')[0],
              company: txt(li.querySelector('.company-info .text b')),
              company_scale: tags.find(t => /人/.test(t)) || '',
              recruiter: txt(li.querySelector('.img-box h3.name span')),
              salary: gray.split(' ')[0],
            };
          }));
        })()''',
    ) or []
    for item in items:
        item["platform_job_id"] = _job_key(item.get("url") or "")
    return {"items": items}


def do_unfavorite(task):
    """取消收藏（「取消感兴趣」），与「不感兴趣」负反馈无关，只移除收藏标记。"""
    url = task["url"]
    if not _job_key(url):
        raise ValueError("无效的 BOSS 岗位网址")
    win, tab = _get_or_open_tab("job")
    set_tab_url(win, tab, url)
    time.sleep(random.uniform(2.5, 3.5))
    _check_signed_in(win, tab)
    _wait_js(win, tab, 'Boolean(document.querySelector(".job-op a.btn-interest"))', timeout=10.0)
    state = run_js(
        win,
        tab,
        '''(() => {
          const btn = document.querySelector('.job-op a.btn-interest');
          if (!btn) return JSON.stringify({found: false});
          return JSON.stringify({found: true, text: (btn.textContent || '').trim(), active: btn.classList.contains('active')});
        })()''',
    ) or {}
    if not state.get("found"):
        raise ValueError("岗位详情页未找到「感兴趣」按钮，无法核对收藏状态")
    if not state.get("active"):
        return {"evidence": "该岗位未处于收藏状态，无需取消"}
    if state.get("text") != "取消感兴趣":
        raise ValueError(f"收藏按钮文案异常，未点击：{state.get('text')}")
    run_js(win, tab, "document.querySelector('.job-op a.btn-interest').click()")
    # 只回读按钮状态确认，未确认前不重复点击
    confirmed = _wait_js(
        win,
        tab,
        '''(() => {
          const btn = document.querySelector('.job-op a.btn-interest');
          return btn && !btn.classList.contains('active') && (btn.textContent || '').trim() === '感兴趣' ? 'ok' : '';
        })()''',
        timeout=7.0,
        interval=0.5,
    )
    if not confirmed:
        raise ValueError("已点击取消感兴趣，但按钮未变为「感兴趣」，需人工核对收藏状态")
    return {"evidence": "已取消收藏（按钮已变为「感兴趣」）"}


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
      return JSON.stringify({url: location.href, role, company, btnText, scale});
    })()'''
    info = run_js(job_win, job_tab, verify_js) or {}
    if not task.get("allow_micro") and is_micro_company(info.get("scale") or ""):
        return {
            "status": "unknown",
            "stage": "micro_company_skipped",
            "error": f"公司规模为「{info.get('scale')}」，按 20 人以下排除规则跳过",
        }
    scale_text = info.get("scale") or ""
    min_scale = task.get("company_scale_min")
    max_scale = task.get("company_scale_max")
    if not is_company_scale_allowed(scale_text, min_scale=min_scale, max_scale=max_scale):
        return {
            "status": "unknown",
            "stage": "scale_out_of_range_skipped",
            "error": f"公司规模为「{scale_text}」，不在目标区间（{min_scale or 0}-{max_scale or '不限'}人）内，跳过",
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
        if kind == "job_detail":
            return do_job_detail(task)
        if kind == "search":
            return do_search(task)
        if kind == "favorites":
            return do_favorites()
        if kind == "unfavorite":
            return do_unfavorite(task)
        if kind == "outreach":
            return do_outreach(task)
        return {"error": f"Safari 适配器暂不支持动作类型：{kind}"}
    except Exception as error:
        return {"error": str(error)}
