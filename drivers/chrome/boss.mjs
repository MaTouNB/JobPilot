import {ORIGIN, connectSession, getCdpPort, getCdpUrl, getOrOpenTab, observePage, observeSession} from './boss-session.mjs';

const cities = {
  全国: '100010000', 北京: '101010100', 上海: '101020100', 天津: '101030100', 重庆: '101040100',
  广州: '101280100', 深圳: '101280600', 杭州: '101210100', 南京: '101190100', 苏州: '101190400',
  无锡: '101190200', 常州: '101191100', 镇江: '101190300', 南通: '101190500', 扬州: '101190600',
  徐州: '101190800', 湖州: '101210200', 嘉兴: '101210300', 宁波: '101210400', 绍兴: '101210500',
  台州: '101210600', 温州: '101210700', 金华: '101210900', 合肥: '101220100', 芜湖: '101220300',
  福州: '101230100', 厦门: '101230200', 泉州: '101230500', 南昌: '101240100', 济南: '101120100',
  青岛: '101120200', 烟台: '101120500', 潍坊: '101120600', 威海: '101121300', 郑州: '101180100',
  洛阳: '101180900', 武汉: '101200100', 襄阳: '101200200', 十堰: '101201100', 长沙: '101250100',
  佛山: '101280800', 东莞: '101281600', 珠海: '101280700', 中山: '101281700', 惠州: '101280300',
  南宁: '101300100', 海口: '101310100', 成都: '101270100', 绵阳: '101270400', 贵阳: '101260100',
  昆明: '101290100', 西安: '101110100', 石家庄: '101090100', 太原: '101100100', 沈阳: '101070100',
  大连: '101070200',
};

function jobKey(url) {
  try {
    const parsed = new URL(url);
    return parsed.origin === ORIGIN && parsed.pathname.match(/^\/job_detail\/([\w-]+)\.html$/)?.[1];
  } catch {
    return null;
  }
}

function notRunningMessage() {
  return `固定浏览器未运行（127.0.0.1:${getCdpPort()} 无响应）。请先运行 scripts/boss-browser.sh start 启动专用 Chrome 窗口。`;
}

async function firstText(page, selector) {
  return (await page.locator(selector).first().textContent({timeout: 2500}).catch(() => ''))?.trim() || '';
}

async function readCompanyOnDetail(page) {
  return page.evaluate(() => {
    const links = [...document.querySelectorAll('.sider-company .company-info a, .sider-company .company-name, .sider-company .company-info h3')];
    for (const el of links) {
      const txt = (el.textContent || '').trim();
      if (txt) return txt;
    }
    const titled = document.querySelector('.sider-company .company-info a[title]');
    return (titled?.getAttribute('title') || '').trim();
  }).catch(() => '');
}

async function visit(page, url) {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      await page.goto(url, {waitUntil: 'domcontentloaded', timeout: 30000});
      break;
    } catch (err) {
      const msg = String(err.message || err);
      if (msg.includes('ERR_ABORTED') || msg.includes('interrupted by another navigation')) {
        await page.waitForLoadState('domcontentloaded', {timeout: 15000}).catch(() => {});
        await page.waitForTimeout(1000);
        if (attempt === 0 && !page.url().includes(new URL(url).pathname)) continue;
        break;
      }
      throw err;
    }
  }
  await page.waitForTimeout(800);
  if (new URL(page.url()).origin !== ORIGIN) {
    throw new Error('平台已跳转，请在固定 Chrome 窗口完成登录或验证');
  }
  const state = await observePage(page);
  if (state === 'signed_out' || state === 'verification') {
    throw new Error(state === 'verification' ? '平台触发安全验证，请在固定 Chrome 窗口手动处理' : 'BOSS 登录已失效，请在固定 Chrome 窗口重新登录');
  }
}

async function readJobDetail(page, url) {
  await visit(page, url);
  await page.waitForSelector('.job-banner h1', {timeout: 12000}).catch(() => {});
  const key = jobKey(page.url());
  const role = await firstText(page, '.job-banner .name h1, .job-banner h1');
  const company = await readCompanyOnDetail(page);
  const jd = await firstText(page, '.job-sec-text, .job-detail-section .text');
  const city = await firstText(page, '.job-area, .text-desc.text-city');
  const salary_display = await firstText(page, '.job-banner .salary');
  const education_requirement = await firstText(page, '.job-degree, .text-desc.text-degree');
  const recruiter = await firstText(page, '.boss-info .name, .job-boss-info .name');
  const chat_button_text = await firstText(page, '.btn-startchat, .btn-container .btn-startchat');
  return {
    platform: 'BOSS',
    platform_job_id: key,
    url: page.url(),
    role,
    company,
    city,
    salary_display,
    education_requirement,
    recruiter,
    jd_snapshot: jd,
    chat_button_text,
  };
}

async function search(context, task) {
  const page = await getOrOpenTab(context, 'job');
  const records = [];
  const problems = [];
  const seen = new Set();
  const limit = Number(task.limit) > 0 ? Number(task.limit) : 20;
  for (const city of task.cities) {
    const code = cities[city.replace(/市$/, '')] || (/^\d{9}$/.test(city) && city);
    if (!code) throw new Error('城市暂未收录，可填写 BOSS 搜索网址中的 9 位城市代码：' + city);
    for (const keyword of task.keywords) {
      const query = new URLSearchParams({city: code, query: keyword});
      await visit(page, ORIGIN + '/web/geek/jobs?' + query);
      await page.waitForTimeout(2000);
      const cards = page.locator('.job-card-wrap');
      if (!(await cards.first().waitFor({timeout: 15000}).then(() => true, () => false))) {
        const body = await page.locator('body').innerText().catch(() => '');
        if (/暂无相关职位|没有找到相关职位|没有找到/.test(body)) continue;
        problems.push(city + ' / ' + keyword + '：岗位列表不可读，请检查登录、验证或页面结构');
        return {records, problems};
      }
      await page.waitForTimeout(1000);
      const count = await cards.count();
      for (let i = 0; i < count; i++) {
        if (records.length >= limit) return {records, problems};
        const card = cards.nth(i);
        const cardMeta = await card.evaluate((el) => {
          const a = el.querySelector('a.job-name');
          const footer = el.querySelector('.job-card-footer');
          return {
            url: a?.href || '',
            role: (a?.textContent || '').trim(),
            company: (el.querySelector('.boss-name, .company-name, .boss-info')?.textContent || '').trim(),
            location: (el.querySelector('.company-location')?.textContent || '').trim(),
            hasFooter: !!footer,
          };
        }).catch(() => ({}));
        const key = jobKey(cardMeta.url);
        if (!key || seen.has(key)) continue;
        seen.add(key);

        // Click card safely without triggering <a class="job-name"> navigation
        const clickTarget = cardMeta.hasFooter ? card.locator('.job-card-footer').first() : card;
        await clickTarget.scrollIntoViewIfNeeded().catch(() => {});
        await clickTarget.click({force: true}).catch(() => {});
        await page.waitForFunction(
          (expected) => {
            const box = document.querySelector('.job-detail-box');
            if (!box) return false;
            const desc = (box.querySelector('.desc, .job-sec-text')?.innerText || '').trim();
            const r = (box.querySelector('.job-name, .name')?.textContent || '').trim();
            return desc.length > 10 && (!expected || r === expected);
          },
          cardMeta.role,
          {timeout: 3500}
        ).catch(() => {});
        await page.waitForTimeout(250);

        const detail = await page.evaluate((expectedRole) => {
          const box = document.querySelector('.job-detail-box');
          if (!box) return null;
          const role = (box.querySelector('.job-name, .name')?.textContent || '').trim();
          const tags = [...box.querySelectorAll('.tag-list li')].map((e) => (e.textContent || '').trim()).filter(Boolean);
          const jd = (box.querySelector('.desc, .job-sec-text')?.innerText || '').trim();
          const recruiter = (box.querySelector('.boss-info-attr, .job-boss-info .name, .boss-name')?.textContent || '').trim();
          const btn = (box.querySelector('.op-btn-chat, a[class*=chat]')?.textContent || '').trim();
          const address = (box.querySelector('.job-address-desc')?.textContent || '').trim();
          return {role, tags, jd, recruiter, btn, address, matched: !expectedRole || role === expectedRole};
        }, cardMeta.role).catch(() => null);

        if (!detail || !detail.jd) {
          problems.push(keyword + '：右侧详情未读到，已跳过 ' + key);
          continue;
        }
        const cityVal = detail.tags[0] || cardMeta.location || city;
        const expVal = detail.tags[1] || '';
        const eduVal = detail.tags[2] || detail.tags.find((t) => /大专|本科|硕士|博士|学历|高中|中专/.test(t)) || '';
        records.push({
          platform: 'BOSS',
          platform_job_id: key,
          url: cardMeta.url,
          role: detail.role || cardMeta.role,
          company: cardMeta.company,
          city: cityVal,
          experience_requirement: expVal,
          education_requirement: eduVal,
          address: detail.address,
          recruiter: detail.recruiter,
          jd_snapshot: detail.jd,
          chat_button_text: detail.btn,
          search_keyword: keyword,
          search_city: city,
        });
      }
    }
  }
  return {records, problems};
}

async function readUnread(context) {
  const page = await getOrOpenTab(context, 'chat');
  if (!page.url().startsWith(ORIGIN + '/web/geek/chat')) {
    await visit(page, ORIGIN + '/web/geek/chat');
  }
  const state = await observePage(page);
  if (state !== 'signed_in') {
    return {state, items: [], error: state === 'verification' ? '触发安全验证' : '未处于已登录状态'};
  }
  await page.waitForSelector('.friend-content', {timeout: 10000}).catch(() => {});
  await page.waitForTimeout(400);
  const items = await page.evaluate(() => {
    const selectors = [
      '.friend-content',
      '.user-list .geek-item',
      '.friend-list .friend-item',
    ];
    let nodes = [];
    for (const sel of selectors) {
      const found = [...document.querySelectorAll(sel)];
      if (found.length) {
        nodes = found;
        break;
      }
    }
    const results = [];
    for (const node of nodes) {
      const badge = node.querySelector('.notice-badge, .unread-num, .badge-count, .dot-unread');
      if (!badge) continue;
      const badgeText = (badge.textContent || '').trim();
      const visible = badge.getClientRects().length > 0 && getComputedStyle(badge).display !== 'none';
      if (!visible) continue;
      const count = /^\d+$/.test(badgeText) ? Number(badgeText) : 1;
      if (count <= 0) continue;
      const recruiter = (node.querySelector('.name-box .name-text, .name-text, .name')?.textContent || '').trim();
      const nameSpans = [...node.querySelectorAll('.name-box > span')].map((s) => (s.textContent || '').trim()).filter(Boolean);
      const company = (nameSpans[1] || node.querySelector('.company-name, .sub-title, .company')?.textContent || '').trim();
      const preview = (node.querySelector('.last-msg-text, .msg-text, .last-msg')?.textContent || '').trim();
      const time_text = (node.querySelector('.time, .time-shadow')?.textContent || '').trim();
      const chat_id = node.getAttribute('data-id') || node.getAttribute('key') || `${recruiter}|${company}`;
      results.push({chat_id, recruiter, company, preview, time_text, unread_count: count});
    }
    return results;
  }).catch(() => []);
  return {state, items, checked_at: new Date().toISOString()};
}

async function openConversation(context, task) {
  if (task.url) {
    const jobPage = await getOrOpenTab(context, 'job');
    await visit(jobPage, task.url);
    const role = await firstText(jobPage, '.job-banner .name h1, .job-banner h1');
    const company = await readCompanyOnDetail(jobPage);
    if (jobKey(jobPage.url()) !== jobKey(task.url) || (task.role && role && role !== task.role) || (task.company && company && company !== task.company)) {
      throw new Error('无法核对岗位和公司，请刷新岗位详情');
    }
    const chatBtn = jobPage.getByText('继续沟通', {exact: true}).filter({visible: true});
    if ((await chatBtn.count()) !== 1) {
      throw new Error('当前岗位没有对应的唯一「继续沟通」入口');
    }
    const beforePages = new Set(context.pages());
    await chatBtn.click();
    await jobPage.waitForTimeout(1000);
    const opened = context.pages().find((p) => !beforePages.has(p) && !p.isClosed());
    return opened || jobPage;
  }
  const chatPage = await getOrOpenTab(context, 'chat');
  if (!chatPage.url().startsWith(ORIGIN + '/web/geek/chat')) {
    await visit(chatPage, ORIGIN + '/web/geek/chat');
  }
  await chatPage.waitForSelector('.friend-content', {timeout: 12000});
  const needle = task.company || task.recruiter;
  if (!needle) throw new Error('打开会话缺少岗位链接、招聘者或公司信息');
  for (let attempt = 0; attempt < 2; attempt++) {
    let candidate = chatPage.locator('.friend-content');
    if (task.recruiter) candidate = candidate.filter({hasText: task.recruiter});
    if (task.company) candidate = candidate.filter({hasText: task.company});
    if ((await candidate.count()) < 1) {
      throw new Error('未在聊天列表中找到对应会话：' + needle);
    }
    await candidate.first().click();
    const ok = await chatPage
      .locator('.chat-conversation .top-info-content')
      .filter({hasText: needle})
      .first()
      .waitFor({timeout: 4500})
      .then(() => true, () => false);
    if (ok) {
      await chatPage.waitForTimeout(800);
      const stillOk = await chatPage
        .locator('.chat-conversation .top-info-content')
        .filter({hasText: needle})
        .first()
        .isVisible()
        .catch(() => false);
      if (stillOk) return chatPage;
    }
    await chatPage.waitForSelector('.friend-content', {timeout: 10000}).catch(() => {});
  }
  await chatPage.locator('.chat-conversation .top-info-content').filter({hasText: needle}).first().waitFor({timeout: 6000});
  return chatPage;
}

async function verifyConversationHeader(page, task) {
  const header = page.locator('.chat-conversation .top-info-content, .chat-conversation .chat-position, .chat-conversation .chat-user-info, .chat-window .chat-user-info');
  await header.first().waitFor({timeout: 8000});
  const headerText = (await header.allInnerTexts()).join(' ');
  if (task.company && !headerText.includes(task.company)) {
    throw new Error('会话头部公司核验不足：' + headerText.slice(0, 80));
  }
  if (task.role && !headerText.includes(task.role)) {
    throw new Error('会话头部岗位核验不足：' + headerText.slice(0, 80));
  }
  return headerText.trim();
}

async function extractMessages(page, limit = 12) {
  return page.evaluate((maxCount) => {
    const nodes = [...document.querySelectorAll('.chat-conversation .message-item, .chat-conversation .item-myself, .chat-conversation .item-friend')];
    const seen = new Set();
    const list = [];
    for (const node of nodes) {
      if (seen.has(node)) continue;
      seen.add(node);
      const cls = node.className || '';
      const sender = /myself|\bme\b/.test(cls) ? 'me' : 'other';
      const text = (node.querySelector('.text, .msg-text, .content')?.textContent || node.textContent || '').trim();
      const status = (node.querySelector('.status, .status-read, .msg-status')?.textContent || '').trim();
      if (text) list.push({sender, text, status});
    }
    return list.slice(-maxCount);
  }, limit).catch(() => []);
}

async function readChat(context, task) {
  const page = await openConversation(context, task);
  const header = await verifyConversationHeader(page, task);
  const messages = await extractMessages(page, Number(task.limit) || 12);
  return {header, messages, checked_at: new Date().toISOString()};
}

async function sendTextInConversation(chatPage, text) {
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      await chatPage.waitForLoadState('domcontentloaded', {timeout: 10000}).catch(() => {});
      const editor = chatPage.locator('#chat-input:visible, .chat-conversation .chat-input:visible, .chat-conversation [contenteditable="true"]:visible, .chat-conversation textarea:visible').first();
      await editor.waitFor({timeout: 8000});
      await chatPage.waitForTimeout(300);
      await editor.focus({timeout: 5000});
      await editor.click({force: true, timeout: 5000});
      await chatPage.keyboard.press('Meta+A').catch(() => {});
      await chatPage.keyboard.press('Backspace').catch(() => {});
      await chatPage.keyboard.insertText(text);
      await chatPage.waitForTimeout(350);
      const sendBtn = chatPage.locator('.chat-conversation button.btn-send, .chat-conversation .btn-send').first();
      const isDisabled = await sendBtn.evaluate((el) => el.classList.contains('disabled') || el.disabled).catch(() => false);
      if (isDisabled) {
        await editor.focus({timeout: 3000}).catch(() => {});
        await chatPage.keyboard.type(' ');
        await chatPage.keyboard.press('Backspace');
        await chatPage.waitForTimeout(250);
      }
      await chatPage.keyboard.press('End').catch(() => {});
      await chatPage.keyboard.press('Enter');
      await chatPage.waitForTimeout(300);
      const stillInEditor = (await editor.innerText().catch(() => '')).trim();
      if (stillInEditor) {
        await sendBtn.click({force: true, timeout: 5000});
      }
      return;
    } catch (err) {
      if (attempt === 0 && /detached|not stable|Execution context/i.test(String(err.message || err))) {
        await chatPage.waitForTimeout(1000);
        continue;
      }
      throw err;
    }
  }
}

async function outreach(context, task) {
  const defaultGreeting = (task.default_greeting || '').trim();
  const requireGreeting = Boolean(task.require_greeting && defaultGreeting);
  const intro = (task.intro || '').trim();
  if (!intro) throw new Error('首联缺少针对 JD 的切入消息正文');

  const key = jobKey(task.url);
  const jobPage = await getOrOpenTab(context, 'job');
  let startedFromSplitPane = false;
  let chatPage = null;

  // Prefer native split-pane on /web/geek/jobs if matching card is already visible (avoids /job_detail/ redirects)
  if (key && jobPage.url().includes('/web/geek/jobs')) {
    const card = jobPage.locator(`.job-card-wrap:has(a.job-name[href*="${key}"])`).first();
    if ((await card.count()) === 1) {
      const clickArea = card.locator('.tag-list, .job-salary').first();
      await clickArea.scrollIntoViewIfNeeded().catch(() => {});
      await clickArea.click();
      await jobPage.waitForFunction(
        (expected) => {
          const box = document.querySelector('.job-detail-box');
          if (!box) return false;
          const r = (box.querySelector('.job-name, .name')?.textContent || '').trim();
          return !expected || r === expected;
        },
        task.role || '',
        {timeout: 6000}
      );
      await jobPage.waitForTimeout(400);

      // Hard-assert right-pane role matches before clicking 立即沟通
      const boxRole = await firstText(jobPage, '.job-detail-box .job-name, .job-detail-box .name');
      if (task.role && boxRole !== task.role) {
        throw new Error(`右侧详情岗位不匹配（期望：${task.role}，实际：${boxRole}），已中止点击`);
      }

      const boxBtnText = await firstText(jobPage, '.job-detail-box .op-btn-chat');
      if (boxBtnText === '继续沟通') {
        return {
          status: 'unknown',
          stage: 'already_chatting',
          error: '该岗位入口已显示「继续沟通」，请先回查原会话确认是否需要补发自我介绍，避免重复首联',
        };
      }
      if (boxBtnText === '立即沟通') {
        const beforePages = new Set(context.pages());
        await jobPage.locator('.job-detail-box .op-btn-chat').first().click();
        await jobPage.waitForTimeout(1800);
        // Handle optional greeting popup or stay-on-page modal if BOSS shows one
        const stayBtn = jobPage.locator('.greet-boss-dialog .cancel-btn, .dialog-wrap .cancel-btn').first();
        if (await stayBtn.isVisible().catch(() => false)) {
          await stayBtn.click().catch(() => {});
          await jobPage.waitForTimeout(400);
        }
        const extraTab = context.pages().find((p) => !beforePages.has(p) && !p.isClosed());
        if (extraTab && extraTab.url().includes('/web/geek/chat')) {
          chatPage = extraTab;
        }
        startedFromSplitPane = true;
      }
    }
  }

  if (!startedFromSplitPane) {
    await visit(jobPage, task.url);
    await jobPage.waitForSelector('.job-banner h1', {timeout: 12000}).catch(() => {});
    const role = await firstText(jobPage, '.job-banner .name h1, .job-banner h1');
    const company = await readCompanyOnDetail(jobPage);
    if (jobKey(jobPage.url()) !== key || (task.role && role && role !== task.role) || (task.company && company && !company.includes(task.company) && !task.company.includes(company))) {
      throw new Error(`无法核对岗位和公司（页面：${company} / ${role}）`);
    }

    const existingChatBtn = jobPage.getByText('继续沟通', {exact: true}).filter({visible: true});
    if ((await existingChatBtn.count()) > 0) {
      return {
        status: 'unknown',
        stage: 'already_chatting',
        error: '该岗位入口已显示「继续沟通」，请先回查原会话确认是否需要补发自我介绍，避免重复首联',
      };
    }

    const startBtn = jobPage.getByText('立即沟通', {exact: true}).filter({visible: true});
    if ((await startBtn.count()) !== 1) {
      throw new Error('当前岗位详情没有唯一的「立即沟通」入口');
    }

    const beforePages = new Set(context.pages());
    await startBtn.click();
    await jobPage.waitForTimeout(1400);
    chatPage = context.pages().find((p) => !beforePages.has(p) && !p.isClosed()) || jobPage;
    const hasConversation = await chatPage.locator('.chat-conversation, .chat-window').first().isVisible().catch(() => false);
    if (!hasConversation) {
      const continueBtn = jobPage.getByText('继续沟通', {exact: true}).filter({visible: true});
      if ((await continueBtn.count()) === 1) {
        await continueBtn.click();
        await jobPage.waitForTimeout(1000);
        chatPage = context.pages().find((p) => !beforePages.has(p) && !p.isClosed()) || jobPage;
      }
    }
  }

  // Always verify & send Step 2 in the persistent chat tab (reloading list cleanly if needed)
  if (!chatPage || !chatPage.url().includes('/web/geek/chat')) {
    chatPage = await getOrOpenTab(context, 'chat');
    await chatPage.reload({waitUntil: 'domcontentloaded', timeout: 20000}).catch(() => {});
    await chatPage.waitForSelector('.friend-content', {timeout: 12000});
    await chatPage.waitForTimeout(800);
    const recruiterShort = (task.recruiter || '').split(/\s+/)[0];
    let candidate = chatPage.locator('.friend-content');
    if (task.company) candidate = candidate.filter({hasText: task.company});
    if (recruiterShort && (await candidate.filter({hasText: recruiterShort}).count()) > 0) {
      candidate = candidate.filter({hasText: recruiterShort});
    }
    if ((await candidate.count()) < 1) {
      return {
        status: 'unknown',
        stage: 'greeting_unverified',
        error: `已点击「立即沟通」，但未在聊天列表找到会话（${task.company} / ${recruiterShort}）`,
      };
    }
    await candidate.first().click();
    await chatPage.locator('.chat-conversation .top-info-content').filter({hasText: task.company || recruiterShort}).first().waitFor({timeout: 8000});
    await chatPage.waitForTimeout(500);
  }

  await verifyConversationHeader(chatPage, {company: task.company, role: task.role});

  const myMessages = chatPage.locator('.chat-conversation .item-myself, .chat-conversation .message-item.me');
  let greetingEvidence = '';
  if (defaultGreeting) {
    const greetingLocator = myMessages.filter({hasText: defaultGreeting});
    const greetingOk = await greetingLocator.first().waitFor({timeout: 5000}).then(() => true, () => false);
    if (greetingOk) {
      greetingEvidence = (await greetingLocator.first().innerText().catch(() => defaultGreeting)).trim();
    } else if (requireGreeting) {
      const snapshot = await extractMessages(chatPage, 5);
      return {
        status: 'unknown',
        stage: 'greeting_unverified',
        error: '已点击「立即沟通」，但未在原会话核验到默认招呼语',
        messages: snapshot,
      };
    }
  }

  // Step 2: send tailored intro in the same lock cycle and conversation
  try {
    const introMatches = myMessages.filter({hasText: intro.slice(0, 16)});
    const beforeCount = await introMatches.count();
    if (beforeCount === 0) {
      await sendTextInConversation(chatPage, intro);
      await introMatches.nth(0).waitFor({timeout: 8000});
    }
    const introEvidence = (await introMatches.first().innerText()).trim();
    const evidence = greetingEvidence
      ? `两步首联已核验：1) 默认招呼「${greetingEvidence}」；2) 自我介绍「${introEvidence}」`
      : `直发首联已核验：「${introEvidence}」`;
    return {
      status: 'confirmed',
      stage: 'completed',
      greeting_evidence: greetingEvidence,
      intro_evidence: introEvidence,
      evidence,
    };
  } catch (err) {
    return {
      status: 'unknown',
      stage: 'pending_intro',
      greeting_evidence: greetingEvidence,
      error: `已进入会话，但首联消息未核验（${err.message}），已记为待补介绍`,
    };
  }
}

async function perform(context, task) {
  if (task.kind === 'greet') {
    throw new Error('已停用单独默认 greet，请使用两步首联 outreach（立即沟通 + 补发自我介绍）');
  }
  if (task.kind === 'outreach') {
    return outreach(context, task);
  }
  if (task.kind === 'feedback') {
    const jobPage = await getOrOpenTab(context, 'job');
    await visit(jobPage, task.url);
    const role = await firstText(jobPage, '.job-banner .name h1, .job-banner h1');
    const company = await readCompanyOnDetail(jobPage);
    if (jobKey(jobPage.url()) !== jobKey(task.url) || role !== task.role || company !== task.company) {
      throw new Error('无法核对岗位和公司，请刷新岗位详情');
    }
    const control = jobPage.getByText('不感兴趣', {exact: true}).filter({visible: true});
    if ((await control.count()) !== 1) throw new Error('当前岗位详情没有唯一的不感兴趣入口');
    await control.click();
    const receipt = jobPage.getByText(/已减少此类推荐|已标记为不感兴趣|反馈成功/).filter({visible: true});
    await receipt.first().waitFor({timeout: 6000});
    return {evidence: 'BOSS 岗位详情显示：' + (await receipt.first().innerText())};
  }

  const chatPage = await openConversation(context, task);
  await verifyConversationHeader(chatPage, task);
  const messages = chatPage.locator('.chat-conversation .item-myself, .chat-conversation .message-item.me');
  const matches = messages.filter({hasText: task.kind === 'text' ? task.message : task.filename});
  const before = await matches.count();
  if (task.kind === 'text') {
    await sendTextInConversation(chatPage, task.message);
  } else {
    const input = chatPage.locator('.chat-conversation input[type=file]');
    if ((await input.count()) !== 1) throw new Error('无法定位会话附件入口');
    await input.setInputFiles({
      name: task.filename,
      mimeType: 'application/pdf',
      buffer: Buffer.from(task.file, 'base64'),
    });
  }
  await matches.nth(before).waitFor({timeout: 8000});
  return {evidence: '已在核对后的会话中观察到新增的本人消息：' + (await matches.nth(before).innerText())};
}

async function inspectDom(context) {
  const tabs = [];
  for (const page of context.pages()) {
    if (page.isClosed()) continue;
    const url = page.url();
    const title = await page.title().catch(() => '');
    const state = url.startsWith(ORIGIN + '/') ? await observePage(page) : 'other';
    tabs.push({url, title, state});
  }
  return {port: getCdpPort(), tabs};
}

let attached;
try {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const task = JSON.parse(input);
  let result;
  attached = await connectSession(getCdpUrl());

  if (task.kind === 'status') {
    const context = attached?.contexts()[0];
    result = {
      state: context ? await observeSession(context) : 'disconnected',
      port: getCdpPort(),
      tabs: context ? context.pages().filter((p) => !p.isClosed()).map((p) => p.url()) : [],
    };
  } else if (task.kind === 'login') {
    if (!attached) {
      result = {error: notRunningMessage()};
    } else {
      const ctx = attached.contexts()[0];
      const tab = await getOrOpenTab(ctx, 'chat');
      await tab.bringToFront();
      result = {
        state: await observePage(tab),
        evidence: '已切换到固定 Chrome 窗口，请在该窗口完成 BOSS 登录或安全验证。',
      };
    }
  } else if (!attached) {
    throw new Error(notRunningMessage());
  } else {
    const ctx = attached.contexts()[0];
    if (task.kind === 'search') {
      result = await search(ctx, task);
    } else if (task.kind === 'job_detail') {
      const jobPage = await getOrOpenTab(ctx, 'job');
      result = await readJobDetail(jobPage, task.url);
    } else if (task.kind === 'unread') {
      result = await readUnread(ctx);
    } else if (task.kind === 'read_chat') {
      result = await readChat(ctx, task);
    } else if (task.kind === 'inspect_dom') {
      result = await inspectDom(ctx);
    } else {
      result = await perform(ctx, task);
    }
  }
  console.log(JSON.stringify(result));
} catch (error) {
  const detail = String(error.message || error);
  console.log(JSON.stringify({error: detail.split('\n')[0]}));
} finally {
  if (attached) {
    await attached.close().catch(() => {});
  }
}
