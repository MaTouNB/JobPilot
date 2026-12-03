import {chromium} from 'playwright-core';

export const ORIGIN = 'https://www.zhipin.com';

export function getCdpPort() {
  return process.env.BOSS_CDP_PORT || '9333';
}

export function getCdpUrl() {
  return `http://127.0.0.1:${getCdpPort()}`;
}

export async function connectSession(cdpUrl = getCdpUrl()) {
  try {
    return await chromium.connectOverCDP(cdpUrl, {timeout: 2500});
  } catch {
    return null;
  }
}

export function classify({url, challenge, login, account}) {
  if (!url || new URL(url).origin !== ORIGIN) return 'unknown';
  if (challenge) return 'verification';
  if (login && account) return 'unknown';
  if (login) return 'signed_out';
  return account ? 'signed_in' : 'unknown';
}

export async function observePage(page) {
  if (!page) return 'unknown';
  const signals = await page.evaluate(() => {
    const visible = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
    const exists = (selector) => [...document.querySelectorAll(selector)].some(visible);
    const account = exists('#header .user-nav .nav-figure img, #header a[href*="/web/geek/resume"], .nav-figure img');
    const login =
      [...document.querySelectorAll('#header a, .login-register-btn')].some(
        (el) => visible(el) && /^(登录|登录\/注册|登录注册)$/.test(el.textContent.trim())
      ) ||
      (/^\/web\/user\//.test(location.pathname) && /扫码登录|验证码登录|密码登录|手机号登录/.test(document.body.innerText));
    return {
      url: location.href,
      account,
      login,
      challenge: /安全验证|完成以下验证/.test(document.title) || /\/security-check\//.test(location.pathname),
    };
  }).catch(() => ({}));
  return classify(signals);
}

export async function observeSession(context) {
  const pages = context.pages().filter((page) => !page.isClosed() && page.url().startsWith(ORIGIN + '/'));
  const chatPage = pages.find((page) => page.url().startsWith(ORIGIN + '/web/geek/chat'));
  const target = chatPage || pages.at(-1);
  if (!target) return 'unknown';
  return observePage(target);
}

export async function getOrOpenTab(context, role) {
  const pages = context.pages().filter((page) => !page.isClosed());
  if (role === 'chat') {
    let page = pages.find((item) => item.url().startsWith(ORIGIN + '/web/geek/chat'));
    if (!page) {
      page = await context.newPage();
      await page.goto(ORIGIN + '/web/geek/chat', {waitUntil: 'domcontentloaded', timeout: 30000});
    }
    return page;
  }
  if (role === 'job') {
    let page = pages.find(
      (item) => item.url().startsWith(ORIGIN + '/') && !item.url().startsWith(ORIGIN + '/web/geek/chat')
    );
    if (!page) {
      page = await context.newPage();
      await page.goto(ORIGIN + '/web/geek/jobs', {waitUntil: 'domcontentloaded', timeout: 30000});
    }
    return page;
  }
  throw new Error('未知标签页角色：' + role);
}
