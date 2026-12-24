'use strict';

const get = (id) => document.getElementById(id);
const authForm = get('auth-form');
const activityForm = get('activity-form');
const search = get('search');
const filter = get('status-filter');
const memberDialog = get('member-dialog');
const officialForm = get('official-form');
const officialRecipient = get('official-recipient');
const officialThread = get('official-thread');
const state = { setup: false, view: 'need-posts', records: null, request: 0, pending: new Set() };
const official = { members: [], byUser: {}, threadRequest: 0, countRequest: null, sendRequest: null, loading: false };
const basePath = typeof window.WISH_POOL_BASE_PATH === 'string'
  ? window.WISH_POOL_BASE_PATH.replace(/\/+$/, '')
  : '';
const defaultAvatar = basePath + '/avatars/1.png';
let supportCountRequest = null;
let memberRequest = 0;

const views = {
  'need-users': ['需求方', '查看和管理发布需求的社区成员。', 'users', 'need'],
  'give-users': ['服务方', '查看和管理技术与服务入驻成员。', 'users', 'give'],
  'member-users': ['未分类用户', '查看和管理尚未发布需求或服务的社区成员。', 'users', 'member'],
  'support-messages': ['用户消息', '查看用户通过「忘记密码，联系客服」提交的留言。', 'support-messages'],
  'official-inbox': ['官方消息', '给用户发送系统通知，或查看和回复会话。'],
  'need-posts': ['需求列表', '查看成员发布的需求，管理前台展示状态。', 'posts', 'need'],
  'give-posts': ['服务入驻', '查看入驻的技能和服务，管理前台展示状态。', 'posts', 'give'],
  'post-history': ['发布记录', '查看需求、许愿池愿望和入驻服务的发布及删除记录。', 'post-history'],
  activity: ['活动期数', '保存后，许愿池首页与活动页会显示当前期数。'],
  wishes: ['活动愿望', '查看社区成员提交的愿望和所属活动期数。', 'wishes']
};
const headers = {
  users: ['用户', '发布数', '注册时间', '状态', '操作'],
  posts: ['发布人', '内容', '分类', '发布时间', '状态', '操作'],
  'post-history': ['操作', '内容', '分类', '发布人', '操作人', '时间'],
  'support-messages': ['微信号', '留言内容', '联系方式', '提交时间'],
  wishes: ['提交人', '愿望内容', '所属期数', '提交时间']
};
const widths = {
  users: ['w-owner', '', '', '', 'w-action'],
  posts: ['w-owner', 'w-content', '', '', '', 'w-action'],
  'post-history': ['w-history-action', 'w-content', '', '', '', 'w-history-date'],
  'support-messages': ['w-owner', 'w-content', '', ''],
  wishes: ['w-owner', 'w-content', '', '']
};
const clock = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
});

function notice(id, message, kind = '') {
  const element = get(id);
  element.textContent = message;
  element.className = kind ? 'notice ' + kind : 'notice';
  element.hidden = !message;
}

async function api(path, method = 'GET', data) {
  const endpoint = basePath + path;
  const options = { method, credentials: 'same-origin', cache: 'no-store' };
  if (data !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch(endpoint, options);
  } catch {
    throw new Error('无法连接到服务，请稍后重试。');
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(new Error(payload.error || '操作失败，请稍后重试。'), { status: response.status });
  }
  return payload;
}

function setBadge(prefix, count, label) {
  const badge = get(prefix + '-count');
  const button = get(prefix + '-nav');
  const visible = Number.isSafeInteger(count) && count > 0;
  badge.hidden = !visible;
  badge.textContent = visible ? String(count) : '';
  if (visible) button.setAttribute('aria-label', label);
  else button.removeAttribute('aria-label');
}

function setSupportCount(count) {
  setBadge('support', count, '用户消息，' + count + ' 条');
}

async function refreshSupportCount() {
  if (document.hidden || get('dashboard').hidden || supportCountRequest) return;
  const request = {};
  supportCountRequest = request;
  try {
    const { count } = await api('/api/admin/support-count');
    if (supportCountRequest === request) setSupportCount(count);
  } catch (error) {
    if (supportCountRequest !== request) return;
    if (error.status === 401 || error.status === 403) adminError(error);
    else setSupportCount(0);
  } finally {
    if (supportCountRequest === request) supportCountRequest = null;
  }
}

function setOfficialCounts({ unreadCount, byUser }) {
  official.byUser = byUser || {};
  setBadge('official', unreadCount, '官方消息，' + unreadCount + ' 条未读');
  for (const option of officialRecipient.options) {
    if (!option.value) continue;
    const count = official.byUser[option.value];
    option.textContent = option.dataset.label + (count ? ' · ' + count + ' 条未读' : '');
  }
}

async function refreshOfficialCount() {
  if (document.hidden || get('dashboard').hidden || official.countRequest) return;
  const request = {};
  official.countRequest = request;
  try {
    const counts = await api('/api/admin/inbox/count');
    if (official.countRequest === request) setOfficialCounts(counts);
  } catch (error) {
    if (official.countRequest === request && (error.status === 401 || error.status === 403)) adminError(error);
  } finally {
    if (official.countRequest === request) official.countRequest = null;
  }
}

function refreshMessageCounts() {
  void refreshSupportCount();
  void refreshOfficialCount();
}

function showGuest({ setupRequired }) {
  state.request += 1;
  if (memberDialog.open) memberDialog.close();
  supportCountRequest = null;
  setSupportCount(0);
  official.members = [];
  official.countRequest = null;
  official.sendRequest = null;
  official.loading = false;
  officialRecipient.length = 1;
  officialRecipient.value = '';
  officialThread.replaceChildren();
  officialForm.reset();
  setOfficialCounts({ unreadCount: 0 });
  state.setup = setupRequired;
  state.records = null;
  get('rows').replaceChildren();
  get('dashboard').hidden = true;
  get('guest').hidden = false;
  get('auth-retry').hidden = true;
  notice('auth-status', '');
  authForm.reset();
  authForm.hidden = false;
  const passwordInput = authForm.elements.password;
  get('auth-title').textContent = state.setup ? '创建管理员' : '后台登录';
  get('auth-intro').textContent = state.setup ? '首次使用请设置管理员账号和至少 8 位密码。' : '请使用管理员账号和密码登录。';
  get('auth-submit').textContent = state.setup ? '创建并登录' : '登录后台';
  passwordInput.autocomplete = state.setup ? 'new-password' : 'current-password';
  passwordInput.minLength = state.setup ? 8 : 1;
  authForm.elements.confirm.disabled = !state.setup;
  authForm.elements.confirm.required = state.setup;
  authForm.elements.confirm.minLength = state.setup ? 8 : 0;
  get('confirm-field').hidden = !state.setup;
}

function showDashboard(user) {
  get('account-name').textContent = user.nickname || user.username;
  get('account-name').title = user.username;
  get('account-avatar').replaceChildren(makeAvatar(user.avatarUrl));
  get('guest').hidden = true;
  get('dashboard').hidden = false;
  selectView('need-posts', true);
  refreshMessageCounts();
}

async function loadSession() {
  get('auth-retry').disabled = true;
  try {
    const session = await api('/api/admin/session');
    if (session.user?.role === 'admin') showDashboard(session.user);
    else showGuest(session);
  } catch (error) {
    get('auth-intro').textContent = '暂时无法检查登录状态。';
    notice('auth-status', error.message, 'error');
    get('auth-retry').hidden = false;
  } finally {
    get('auth-retry').disabled = false;
  }
}

function formattedDate(value) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const parts = Object.fromEntries(clock.formatToParts(date).map((part) => [part.type, part.value]));
  return parts.year + '-' + parts.month + '-' + parts.day + 'T' + parts.hour + ':' + parts.minute;
}

function displayDate(value) {
  return formattedDate(value).replace('T', ' ') || '—';
}

function applyActivity(activity) {
  activityForm.elements.number.value = activity.number;
  activityForm.elements.drawAt.value = formattedDate(activity.drawAt);
  get('preview-number').textContent = '第 ' + activity.number + ' 期';
  get('preview-draw').textContent = activity.drawAt ? displayDate(activity.drawAt) + ' 开奖' : '尚未设置开奖时间';
  get('activity-submit').disabled = false;
}

function statusLabel(entity, active) {
  if (entity === 'users') return active ? '启用' : '停用';
  return active ? '允许展示' : '已隐藏';
}

function canModerate(entity) {
  return entity === 'users' || entity === 'posts';
}

function statusPill(entity, active) {
  const pill = document.createElement('span');
  pill.className = active ? 'pill active' : 'pill';
  pill.textContent = statusLabel(entity, active);
  return pill;
}

function rowAction(entity, item) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = item.active ? 'button row-action danger' : 'button row-action';
  button.dataset.id = item.id;
  button.disabled = state.pending.has(entity + ':' + item.id);
  button.textContent = entity === 'users' ? (item.active ? '停用' : '启用') : (item.active ? '隐藏' : '显示');
  button.setAttribute('aria-label', button.textContent + ' ' + item.username + (entity === 'posts' ? ' 的发布' : ' 的账号'));
  return button;
}

function makeAvatar(url, size = 28, lazy = false) {
  const image = document.createElement('img');
  image.className = 'identity-avatar';
  image.width = size;
  image.height = size;
  image.alt = '';
  if (lazy) image.loading = 'lazy';
  if (url && url !== defaultAvatar) {
    image.addEventListener('error', () => { image.src = defaultAvatar; }, { once: true });
  }
  image.src = url || defaultAvatar;
  return image;
}

function recordIdentity(item, entity) {
  const memberId = entity === 'users' ? item.id : item.userId;
  const displayName = item.nickname || item.username;
  const clickable = Number.isSafeInteger(memberId) && memberId > 0;
  const identity = document.createElement(clickable ? 'button' : 'span');
  identity.className = 'record-identity';
  if (clickable) {
    identity.type = 'button';
    identity.setAttribute('aria-haspopup', 'dialog');
    identity.setAttribute('aria-label', '查看 ' + displayName + ' 的用户信息');
    identity.addEventListener('click', () => openMemberProfile(memberId));
  }
  const name = document.createElement('span');
  name.textContent = displayName;
  if (displayName !== item.username) {
    identity.title = item.username;
    if (entity === 'users') {
      const account = document.createElement('small');
      account.className = 'record-account';
      account.textContent = item.username;
      name.append(account);
    }
  }
  identity.append(makeAvatar(item.avatarUrl, 28, true), name);
  return identity;
}

async function openMemberProfile(id) {
  const request = ++memberRequest;
  const details = get('member-details');
  details.hidden = true;
  notice('member-status', '正在读取用户信息…');
  memberDialog.showModal();
  try {
    const { user } = await api('/api/admin/users/' + id);
    if (request !== memberRequest || !memberDialog.open) return;
    get('member-avatar').replaceChildren(makeAvatar(user.avatarUrl, 48));
    const displayName = user.nickname || user.username;
    get('member-display-name').textContent = displayName;
    const account = get('member-username');
    account.hidden = displayName === user.username;
    account.textContent = account.hidden ? '' : user.username;
    get('member-created').textContent = displayDate(user.createdAt);
    get('member-phone').textContent = user.phone || '';
    get('member-phone').hidden = get('member-phone-label').hidden = !user.phone;
    get('member-post-count').textContent = user.postCount;
    get('member-active').replaceChildren(statusPill('users', user.active));
    notice('member-status', '');
    details.hidden = false;
  } catch (error) {
    if (request !== memberRequest || !memberDialog.open) return;
    if (error.status === 401 || error.status === 403) adminError(error);
    else notice('member-status', error.message, 'error');
  }
}

function addCell(row, value, label, cssClass) {
  const cell = row.insertCell();
  cell.setAttribute('role', 'cell');
  cell.dataset.label = label;
  if (cssClass) cell.className = cssClass;
  if (value instanceof HTMLElement) {
    cell.append(value);
  } else {
    const text = document.createElement('span');
    text.textContent = value;
    cell.append(text);
  }
}

function historyCategory(item) {
  if (item.role === 'need' && item.category === '许愿池') return '许愿池愿望';
  const type = item.role === 'give' ? '服务' : '需求';
  return item.category ? type + ' · ' + item.category : type;
}

const historyAction = { publish: '发布', delete: '删除' };

function addHistoryCells(row, item, labels) {
  const action = document.createElement('span');
  action.className = item.action === 'delete' ? 'pill deleted' : 'pill active';
  action.textContent = historyAction[item.action] || '—';
  addCell(row, action, labels[0]);
  const content = document.createElement('div');
  content.textContent = item.content;
  const postNumber = document.createElement('small');
  postNumber.className = 'record-account';
  postNumber.textContent = '#' + item.postId;
  content.append(postNumber);
  addCell(row, content, labels[1], 'content-cell');
  addCell(row, historyCategory(item), labels[2]);
  for (const [index, person] of [[3, 'owner'], [4, 'actor']]) {
    const username = item[person + 'Username'];
    const identity = username ? recordIdentity({
      username, avatarUrl: item[person + 'AvatarUrl'],
      userId: person === 'owner' || item.actorId === item.ownerId ? item.ownerId : null
    }, 'post-history') : '—';
    addCell(row, identity, labels[index]);
  }
  addCell(row, displayDate(item.createdAt), labels[5]);
}

function renderRecords() {
  const entity = views[state.view][2];
  if (!state.records || !entity) return;
  const query = search.value.trim().toLowerCase();
  const status = filter.value;
  const useStatus = canModerate(entity) && status !== 'all';
  const isHistory = entity === 'post-history';
  const visible = state.records.filter((item) => {
    const fields = isHistory
      ? [item.content, '#' + item.postId, item.ownerUsername, item.actorUsername, historyCategory(item), historyAction[item.action]]
      : [item.username, item.nickname, item.content, item.contact, item.category, item.activityNumber];
    const indexed = fields.filter(Boolean).join('\n').toLowerCase();
    return (!useStatus || item.active === (status === 'active')) && indexed.includes(query);
  });
  const labels = headers[entity];
  get('count').textContent = query || useStatus ? '显示 ' + visible.length + ' / ' + state.records.length + ' 条' : '共 ' + state.records.length + ' 条';
  const emptyMessages = { 'support-messages': '暂时没有用户消息。', 'post-history': '暂时没有发布或删除记录。' };
  get('empty').textContent = state.records.length ? '没有符合条件的记录。' : (emptyMessages[entity] || '暂时没有记录。');
  get('empty').hidden = visible.length > 0;
  get('records').hidden = visible.length === 0;
  const rows = get('rows');
  rows.replaceChildren();
  for (const item of visible) {
    const row = rows.insertRow();
    row.setAttribute('role', 'row');
    if (isHistory) {
      addHistoryCells(row, item, labels);
      continue;
    }
    addCell(row, recordIdentity(item, entity), labels[0], 'primary-cell');
    if (entity === 'users') {
      addCell(row, item.postCount, labels[1]);
      addCell(row, displayDate(item.createdAt), labels[2]);
    } else if (entity === 'support-messages') {
      addCell(row, item.content, labels[1], 'content-cell');
      addCell(row, item.contact || '—', labels[2]);
      addCell(row, displayDate(item.createdAt), labels[3]);
    } else {
      addCell(row, item.content, labels[1], 'content-cell');
      addCell(row, entity === 'posts' ? (item.category || '未分类') : ('第 ' + item.activityNumber + ' 期'), labels[2]);
      addCell(row, displayDate(item.createdAt), labels[3]);
    }
    if (canModerate(entity)) {
      addCell(row, statusPill(entity, item.active), '状态');
      addCell(row, rowAction(entity, item), '操作');
    }
  }
}

function adminError(error) {
  if (error.status === 401 || error.status === 403) {
    showGuest({ setupRequired: false, user: null });
    notice('auth-status', '后台登录已失效，请重新登录。', 'error');
    return;
  }
  notice('page-status', error.message, 'error');
}

function selectedOfficialMember() {
  return official.members.find((member) => String(member.id) === officialRecipient.value);
}

function updateOfficialControls() {
  const busy = official.loading || Boolean(official.sendRequest);
  officialRecipient.disabled = busy || official.members.length === 0;
  get('official-refresh').disabled = busy;
  officialForm.elements.kind.disabled = busy;
  officialForm.elements.content.disabled = busy;
  get('official-send').disabled = busy;
}

function renderOfficialThread(messages, member) {
  const entries = [...messages].reverse().map((message) => {
    const item = document.createElement('li');
    item.className = message.sentByMe ? 'official-entry outbound' : 'official-entry';
    const header = document.createElement('header');
    const label = document.createElement('strong');
    label.textContent = message.sentByMe ? '渝AI社区' : (member.nickname || member.username);
    const time = document.createElement('time');
    time.dateTime = message.createdAt;
    time.textContent = displayDate(message.createdAt);
    const kind = document.createElement('span');
    kind.className = 'pill';
    kind.textContent = message.kind === 'system' ? '系统通知' : '会话消息';
    header.append(makeAvatar(message.sentByMe ? '../admin-logo.jpg' : member.avatarUrl, 23, true), label, kind, time);
    const content = document.createElement('p');
    content.textContent = message.content;
    item.append(header, content);
    return item;
  });
  officialThread.replaceChildren(...entries);
  officialThread.hidden = entries.length === 0;
  officialThread.scrollTop = officialThread.scrollHeight;
}

async function loadOfficialThread() {
  const request = ++official.threadRequest;
  const viewRequest = state.request;
  const current = () => request === official.threadRequest && viewRequest === state.request;
  const member = selectedOfficialMember();
  const empty = get('official-empty');
  empty.hidden = false;
  empty.textContent = member ? '正在加载消息…' : (official.members.length ? '请选择一位用户。' : '暂无注册用户。');
  officialThread.hidden = true;
  officialForm.hidden = !member?.active;
  if (!member) return;

  let messages;
  try {
    ({ messages } = await api('/api/admin/inbox?userId=' + member.id));
    if (!current()) return;
    renderOfficialThread(messages, member);
    empty.hidden = messages.length > 0;
    empty.textContent = member.active ? '暂无消息。' : '该账号已停用，暂无消息。';
  } catch (error) {
    if (current()) {
      empty.textContent = '消息加载失败。';
      adminError(error);
    }
    return;
  }

  const newestUnread = messages.find((message) => message.unread);
  if (newestUnread) {
    try {
      const counts = await api('/api/admin/inbox/read', 'POST', { userId: member.id, throughId: newestUnread.id });
      if (current()) {
        official.countRequest = null;
        setOfficialCounts(counts);
      }
    } catch (error) {
      if (current()) adminError(error);
    }
  }
}

async function loadOfficialMembers(request) {
  const selected = officialRecipient.value;
  const empty = get('official-empty');
  official.loading = true;
  officialForm.hidden = true;
  officialThread.hidden = true;
  empty.hidden = false;
  empty.textContent = '正在加载用户…';
  updateOfficialControls();
  try {
    const { users } = await api('/api/admin/users');
    if (request !== state.request) return;
    official.members = users;
    officialRecipient.length = 1;
    for (const member of users) {
      const name = member.nickname && member.nickname !== member.username
        ? member.nickname + '（' + member.username + '）'
        : member.username;
      const label = member.active ? name : name + ' · 已停用';
      const unread = official.byUser[String(member.id)];
      const option = new Option(label + (unread ? ' · ' + unread + ' 条未读' : ''), String(member.id));
      option.dataset.label = label;
      officialRecipient.add(option);
    }
    if (users.some((member) => String(member.id) === selected)) officialRecipient.value = selected;
    else officialForm.reset();
    await loadOfficialThread();
  } catch (error) {
    if (request !== state.request) return;
    empty.textContent = '用户加载失败。';
    adminError(error);
  } finally {
    if (request === state.request) {
      official.loading = false;
      updateOfficialControls();
    }
  }
}

async function loadView() {
  const request = ++state.request;
  notice('page-status', '');
  if (state.view === 'official-inbox') {
    void refreshOfficialCount();
    await loadOfficialMembers(request);
    return;
  }
  const [, , entity, role] = views[state.view];
  const inboxRequest = entity === 'support-messages' ? {} : null;
  if (inboxRequest) supportCountRequest = inboxRequest;
  if (entity) {
    state.records = null;
    get('records').hidden = true;
    get('count').textContent = '';
    get('empty').textContent = '正在加载…';
    get('empty').hidden = false;
  } else {
    get('activity-submit').disabled = true;
  }
  try {
    const endpoint = entity ? '/api/admin/' + entity + (role ? '?role=' + role : '') : '/api/activity';
    const payload = await api(endpoint);
    if (request !== state.request) return;
    if (entity) {
      const key = { 'support-messages': 'messages', 'post-history': 'events' }[entity] || entity;
      const records = payload[key];
      if (!Array.isArray(records)) throw new Error('暂时无法读取记录，请稍后重试。');
      if (inboxRequest && supportCountRequest === inboxRequest) setSupportCount(records.length);
      state.records = records;
      renderRecords();
    } else {
      applyActivity(payload);
    }
  } catch (error) {
    if (request !== state.request) return;
    if (entity) get('empty').textContent = '记录加载失败。';
    if (inboxRequest && supportCountRequest === inboxRequest) setSupportCount(0);
    adminError(error);
  } finally {
    if (inboxRequest && supportCountRequest === inboxRequest) supportCountRequest = null;
  }
}

function selectView(name, moveFocus = false) {
  state.view = name;
  const [title, description, entity] = views[name];
  get('page-title').textContent = title;
  get('page-description').textContent = description;
  for (const button of get('nav').querySelectorAll('[data-view]')) {
    if (button.dataset.view === name) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  get('list-panel').hidden = !entity;
  get('activity-panel').hidden = name !== 'activity';
  get('official-panel').hidden = name !== 'official-inbox';
  if (entity) {
    get('filter-label').hidden = !canModerate(entity);
    filter.options[1].textContent = statusLabel(entity, true);
    filter.options[2].textContent = statusLabel(entity, false);
    filter.value = 'all';
    search.value = '';
    const placeholders = {
      users: '搜索昵称或微信号',
      posts: '搜索发布人、分类或内容',
      'post-history': '搜索内容、编号、分类、账号或操作',
      'support-messages': '搜索微信号、联系方式或留言',
      wishes: '搜索提交人、愿望或期数'
    };
    search.placeholder = placeholders[entity];
    const columns = get('columns');
    columns.replaceChildren();
    headers[entity].forEach((label, index) => {
      const th = document.createElement('th');
      th.scope = 'col';
      th.setAttribute('role', 'columnheader');
      th.className = widths[entity][index];
      th.textContent = label;
      columns.append(th);
    });
  }
  if (moveFocus) get('page-title').focus();
  void loadView();
}

authForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const values = new FormData(authForm);
  const username = values.get('username').trim();
  const password = values.get('password');
  if (state.setup && password !== values.get('confirm')) {
    notice('auth-status', '两次输入的密码不一致。', 'error');
    return;
  }
  if (!username) {
    notice('auth-status', '请输入账号。', 'error');
    return;
  }
  get('auth-submit').disabled = true;
  notice('auth-status', '');
  try {
    const data = await api(state.setup ? '/api/admin/setup' : '/api/admin/login', 'POST', { username, password });
    if (data.user?.role !== 'admin') {
      notice('auth-status', '此账号没有后台管理权限。', 'error');
      return;
    }
    authForm.reset();
    showDashboard(data.user);
  } catch (error) {
    notice('auth-status', error.message.replaceAll('微信名', '账号'), 'error');
    if (state.setup && error.status === 409) get('auth-retry').hidden = false;
  } finally {
    get('auth-submit').disabled = false;
  }
});

get('auth-retry').addEventListener('click', loadSession);
get('logout').addEventListener('click', async () => {
  const button = get('logout');
  button.disabled = true;
  try {
    await api('/api/admin/logout', 'POST', {});
    showGuest({ setupRequired: false, user: null });
    notice('auth-status', '已退出登录。', 'success');
    authForm.elements.username.focus();
  } catch (error) {
    adminError(error);
  } finally {
    button.disabled = false;
  }
});

get('nav').addEventListener('click', (event) => {
  const button = event.target.closest('[data-view]');
  if (button && button.dataset.view !== state.view) selectView(button.dataset.view, true);
});
search.addEventListener('input', renderRecords);
filter.addEventListener('change', renderRecords);
get('refresh').addEventListener('click', loadView);
get('activity-refresh').addEventListener('click', loadView);
get('official-refresh').addEventListener('click', loadView);
document.addEventListener('visibilitychange', refreshMessageCounts);
setInterval(refreshMessageCounts, 15000);

officialRecipient.addEventListener('change', () => {
  officialForm.reset();
  notice('page-status', '');
  void loadOfficialThread();
});

officialForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const member = selectedOfficialMember();
  if (!member?.active || official.sendRequest) return;
  const { kind, content } = officialForm.elements;
  const body = content.value.trim();
  if (!body) {
    notice('page-status', '请输入消息内容。', 'error');
    content.focus();
    return;
  }

  const request = {};
  const current = () => official.sendRequest === request && state.view === 'official-inbox';
  official.sendRequest = request;
  updateOfficialControls();
  notice('page-status', '');
  try {
    await api('/api/admin/inbox', 'POST', { userId: member.id, kind: kind.value, content: body });
    if (official.sendRequest !== request) return;
    content.value = '';
    if (current()) {
      notice('page-status', '已发送。', 'success');
      await loadOfficialThread();
    }
  } catch (error) {
    if (current()) adminError(error);
  } finally {
    if (official.sendRequest === request) {
      official.sendRequest = null;
      updateOfficialControls();
    }
  }
});

get('rows').addEventListener('click', async (event) => {
  const button = event.target.closest('button[data-id]');
  if (!button || button.disabled || !state.records) return;
  const entity = views[state.view][2];
  const item = state.records.find((record) => String(record.id) === button.dataset.id);
  if (!item) return;
  const key = entity + ':' + item.id;
  const request = state.request;
  const action = button.textContent;
  const active = !item.active;
  if (state.pending.has(key)) return;
  state.pending.add(key);
  button.disabled = true;
  notice('page-status', '');
  let error;
  try {
    await api('/api/admin/' + entity + '/' + encodeURIComponent(item.id), 'PATCH', { active });
  } catch (failure) {
    error = failure;
  } finally {
    state.pending.delete(key);
  }
  if (request !== state.request) {
    if (!get('dashboard').hidden && views[state.view][2] === entity) {
      if (error) renderRecords();
      else void loadView();
    }
    return;
  }
  if (error) {
    adminError(error);
  } else {
    item.active = active;
    notice('page-status', '已' + action + (entity === 'users' ? '账号。' : '该条发布。'), 'success');
  }
  renderRecords();
  if (!get('dashboard').hidden) {
    const replacement = get('rows').querySelector('button[data-id="' + CSS.escape(String(item.id)) + '"]');
    (replacement || filter).focus();
  }
});

activityForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const values = new FormData(activityForm);
  const number = Number(values.get('number'));
  const time = values.get('drawAt');
  const request = state.request;
  get('activity-submit').disabled = true;
  get('activity-refresh').disabled = true;
  notice('page-status', '');
  try {
    const activity = await api('/api/admin/activity', 'PUT', { number, drawAt: time ? time + ':00+08:00' : null });
    if (request !== state.request) return;
    applyActivity(activity);
    notice('page-status', '已保存，前台将显示第 ' + activity.number + ' 期。', 'success');
  } catch (error) {
    if (request === state.request) adminError(error);
  } finally {
    if (request === state.request) get('activity-submit').disabled = false;
    get('activity-refresh').disabled = false;
  }
});

void loadSession();
