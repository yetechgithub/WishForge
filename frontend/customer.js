'use strict';

const $ = (id) => document.getElementById(id);
const appBasePath = (window.WISH_POOL_BASE_PATH ?? new URL('./', document.baseURI).pathname).replace(/\/+$/, '');
const rememberedUsernameKey = 'wish_pool_remembered_username';
const marketRoutePattern = /^#\/m\/(need|give)(\/mine)?$/;
const completedDemandRoute = '#/m/need/completed';
const market = {
  need: {
    title: '需求市场',
    mine: '我的需求',
    description: '找服务 / 求指导 / 找产品',
    latest: '最新需求',
    publish: '发布需求',
    empty: '暂时没有待完成的需求。',
    categories: ['开发', '指导', '产品和服务', '其他需求'],
  },
  give: {
    title: '服务入驻',
    mine: '我的服务',
    description: '提供技术 / 服务 / 提供产品',
    latest: '最新服务',
    publish: '入驻服务',
    empty: '暂时还没有入驻的服务。',
    categories: ['技术入驻', '指导入驻', '产品与服务入驻', '其他入驻'],
  },
};
const viewNames = ['home', 'market', 'activity', 'rules', 'profile'];
const avatarNames = ['小猫', '小狗', '小熊', '兔子', '狐狸', '熊猫'];
const graphemeSegmenter = typeof Intl.Segmenter === 'function'
  ? new Intl.Segmenter('zh-CN', { granularity: 'grapheme' }) : null;
const chinaTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit',
});
const cardTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
let user = null;
let activity = null;
let authVersion = 0;
let publishRole = 'need';
let detailPost = null;
let detailVersion = 0;
let memberProfileVersion = 0;
let afterAuth = null;
let routeVersion = 0;
let sessionVersion = 0;
let sessionRefresh = null;
const retryKeys = new Map();
const supportRetryKeys = new Map();
const publicPostRequests = new Map();
let noticeTimer;
let refreshingActivity = false;
let activitySyncFailed = false;
let currentWish = null;
let wishReadVersion = 0;
let wishRefresh = null;
let wishBusy = false;
let avatarChoice = null;
let avatarBlob = null;
let avatarPreviewUrl = '';
let avatarLoadVersion = 0;
let avatarLoading = false;
let inboxKind = 'system';
let inboxRevision = 0;
let inboxRefresh = null;
let inboxRead = null;
let inboxMessages = [];
let inboxLoaded = false;
let inboxRenderedKey = '';

function retryEntries(path, method) {
  if (method !== 'POST') return null;
  if (path === '/api/support/messages') return supportRetryKeys;
  if (path === '/api/posts' || path === '/api/inbox' || /^\/api\/posts\/\d+\/comments$/.test(path)) return retryKeys;
  return null;
}

function makeRetryKey() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

function retryKey(entries, signature) {
  const previous = entries.get(signature);
  const now = Date.now();
  if (previous && now - previous.createdAt < 24 * 60 * 60 * 1000) return previous;

  const entry = { key: makeRetryKey(), createdAt: now };
  entries.delete(signature);
  entries.set(signature, entry);
  if (entries.size > 32) entries.delete(entries.keys().next().value);
  return entry;
}

async function api(path, method = 'GET', values) {
  const requestSession = sessionVersion;
  const body = values ? JSON.stringify(values) : undefined;
  const headers = body ? { 'Content-Type': 'application/json' } : {};
  const entries = body && typeof crypto?.getRandomValues === 'function' ? retryEntries(path, method) : null;
  const signature = entries ? path + ' ' + body : '';
  const entry = entries ? retryKey(entries, signature) : null;
  if (entry) headers['Idempotency-Key'] = entry.key;
  let response;
  try {
    response = await fetch(appBasePath + path, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      headers,
      body,
    });
  } catch {
    throw new Error('暂时无法连接服务，请稍后重试。');
  }

  const data = await response.json().catch(() => null);
  const validBody = data && typeof data === 'object' && !Array.isArray(data);
  const confirmed = response.ok && validBody && (!entry || data.received === true
    || [data.post?.id, data.comment?.id, data.message?.id].some(Number.isSafeInteger));
  const rejected = !response.ok && validBody && response.status >= 400 && response.status < 500
    && response.status !== 408 && typeof data.error === 'string';
  if ((confirmed || rejected) && entry && entries.get(signature) === entry) entries.delete(signature);
  if (!confirmed) {
    if (response.status === 401 && requestSession === sessionVersion && !path.startsWith('/api/auth/')) {
      if (path === '/api/profile') void syncUser();
      else updateUser(null);
    }
    const error = new Error(data?.error || '操作暂未完成，请稍后重试。');
    error.code = data?.code;
    throw error;
  }
  return data;
}

function element(tag, className, content) {
  const node = document.createElement(tag);
  node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

function notice(text) {
  const box = $('notice');
  box.textContent = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.textContent = ''; }, 3500);
}

function setError(id, message = '') {
  const error = $(id);
  error.textContent = message;
  error.hidden = !message;
}

function formatDate(value, formatter = chinaTime) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : formatter.format(date);
}

function openDialog(id) {
  const dialog = $(id);
  if (dialog.open) return;
  const other = document.querySelector('dialog[open]');
  if (other) other.close();
  dialog.showModal();
}

document.querySelectorAll('[data-close]').forEach((button) => {
  button.addEventListener('click', () => button.closest('dialog').close());
});
$('open-community').addEventListener('click', () => openDialog('community-dialog'));

async function openMemberProfile(userId) {
  const dialog = $('member-profile-dialog');
  const content = $('member-profile-content');
  const status = $('member-profile-status');
  const version = ++memberProfileVersion;
  content.hidden = true;
  status.hidden = false;
  status.textContent = '正在读取用户资料';
  if (!dialog.open) dialog.showModal();

  try {
    const member = user?.id === userId ? user : (await api('/api/members/' + userId)).user;
    if (version !== memberProfileVersion || !dialog.open) return;
    const nickname = $('member-profile-nickname');
    nickname.textContent = member.nickname || '';
    nickname.hidden = !member.nickname || member.nickname === member.username;
    $('member-profile-username').textContent = member.username;
    showAvatar('member-profile-avatar', member.avatarUrl || presetAvatar(1));
    status.hidden = true;
    content.hidden = false;
  } catch (error) {
    if (version === memberProfileVersion && dialog.open) status.textContent = error.message;
  }
}

$('member-profile-avatar').addEventListener('error', () => {
  showAvatar('member-profile-avatar', presetAvatar(1));
});

function bindForm(id, errorId, submit) {
  const form = $(id);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    if (button.disabled) return;
    const values = Object.fromEntries(new FormData(form));
    button.disabled = true;
    setError(errorId);
    try {
      await submit(values);
    } catch (error) {
      setError(errorId, error.message);
    } finally {
      button.disabled = false;
    }
  });
}

function shorten(text, maxLength) {
  const segments = graphemeSegmenter ? graphemeSegmenter.segment(text) : text;
  const characters = [];
  for (const segment of segments) {
    if (characters.length === maxLength) {
      characters[maxLength - 1] = '…';
      break;
    }
    characters.push(typeof segment === 'string' ? segment : segment.segment);
  }
  return characters.join('');
}

function updateUser(currentUser) {
  const previousId = user?.id;
  sessionVersion++;
  user = currentUser?.role !== 'admin' ? currentUser : null;
  if (user?.username) rememberUsername(user.username);
  $('open-auth').hidden = Boolean(user);
  $('open-account').hidden = !user;
  const name = user?.nickname || user?.username || '';
  $('member-name').textContent = shorten(name, 8);
  $('member-name').title = name;
  $('open-account').setAttribute('aria-label', name ? '个人信息：' + name : '个人信息');
  if (user) showAvatar('member-avatar', user.avatarUrl || presetAvatar(1));
  else $('member-avatar').removeAttribute('src');
  if (previousId !== user?.id) {
    retryKeys.clear();
    resetInbox();
    void refreshInbox();
    if ($('post-dialog').open && detailPost) void showPostDetail(detailPost);
    wishReadVersion++;
    showCurrentWish(null);
    if (previousId) $('wish-content').value = '';
    setError('wish-error');
    if (location.hash === '#/luck') void syncCurrentWish();
    if (location.hash === '#/profile' || marketRoutePattern.exec(location.hash)?.[2]) void route();
  }
}

function rememberUsername(username) {
  try {
    localStorage.setItem(rememberedUsernameKey, username);
  } catch {
    // Keep login available when browser storage is disabled.
  }
}

function getRememberedUsername() {
  try {
    return localStorage.getItem(rememberedUsernameKey) || '';
  } catch {
    return '';
  }
}

async function syncUser(showError = false) {
  if (sessionRefresh?.version === sessionVersion) {
    sessionRefresh.showError ||= showError;
    return;
  }
  const request = { version: sessionVersion, showError };
  sessionRefresh = request;
  try {
    const result = await api('/api/session');
    if (request.version === sessionVersion) updateUser(result.user);
  } catch {
    if (request.showError && request.version === sessionVersion) notice('暂时无法读取登录状态，请稍后重试。');
  } finally {
    if (sessionRefresh === request) sessionRefresh = null;
  }
}

function showAuthView(mode) {
  authVersion++;
  $('auth-title').textContent = { login: '账号登录', register: '注册账号', support: '联系客服' }[mode];
  $('auth-form').hidden = mode !== 'login';
  $('auth-register-link').hidden = mode !== 'login';
  $('register-form').hidden = mode !== 'register';
  $('support-view').hidden = mode !== 'support';
  $('auth-password').value = '';
  $('register-form').reset();
  $('register-confirm-password').removeAttribute('aria-invalid');
  $('support-form').reset();
  $('support-form').hidden = false;
  $('support-success').hidden = true;
  setError('auth-error');
  setError('register-error');
  setError('support-error');
}

function showAuth() {
  showAuthView('login');
  $('auth-username').value = getRememberedUsername();
  openDialog('auth-dialog');
  $('auth-username').focus();
}

function requireUser(onLogin) {
  if (user) return true;
  afterAuth = onLogin;
  showAuth();
  return false;
}

$('open-auth').addEventListener('click', () => {
  afterAuth = null;
  showAuth();
});
$('auth-dialog').addEventListener('close', () => {
  if ($('auth-dialog').open) return;
  afterAuth = null;
  $('auth-username').value = '';
  showAuthView('login');
});

$('auth-form').addEventListener('input', () => setError('auth-error'));
$('register-form').addEventListener('input', () => {
  $('register-confirm-password').removeAttribute('aria-invalid');
  setError('register-error');
});

async function submitAuth(mode, values) {
  const formVersion = authVersion;
  const dialog = $('auth-dialog');
  const credentialFields = Array.from(dialog.querySelectorAll('#auth-form input, #register-form input'));
  const viewControls = dialog.querySelectorAll('#open-register, #open-support, #register-form [data-auth-back]');
  credentialFields.forEach((field) => { field.readOnly = true; });
  viewControls.forEach((button) => { button.disabled = true; });
  let result;
  try {
    result = await api('/api/auth/' + mode, 'POST', values);
  } catch (error) {
    if (dialog.open && formVersion === authVersion) throw error;
    return;
  } finally {
    credentialFields.forEach((field) => { field.readOnly = false; });
    viewControls.forEach((button) => { button.disabled = false; });
  }

  if (!result.user || result.user.role === 'admin') throw new Error('请使用自己的账号登录。');
  updateUser(result.user);
  if (!dialog.open || formVersion !== authVersion) return;
  const next = afterAuth;
  afterAuth = null;
  dialog.close();
  notice(mode === 'register' ? '注册成功，已登录' : '已登录');
  if (next) next();
}

bindForm('auth-form', 'auth-error', (values) => submitAuth('login', values));
bindForm('register-form', 'register-error', (values) => {
  if (values.confirmPassword !== values.password) {
    const confirmation = $('register-confirm-password');
    confirmation.setAttribute('aria-invalid', 'true');
    confirmation.focus();
    throw new Error('两次输入的密码不一致。');
  }
  return submitAuth('register', values);
});

$('open-register').addEventListener('click', () => {
  const username = $('auth-username').value.trim();
  showAuthView('register');
  $('register-username').value = username;
  $('register-username').focus();
});

$('open-support').addEventListener('click', () => {
  const username = $('auth-username').value.trim();
  showAuthView('support');
  $('support-username').value = username;
  $(username ? 'support-content' : 'support-username').focus();
});

document.querySelectorAll('[data-auth-back]').forEach((button) => {
  button.addEventListener('click', () => {
    const username = $('register-form').hidden ? $('auth-username').value : $('register-username').value;
    showAuthView('login');
    $('auth-username').value = username;
    $('auth-username').focus();
  });
});

bindForm('support-form', 'support-error', async (values) => {
  const formVersion = authVersion;
  try {
    await api('/api/support/messages', 'POST', values);
  } catch (error) {
    if ($('auth-dialog').open && formVersion === authVersion) throw error;
    return;
  }
  if (!$('auth-dialog').open || formVersion !== authVersion) return;
  $('support-form').reset();
  $('support-form').hidden = true;
  $('support-success').hidden = false;
  $('support-status').focus();
});

function setInboxCount(count) {
  const badge = $('inbox-badge');
  badge.hidden = !count;
  badge.textContent = count || '';
  $('open-inbox').setAttribute('aria-label', count ? `消息，${count} 条未读` : '消息');
}

function resetInbox() {
  inboxRevision++;
  inboxRefresh = null;
  inboxRead = null;
  inboxMessages = [];
  inboxLoaded = false;
  inboxRenderedKey = '';
  inboxKind = 'system';
  $('inbox-dialog').close();
  $('inbox-reply').reset();
  setError('inbox-error');
  setInboxCount(0);
  renderInbox();
}

function inboxItem(message) {
  const item = element('li', 'inbox-item');
  if (message.sentByMe) item.classList.add('inbox-item-own');
  const meta = element('div', 'inbox-item-meta');
  if (message.kind === 'conversation') {
    const avatar = element('img', 'avatar');
    avatar.alt = '';
    avatar.width = avatar.height = 24;
    avatar.src = message.sentByMe ? avatarSource(user?.avatarUrl || presetAvatar(1)) : appBasePath + '/logo.jpg';
    avatar.addEventListener('error', () => { avatar.src = presetAvatar(1); }, { once: true });
    meta.append(avatar, element('strong', '', message.sentByMe ? '我' : '渝AI社区官方'));
  } else {
    meta.append(element('strong', '', '渝AI社区'));
  }
  const time = element('time', '', formatDate(message.createdAt, cardTime));
  time.dateTime = message.createdAt;
  time.title = formatDate(message.createdAt);
  meta.append(time);
  item.append(meta, element('p', 'inbox-item-content', message.content));
  return item;
}

function renderInbox() {
  document.querySelectorAll('[data-inbox-kind]').forEach((button) => {
    const kind = button.dataset.inboxKind;
    button.setAttribute('aria-pressed', String(kind === inboxKind));
    const badge = $('inbox-' + kind + '-badge');
    const count = inboxMessages.filter((message) => message.kind === kind && message.unread).length;
    badge.hidden = !count;
    badge.textContent = count || '';
  });

  const messages = inboxMessages.filter((message) => message.kind === inboxKind);
  if (inboxKind === 'conversation') messages.reverse();
  const list = $('inbox-list');
  const key = inboxKind + ':' + messages.map((message) => message.id).join(',');
  if (key !== inboxRenderedKey) {
    const follow = !inboxRenderedKey.startsWith(inboxKind + ':')
      || list.scrollHeight - list.scrollTop - list.clientHeight < 24;
    const scrollTop = list.scrollTop;
    list.replaceChildren(...messages.map(inboxItem));
    list.scrollTop = inboxKind === 'conversation' && follow ? list.scrollHeight : scrollTop;
    inboxRenderedKey = key;
  }

  $('inbox-status').textContent = messages.length ? '' : inboxKind === 'system'
    ? '暂时没有系统通知。' : '暂时没有会话消息。';
  $('inbox-reply').hidden = inboxKind !== 'conversation';
}

async function markInboxRead() {
  const dialog = $('inbox-dialog');
  if (!user || !dialog.open || document.hidden || inboxRefresh || inboxRead) return;
  const kind = inboxKind;
  const latestUnread = inboxMessages.find((message) => message.kind === kind && message.unread);
  if (!latestUnread) return;

  const revision = inboxRevision;
  const reading = api('/api/inbox/read', 'POST', { kind, throughId: latestUnread.id });
  inboxRead = reading;
  try {
    const { unreadCount } = await reading;
    if (revision !== inboxRevision) return;
    setInboxCount(unreadCount);
    for (const message of inboxMessages) {
      if (message.kind === kind && message.id <= latestUnread.id) message.unread = false;
    }
    if (dialog.open) renderInbox();
  } catch (error) {
    if (revision === inboxRevision && dialog.open) $('inbox-status').textContent = error.message;
  } finally {
    if (inboxRead === reading) {
      inboxRead = null;
      if (!inboxRefresh && inboxKind !== kind) void markInboxRead();
    }
  }
}

async function refreshInbox(showLoading = false, force = false) {
  if (!user) return;
  const dialog = $('inbox-dialog');
  const open = dialog.open;
  if (!force && inboxRefresh?.open === open) return;
  const request = { open };
  inboxRefresh = request;
  if (showLoading) $('inbox-status').textContent = '正在读取消息';

  try {
    if (inboxRead) await inboxRead.catch(() => {});
    if (inboxRefresh !== request) return;
    const result = await api(open ? '/api/inbox' : '/api/inbox/count');
    if (inboxRefresh !== request) return;
    setInboxCount(result.unreadCount);
    if (open && dialog.open) {
      inboxMessages = result.messages;
      inboxLoaded = true;
      renderInbox();
    }
  } catch (error) {
    if (inboxRefresh === request && open && dialog.open) $('inbox-status').textContent = error.message;
    return;
  } finally {
    if (inboxRefresh === request) inboxRefresh = null;
  }
  if (open) void markInboxRead();
}

function openInbox() {
  const dialog = $('inbox-dialog');
  openDialog('inbox-dialog');
  renderInbox();
  if (inboxKind === 'conversation') $('inbox-list').scrollTop = $('inbox-list').scrollHeight;
  void refreshInbox(!inboxLoaded);
  dialog.querySelector('[aria-pressed="true"]').focus();
}

$('open-inbox').addEventListener('click', () => {
  if (requireUser(openInbox)) openInbox();
});

document.querySelectorAll('[data-inbox-kind]').forEach((button) => {
  button.addEventListener('click', () => {
    if (inboxKind === button.dataset.inboxKind) return;
    inboxKind = button.dataset.inboxKind;
    renderInbox();
    if (inboxLoaded) void markInboxRead();
    else void refreshInbox(true);
  });
});

bindForm('inbox-reply', 'inbox-error', async ({ content }) => {
  const revision = inboxRevision;
  const input = $('inbox-reply-content');
  try {
    await api('/api/inbox', 'POST', { content });
  } catch (error) {
    if (revision === inboxRevision) throw error;
    return;
  }
  if (revision !== inboxRevision) return;
  if (input.value === content) input.value = '';
  await refreshInbox(false, true);
  if ($('inbox-dialog').open && inboxKind === 'conversation') {
    const list = $('inbox-list');
    list.scrollTop = list.scrollHeight;
  }
});

function presetAvatar(choice) {
  return appBasePath + '/avatars/' + choice + '.png';
}

function showAvatar(id, url) {
  const image = $(id);
  const source = avatarSource(url);
  if (image.getAttribute('src') !== source) image.src = source;
}

function avatarSource(url) {
  // Also accept unprefixed avatar paths returned by older backend deployments.
  if (/^\/(?:avatars|api)\//.test(url) && !url.startsWith(appBasePath + '/')) return appBasePath + url;
  return url;
}

function postAuthor({ userId, username, nickname, avatarUrl }, compact = false) {
  const author = element('span', 'post-author');
  const displayName = nickname || username || '社区成员';
  const name = element('strong', '', compact ? shorten(displayName, 8) : displayName);
  if (compact) name.title = displayName;
  const image = element('img', 'avatar');
  image.width = image.height = compact ? 20 : 26;
  image.alt = '';
  image.decoding = 'async';
  const fallback = presetAvatar(1);
  image.addEventListener('error', () => {
    if (image.getAttribute('src') !== fallback) image.src = fallback;
  });
  image.src = avatarSource(avatarUrl || fallback);
  if (Number.isSafeInteger(userId) && userId > 0) {
    const button = element('button', 'post-author-avatar');
    button.type = 'button';
    button.setAttribute('aria-label', '查看 ' + displayName + ' 的个人信息');
    button.setAttribute('aria-haspopup', 'dialog');
    button.append(image);
    button.addEventListener('click', () => openMemberProfile(userId));
    author.append(button);
  } else {
    author.append(image);
  }
  author.append(name);
  return author;
}

function cancelAvatarLoad() {
  avatarLoadVersion++;
  avatarLoading = false;
}

function clearAvatarPreview() {
  if (avatarPreviewUrl) URL.revokeObjectURL(avatarPreviewUrl);
  avatarPreviewUrl = '';
  avatarBlob = null;
}

function renderAvatarDraft() {
  const choice = avatarChoice ?? (avatarBlob ? null : user.avatarChoice);
  const url = avatarPreviewUrl || (avatarChoice ? presetAvatar(avatarChoice) : user.avatarUrl || presetAvatar(1));
  showAvatar('profile-avatar', url);
  $('avatar-options').querySelectorAll('button').forEach((button, index) => {
    button.setAttribute('aria-pressed', String(choice === index + 1));
  });
}

function updatePasswordField() {
  const renamed = $('account-username').value.trim() !== user?.username;
  const field = $('account-password');
  $('account-password-field').hidden = !renamed;
  field.disabled = !renamed;
  field.required = renamed;
  if (!renamed) field.value = '';
}

function resetAccountForm() {
  cancelAvatarLoad();
  clearAvatarPreview();
  avatarChoice = null;
  $('account-form').reset();
  $('account-username').value = user.username;
  $('account-wechat').value = user.wechat || '';
  updatePasswordField();
  renderAvatarDraft();
  setError('account-error');
}

function squareAvatar(file) {
  return createImageBitmap(file).then(async (bitmap) => {
    try {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 256;
      const edge = Math.min(bitmap.width, bitmap.height);
      const context = canvas.getContext('2d');
      context.drawImage(bitmap, (bitmap.width - edge) / 2, (bitmap.height - edge) / 2, edge, edge, 0, 0, 256, 256);
      return await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
    } finally {
      bitmap.close();
    }
  });
}

function encodeAvatar(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener('load', () => resolve(reader.result.split(',')[1]));
    reader.addEventListener('error', () => reject(new Error('读取照片失败，请重新选择。')));
    reader.readAsDataURL(blob);
  });
}

avatarNames.forEach((name, index) => {
  const choice = index + 1;
  const option = element('button', 'avatar-option');
  option.type = 'button';
  option.title = name;
  option.setAttribute('aria-label', name + '头像');
  const image = element('img', 'avatar');
  image.src = presetAvatar(choice);
  image.width = image.height = 36;
  image.alt = '';
  option.append(image);
  option.addEventListener('click', () => {
    cancelAvatarLoad();
    clearAvatarPreview();
    $('avatar-file').value = '';
    avatarChoice = choice;
    setError('account-error');
    renderAvatarDraft();
  });
  $('avatar-options').append(option);
});

$('avatar-file').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = '';
  const revision = ++avatarLoadVersion;
  avatarLoading = true;
  setError('account-error');
  try {
    if (file.size > 20 * 1024 * 1024) throw new Error('照片需小于或等于 20 MB。');
    const blob = await squareAvatar(file).catch(() => null);
    if (!blob) throw new Error('无法打开这张照片，请选择 JPG、PNG 或 WebP 图片。');
    if (revision !== avatarLoadVersion || !user) return;
    clearAvatarPreview();
    avatarChoice = null;
    avatarBlob = blob;
    avatarPreviewUrl = URL.createObjectURL(blob);
    setError('account-error');
    renderAvatarDraft();
  } catch (error) {
    if (revision === avatarLoadVersion) setError('account-error', error.message);
  } finally {
    if (revision === avatarLoadVersion) avatarLoading = false;
  }
});

$('account-username').addEventListener('input', updatePasswordField);
bindForm('account-form', 'account-error', async (values) => {
  if (!user || $('logout').disabled) return;
  if (avatarLoading) throw new Error('正在处理照片，请稍后保存。');
  const memberId = user.id;
  const avatarFieldset = $('account-form').querySelector('fieldset');
  avatarFieldset.disabled = true;
  try {
    if (avatarBlob) values.avatar = { image: await encodeAvatar(avatarBlob) };
    else if (avatarChoice) values.avatar = { choice: avatarChoice };
    if (user?.id !== memberId || location.hash !== '#/profile') return;
    if (values.wechat.trim() === (user.wechat || '')) delete values.wechat;
    const result = await api('/api/profile', 'PATCH', values);
    if (user?.id !== memberId) return;
    updateUser(result.user);
    if (location.hash === '#/profile') resetAccountForm();
    notice('个人信息已保存');
  } finally {
    avatarFieldset.disabled = false;
  }
});

function bindLogout(id, relogin) {
  $(id).addEventListener('click', async () => {
    const controls = [$('logout'), $('reauth')];
    if (controls.some((control) => control.disabled) || $('account-form').querySelector('[type="submit"]').disabled) return;
    controls.forEach((control) => { control.disabled = true; });
    setError('account-error');
    try {
      await api('/api/auth/logout', 'POST', {});
      updateUser(null);
      if (location.hash === '#/profile') location.hash = '#/';
      afterAuth = null;
      if (relogin) showAuth();
      else {
        $('open-auth').focus();
        notice('已退出登录');
      }
    } catch (error) {
      setError('account-error', error.message);
    } finally {
      controls.forEach((control) => { control.disabled = false; });
    }
  });
}
bindLogout('logout', false);
bindLogout('reauth', true);

function isCompletedDemand(post) {
  return post.role === 'need' && Boolean(post.completedAt);
}

function renderPostResult(container, post) {
  container.replaceChildren();
  container.hidden = true;
  if (!isCompletedDemand(post) || typeof post.resultUrl !== 'string' || !/^https?:\/\//i.test(post.resultUrl)) return;

  let url;
  try {
    url = new URL(post.resultUrl);
  } catch {
    return;
  }
  if (url.username || url.password || !url.hostname) return;

  const address = element('span', 'post-result-address', post.resultUrl);
  const open = element('a', 'post-result-open', '打开');
  open.href = url.href;
  open.target = '_blank';
  open.rel = 'noopener noreferrer';
  open.setAttribute('aria-label', '打开 ' + url.hostname + '（新标签页）');
  container.append(address, open);
  container.hidden = false;
}

function addPost(post, showResult = false) {
  const card = element('article', 'post');
  card.dataset.postId = post.id;
  const top = element('div', 'post-top');
  const title = element('div', 'post-title');
  const content = element('p', 'post-summary');
  title.append(content, element('span', 'post-completed', '已完成'));
  const meta = element('div', 'post-meta');
  const time = element('time', '', formatDate(post.createdAt, cardTime));
  time.dateTime = post.createdAt;
  time.title = formatDate(post.createdAt);
  meta.append(element('span', 'chip'), postAuthor(post, true), time);
  const detail = element('button', 'post-open', '点击查看');
  detail.type = 'button';
  detail.setAttribute('aria-haspopup', 'dialog');
  detail.addEventListener('click', () => showPostDetail(post));
  top.append(title, detail);
  card.append(top, meta);
  if (showResult) card.append(element('div', 'post-result'));
  updatePostCard(card, post);
  return card;
}

function updatePostCard(card, post) {
  card.dataset.category = post.category;
  const summary = shorten(post.content.replace(/\s+/gu, ' ').trim(), 20);
  card.querySelector('.post-summary').textContent = summary;
  card.querySelector('.chip').textContent = post.category;
  card.querySelector('.post-open')?.setAttribute('aria-label', '点击查看：' + summary);
  card.querySelector('.post-completed').hidden = !isCompletedDemand(post);
  const result = card.querySelector('.post-result');
  if (result) renderPostResult(result, post);
}

function requestPublicPosts(role) {
  const pending = publicPostRequests.get(role);
  if (pending) return pending;
  const request = api('/api/posts?role=' + role).finally(() => {
    if (publicPostRequests.get(role) === request) publicPostRequests.delete(role);
  });
  publicPostRequests.set(role, request);
  return request;
}

async function loadPosts(role, version, onHome, completedOnly = false) {
  const list = $(onHome ? 'home-posts' : 'market-posts');
  const empty = $(onHome ? 'home-empty' : 'market-empty');
  const viewAll = onHome ? $('home-view-all') : null;
  const scrollRegion = onHome ? $('home-demand-scroll') : null;
  list.replaceChildren();
  empty.hidden = false;
  empty.textContent = '正在读取列表';
  if (onHome) {
    viewAll.hidden = true;
    scrollRegion.hidden = true;
  } else $('market-count').textContent = '';
  try {
    const { posts } = await requestPublicPosts(role);
    if (version !== routeVersion) return;
    const visiblePosts = posts.filter((post) => isCompletedDemand(post) === completedOnly);
    list.replaceChildren(...visiblePosts.map((post) => addPost(post, completedOnly)));
    empty.hidden = visiblePosts.length > 0;
    if (!empty.hidden) empty.textContent = completedOnly ? '暂时还没有已完成的需求。' : market[role].empty;
    if (onHome) {
      viewAll.hidden = !visiblePosts.length;
      scrollRegion.hidden = !visiblePosts.length;
      scrollRegion.scrollTop = 0;
    } else $('market-count').textContent = '共 ' + visiblePosts.length + ' 条';
  } catch (error) {
    if (version === routeVersion) empty.textContent = error.message;
  }
}

async function loadOwnedPosts(role, version, onProfile = false) {
  const list = $(onProfile ? 'profile-history-posts' : 'market-posts');
  const status = $(onProfile ? 'profile-history-status' : 'market-empty');
  const count = $(onProfile ? 'profile-history-count' : 'market-count');
  list.replaceChildren();
  status.hidden = false;
  count.textContent = '';
  if (!user) {
    status.textContent = '请登录后查看你的发布记录。';
    return;
  }
  status.textContent = '正在读取发布记录';

  try {
    const { posts } = await api('/api/posts/mine?role=' + role);
    if (version !== routeVersion) return;
    list.replaceChildren(...posts.map((post) => {
      const card = addPost(post);
      const identity = card.querySelector('.post-author');
      if (post.active === false) identity.replaceWith(element('span', 'profile-post-status', '已隐藏'));
      else identity.remove();
      return card;
    }));
    status.textContent = role === 'give' ? '你还没有入驻服务。' : '你还没有发布需求或愿望。';
    status.hidden = posts.length > 0;
    if (posts.length) count.textContent = '共 ' + posts.length + ' 条';
  } catch (error) {
    if (version === routeVersion) status.textContent = error.message;
  }
}

$('market-login').addEventListener('click', () => {
  requireUser(() => {
    if (marketRoutePattern.exec(location.hash)?.[2]) $('market-post-scroll').focus({ preventScroll: true });
  });
});

function route() {
  const version = ++routeVersion;
  const path = location.hash;
  const marketRoute = marketRoutePattern.exec(path);
  const completedOnly = path === completedDemandRoute;
  const role = completedOnly ? 'need' : marketRoute?.[1];
  const mineOnly = Boolean(marketRoute?.[2]);
  const isMarket = Boolean(role);
  const isProfile = path === '#/profile' && Boolean(user);
  let view = 'home';
  if (isProfile) view = 'profile';
  else if (isMarket) view = 'market';
  else if (path === '#/luck') view = 'activity';
  else if (path === '#/luck/rules') view = 'rules';
  if (!isProfile && !$('view-profile').hidden) {
    cancelAvatarLoad();
    clearAvatarPreview();
    $('profile-avatar').removeAttribute('src');
    $('account-form').reset();
    $('profile-history-posts').replaceChildren();
  }
  for (const name of viewNames) $('view-' + name).hidden = view !== name;
  const account = $('open-account');
  const firstIdentityPart = $('member-name');
  if (account.firstElementChild !== firstIdentityPart) account.prepend(firstIdentityPart);
  if (isProfile) account.setAttribute('aria-current', 'page');
  else account.removeAttribute('aria-current');
  const activeNav = isMarket ? role : view === 'rules' ? 'activity' : view;
  document.querySelectorAll('[data-nav]').forEach((link) => {
    if (link.dataset.nav === activeNav) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  if (isProfile) {
    resetAccountForm();
    $('account-title').focus({ preventScroll: true });
    return loadOwnedPosts('need', version, true);
  }
  if (isMarket) {
    const labels = market[role];
    $('market-title').textContent = labels.title;
    $('market-description').textContent = labels.description;
    let listTitle = labels.latest;
    if (completedOnly) listTitle = '已完成需求';
    if (mineOnly) listTitle = labels.mine;
    $('market-list-title').textContent = listTitle;
    const listSwitch = $('market-list-switch');
    listSwitch.hidden = role !== 'need';
    listSwitch.href = completedOnly ? '#/m/need' : completedDemandRoute;
    listSwitch.textContent = completedOnly ? labels.latest : '已完成需求';
    $('market-publish').textContent = labels.publish;
    const mineLink = $('market-mine');
    const marketPath = '#/m/' + role;
    mineLink.href = mineOnly ? marketPath : marketPath + '/mine';
    mineLink.textContent = mineOnly ? labels.latest : labels.mine;
    $('market-login').hidden = !mineOnly || Boolean(user);
    const scrollRegion = $('market-post-scroll');
    scrollRegion.setAttribute('aria-label', listTitle);
    scrollRegion.scrollTop = 0;
    $('market-publish').onclick = () => showPublish(role);
    if (mineOnly) return loadOwnedPosts(role, version);
    return loadPosts(role, version, false, completedOnly);
  }
  if (view === 'home') return loadPosts('need', version, true);
  if (view === 'rules') {
    $('rules-title').focus({ preventScroll: true });
    return;
  }
  return Promise.all([syncActivity(), syncCurrentWish()]);
}

window.addEventListener('hashchange', () => {
  window.scrollTo(0, 0);
  void route();
});

function showPublish(role) {
  if (!requireUser(() => showPublish(role))) return;
  publishRole = role;
  $('publish-form').reset();
  $('publish-title').textContent = market[role].publish;
  $('publish-category').replaceChildren(...market[role].categories.map((category) => new Option(category, category)));
  setError('publish-error');
  openDialog('publish-dialog');
}

bindForm('publish-form', 'publish-error', async (values) => {
  values.role = publishRole;
  await api('/api/posts', 'POST', values);
  publicPostRequests.delete(values.role);
  $('publish-dialog').close();
  notice(publishRole === 'give' ? '服务已入驻' : '已发布');
  const target = '#/m/' + publishRole;
  if (location.hash === target || location.hash === target + '/mine') await route();
  else location.hash = target;
});

function updatePostCommentVisibility() {
  const loggedIn = Boolean(user);
  $('post-comment-form').hidden = !loggedIn;
  $('post-comment-login').hidden = loggedIn;
}

function renderPostComments(comments = []) {
  const list = $('post-comments-list');
  list.replaceChildren(...comments.map((comment) => {
    const item = element('article', 'post-comment');
    item.setAttribute('role', 'listitem');
    const meta = element('div', 'post-comment-meta');
    meta.append(postAuthor(comment), element('time', '', formatDate(comment.createdAt)));
    item.append(meta, element('p', '', comment.content));
    return item;
  }));
  $('post-comments-empty').hidden = comments.length > 0;
  $('post-comments-count').textContent = comments.length ? comments.length + ' 条' : '';
}

function populatePostEditCategories(post) {
  const select = $('post-edit-category');
  const categories = post.isWish ? ['许愿池'] : [...new Set([...market[post.role].categories, post.category])];
  select.replaceChildren(...categories.map((category) => new Option(category, category)));
  select.value = post.category;
  select.disabled = Boolean(post.isWish);
}

function renderPostQueue(queue) {
  $('post-queue').hidden = !queue;
  const roster = $('post-queue-members');
  const members = queue?.members ?? [];
  roster.hidden = !members.length;
  roster.replaceChildren(...members.map((member) => {
    const item = element('li', '');
    item.append(postAuthor(member, true));
    return item;
  }));
  if (!queue) return;

  const joined = queue.position > 0;
  const count = '当前排队人数：' + queue.count + ' 人';
  $('post-queue-status').textContent = joined ? count + ' · 你排第 ' + queue.position + ' 位' : count;
  const button = $('post-queue-toggle');
  button.textContent = joined ? '退出队列' : '加入实现愿望队列';
  button.classList.toggle('button-primary', !joined);
  button.classList.toggle('button-secondary', joined);
}

function postKind(post) {
  if (post.isWish) return '愿望';
  return post.role === 'give' ? '服务' : '需求';
}

function renderPostDetail(post, comments, queue) {
  detailPost = { ...post, comments, queue };
  $('post-detail-status').hidden = true;
  $('post-detail-content').hidden = false;
  $('post-detail-title').textContent = postKind(post) + '详情';
  const kind = postKind(post);
  $('post-edit-toggle').textContent = '编辑' + kind;
  $('post-delete').textContent = '删除' + kind;
  const author = user?.avatarUrl && user.id === post.userId ? { ...post, avatarUrl: user.avatarUrl } : post;
  const meta = $('post-detail-meta');
  meta.replaceChildren(
    postAuthor(author),
    element('time', '', formatDate(post.createdAt)),
    element('span', 'chip', post.category),
  );
  if (isCompletedDemand(post)) meta.append(element('span', 'post-completed', '已完成'));
  if (post.active === false) meta.append(element('span', 'profile-post-status', '已隐藏'));
  $('post-detail-body').textContent = post.content;
  renderPostResult($('post-detail-result'), post);
  $('post-edit-toggle').hidden = !post.canEdit;
  $('post-delete').hidden = !post.canEdit;
  $('post-owner-actions').hidden = !post.canEdit;
  $('post-edit-form').hidden = true;
  $('post-edit-content').value = post.content || '';
  $('post-edit-content').maxLength = post.isWish ? 200 : 1200;
  populatePostEditCategories(post);
  renderPostQueue(queue);
  $('post-comments').hidden = post.active === false;
  renderPostComments(comments);
  updatePostCommentVisibility();
}

async function showPostDetail(post) {
  detailPost = { id: post.id, role: post.role, canEdit: false };
  const version = ++detailVersion;
  $('post-detail-title').textContent = postKind(post) + '详情';
  $('post-detail-status').hidden = false;
  $('post-detail-status').textContent = '正在读取详情';
  $('post-detail-content').hidden = true;
  $('post-edit-form').hidden = true;
  $('post-queue').hidden = true;
  $('post-queue-toggle').disabled = false;
  $('post-delete').disabled = false;
  setError('post-edit-error');
  setError('post-delete-error');
  setError('post-queue-error');
  setError('post-comment-error');
  $('post-comment-form').reset();
  openDialog('post-dialog');
  $('post-dialog').scrollTop = 0;
  $('post-detail-title').focus({ preventScroll: true });
  try {
    const result = await api('/api/posts/' + post.id);
    if (version !== detailVersion || !$('post-dialog').open) return;
    renderPostDetail(result.post, result.comments, result.queue);
  } catch (error) {
    if (version === detailVersion) $('post-detail-status').textContent = error.message;
  }
}

$('post-edit-toggle').addEventListener('click', () => {
  if (!detailPost?.canEdit) return;
  $('post-edit-content').value = detailPost.content;
  $('post-edit-category').value = detailPost.category;
  $('post-edit-form').hidden = false;
  $('post-edit-toggle').hidden = true;
  $('post-edit-content').focus();
});
$('post-edit-cancel').addEventListener('click', () => {
  $('post-edit-form').hidden = true;
  $('post-edit-toggle').hidden = !detailPost?.canEdit;
  setError('post-edit-error');
  $('post-edit-toggle').focus();
});

$('post-delete').addEventListener('click', async () => {
  const post = detailPost;
  const button = $('post-delete');
  if (!post?.canEdit || button.disabled) return;
  const kind = postKind(post);
  const effect = post.isWish ? '愿望会从列表中移除，愿望队列也会清除。' : kind + '和相关留言、私信都会删除。';
  if (!window.confirm('确定删除这条' + kind + '吗？' + effect)) return;

  const ownerId = user?.id;
  const version = detailVersion;
  button.disabled = true;
  setError('post-delete-error');
  try {
    await api('/api/posts/' + post.id, 'DELETE', {});
    publicPostRequests.delete(post.role);
    if (ownerId !== user?.id) return;
    if (post.isWish) {
      wishReadVersion++;
      if (currentWish?.postId === post.id) showCurrentWish(null);
    }
    if (version === detailVersion && $('post-dialog').open) $('post-dialog').close();
    notice(kind + '已删除');
    if (location.hash === '#/profile') void loadOwnedPosts('need', routeVersion, true);
    else {
      const scroll = $('market-post-scroll');
      const scrollTop = scroll.scrollTop;
      const refresh = route();
      const refreshVersion = routeVersion;
      void Promise.resolve(refresh).then(() => {
        if (refreshVersion === routeVersion) scroll.scrollTop = scrollTop;
      });
    }
  } catch (error) {
    if (version === detailVersion && $('post-dialog').open) setError('post-delete-error', error.message);
  } finally {
    if (version === detailVersion) button.disabled = false;
  }
});

bindForm('post-edit-form', 'post-edit-error', async (values) => {
  if (!detailPost?.canEdit) throw new Error('没有编辑权限。');
  const version = detailVersion;
  const id = detailPost.id;
  try {
    const { post } = await api('/api/posts/' + id, 'PATCH', values);
    publicPostRequests.delete(post.role);
    if (post.isWish && currentWish?.postId === post.id) {
      wishReadVersion++;
      showCurrentWish({ ...currentWish, content: post.content });
    }
    document.querySelectorAll('.post[data-post-id="' + id + '"]').forEach((card) => updatePostCard(card, post));
    if (version !== detailVersion || !$('post-dialog').open) return;
    renderPostDetail(post, detailPost.comments, detailPost.queue);
    $('post-edit-toggle').focus();
    notice(postKind(post) + '已更新');
  } catch (error) {
    if (version === detailVersion && $('post-dialog').open) setError('post-edit-error', error.message);
  }
});

$('post-queue-toggle').addEventListener('click', async () => {
  const post = detailPost;
  const button = $('post-queue-toggle');
  if (!post?.queue || button.disabled || !requireUser(() => showPostDetail(post))) return;
  const version = detailVersion;
  const joined = !(post.queue.position > 0);
  button.disabled = true;
  setError('post-queue-error');
  try {
    const { queue } = await api('/api/posts/' + post.id + '/queue', 'POST', { joined });
    if (version !== detailVersion || !$('post-dialog').open) return;
    detailPost.queue = queue;
    renderPostQueue(queue);
  } catch (error) {
    if (version === detailVersion && $('post-dialog').open) setError('post-queue-error', error.message);
  } finally {
    if (version === detailVersion) button.disabled = false;
  }
});

$('post-comment-login').addEventListener('click', () => {
  const post = detailPost;
  if (post) requireUser(() => showPostDetail(post));
});
bindForm('post-comment-form', 'post-comment-error', async (values) => {
  const post = detailPost;
  if (!post || !requireUser(() => showPostDetail(post))) return;
  const version = detailVersion;
  try {
    const { comment } = await api('/api/posts/' + post.id + '/comments', 'POST', values);
    if (version !== detailVersion || !$('post-dialog').open) return;
    if (!detailPost.comments.some((existing) => existing.id === comment.id)) {
      detailPost.comments.push(comment);
      renderPostComments(detailPost.comments);
    }
    $('post-comment-form').reset();
    notice('留言已发布');
  } catch (error) {
    if (version === detailVersion && $('post-dialog').open) setError('post-comment-error', error.message);
  }
});

function renderCountdown() {
  const deadline = activity?.drawAt ? new Date(activity.drawAt).getTime() : NaN;
  const totalSeconds = Math.ceil((deadline - Date.now()) / 1000);
  const countdown = $('countdown');
  if (!Number.isFinite(totalSeconds)) {
    countdown.textContent = '';
    return;
  }
  if (totalSeconds <= 0) {
    countdown.textContent = '已到开奖时间';
    return;
  }
  const days = Math.floor(totalSeconds / 86400);
  const hours = Math.floor(totalSeconds / 3600) % 24;
  const minutes = Math.floor(totalSeconds / 60) % 60;
  const seconds = totalSeconds % 60;
  countdown.textContent = `距开奖 ${days} 天 ${hours} 小时 ${minutes} 分 ${seconds} 秒`;
}

async function syncActivity() {
  if (refreshingActivity) return;
  refreshingActivity = true;
  const previousNumber = activity?.number;
  try {
    activity = await api('/api/activity');
    activitySyncFailed = false;
  } catch {
    activitySyncFailed = true;
  } finally {
    refreshingActivity = false;
  }
  const date = formatDate(activity?.drawAt);
  document.querySelectorAll('[data-period]').forEach((node) => {
    node.textContent = activity ? '第 ' + activity.number + ' 期' : '暂未获取活动期数';
  });
  document.querySelectorAll('[data-draw-date]').forEach((node) => {
    if (activitySyncFailed) node.textContent = '活动信息暂未更新';
    else node.textContent = date ? '预计开奖 ' + date + '（北京时间）' : '开奖时间待公布';
  });
  renderCountdown();
  if (previousNumber !== undefined && previousNumber !== activity?.number) {
    wishReadVersion++;
    if (currentWish && currentWish.activityNumber !== activity.number) showCurrentWish(null);
    void syncCurrentWish();
  }
}

function updateWishControls() {
  $('wish-content').readOnly = wishBusy || Boolean(currentWish);
  $('wish-submit').disabled = wishBusy || Boolean(currentWish);
  $('wish-clear').disabled = wishBusy || !currentWish;
}

function showCurrentWish(wish) {
  if (wish || currentWish) $('wish-content').value = wish?.content || '';
  currentWish = wish;
  $('wish-status').textContent = wish
    ? '本期愿望已提交，清除后可以重新提交。'
    : '每人每期可提交一个愿望。';
  updateWishControls();
}

async function syncCurrentWish() {
  if (!user || wishBusy || location.hash !== '#/luck' || wishRefresh === wishReadVersion) return;
  const version = ++wishReadVersion;
  wishRefresh = version;
  try {
    const { wish } = await api('/api/wishes/current');
    if (version === wishReadVersion) showCurrentWish(wish);
  } catch (error) {
    if (version === wishReadVersion && $('wish-error').hidden) setError('wish-error', error.message);
  } finally {
    if (wishRefresh === version) wishRefresh = null;
  }
}

async function changeWish(path, values, onSuccess) {
  const userId = user?.id;
  const version = ++wishReadVersion;
  let saved = false;
  wishBusy = true;
  updateWishControls();
  setError('wish-error');
  try {
    const { wish } = await api(path, 'POST', values);
    publicPostRequests.delete('need');
    saved = true;
    if (userId === user?.id) {
      if (version === wishReadVersion) showCurrentWish(wish);
      onSuccess();
    }
    if (!$('view-home').hidden || marketRoutePattern.exec(location.hash)?.[1] === 'need') void route();
  } catch (error) {
    if (userId === user?.id) setError('wish-error', error.message);
  } finally {
    wishBusy = false;
    updateWishControls();
    if (!saved || version !== wishReadVersion) void syncCurrentWish();
  }
}

$('wish-form').addEventListener('submit', (event) => {
  event.preventDefault();
  if (wishBusy || currentWish) return;
  if (!requireUser(() => $('wish-content').focus())) return;
  const content = $('wish-content').value;
  void changeWish('/api/wishes', { content }, () => {
    if (location.hash === '#/luck') window.playWishLaunch?.($('wish-submit'));
    notice('愿望已提交，已添加到需求市场');
  });
});

$('wish-clear').addEventListener('click', () => {
  if (wishBusy || !currentWish) return;
  void changeWish('/api/wishes/clear', { postId: currentWish.postId }, () => {
    if (location.hash === '#/luck') $('wish-content').focus();
    notice('本期愿望已清除，可以重新提交');
  });
});

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
$('home-hero').addEventListener('click', (event) => {
  if (reducedMotion.matches || !event.detail) return;
  const { left, top, width, height } = event.currentTarget.getBoundingClientRect();
  const x = event.clientX - left;
  const y = event.clientY - top;
  const radius = Math.hypot(Math.max(x, width - x), Math.max(y, height - y));
  const wave = element('span', 'water-splash');
  wave.style.setProperty('--wave-x', x + 'px');
  wave.style.setProperty('--wave-y', y + 'px');
  wave.style.setProperty('--wave-size', 2 * radius + 'px');
  wave.addEventListener('animationend', () => wave.remove(), { once: true });
  wave.addEventListener('animationcancel', () => wave.remove(), { once: true });
  const layer = $('water-splashes');
  if (layer.childElementCount >= 8) layer.firstElementChild.remove();
  layer.append(wave);
});

let lastResumeRefresh = -Infinity;
function refreshOnResume() {
  const now = performance.now();
  if (document.hidden || now - lastResumeRefresh < 750) return;
  lastResumeRefresh = now;
  void syncUser();
  void syncCurrentWish();
  void refreshInbox();
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) void syncActivity();
  refreshOnResume();
});
window.addEventListener('focus', refreshOnResume);
setInterval(() => {
  if (!document.hidden) void refreshInbox();
}, 30000);
setInterval(() => {
  if (!document.hidden && location.hash === '#/luck') renderCountdown();
}, 1000);

void syncUser(true);
void route();
void syncActivity();
