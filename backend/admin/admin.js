'use strict';

const get = (id) => document.getElementById(id);
const authForm = get('auth-form');
const activityForm = get('activity-form');
const search = get('search');
const filter = get('status-filter');
const memberDialog = get('member-dialog');
const completionDialog = get('completion-dialog');
const completionForm = get('completion-form');
const officialForm = get('official-form');
const officialRecipient = get('official-recipient');
const officialThread = get('official-thread');
const state = { setup: false, view: 'need-posts', records: null, request: 0, pending: new Set() };
const official = { members: [], byUser: {}, threadRequest: 0, sendRequest: null, loading: false };
const pendingViewReads = new Map();
const pendingOfficialReads = new Map();
const messageCountInterval = 15000;
const basePath = typeof window.WISH_POOL_BASE_PATH === 'string'
  ? window.WISH_POOL_BASE_PATH.replace(/\/+$/, '')
  : '';
const defaultAvatar = basePath + '/avatars/1.png';
let dashboardVersion = 0;
let sessionBusy = false;
let viewLoad = null;
let activityReady = false;
let activitySave = null;
let messageCountRequest = null;
let messageCountTimer;
let nextMessageCountAt = 0;
let supportListRequest = null;
let supportCountRevision = 0;
let officialCountRevision = 0;
const officialSendRetries = new Map();
let memberRequest = 0;
let completionItem = null;
let completionSaving = false;

const views = {
  'all-users': ['全部用户', '查看和管理已注册的社区成员及其登录信息。', 'users'],
  'need-users': ['需求方', '查看和管理发布需求的社区成员。', 'users', 'need'],
  'give-users': ['服务方', '查看和管理技术与服务入驻成员。', 'users', 'give'],
  'member-users': ['未分类用户', '查看和管理尚未发布需求或服务的社区成员。', 'users', 'member'],
  'support-messages': ['用户消息', '查看用户通过「忘记密码，联系客服」提交的留言。', 'support-messages'],
  'official-inbox': ['官方消息', '给用户发送系统通知，或查看和回复会话。'],
  'need-posts': ['需求列表', '管理需求的展示状态和完成信息。', 'posts', 'need'],
  'give-posts': ['服务入驻', '查看入驻的技能和服务，管理前台展示状态。', 'posts', 'give'],
  'post-history': ['发布记录', '查看需求、许愿池愿望和入驻服务的发布及删除记录。', 'post-history'],
  activity: ['活动期数', '保存后，许愿池首页与活动页会显示当前期数。'],
  wishes: ['活动愿望', '查看社区成员提交的愿望和所属活动期数。', 'wishes']
};
const headers = {
  'all-users': ['用户', '微信号', '手机号', '身份', '发布数', '最近登录', '状态', '操作'],
  users: ['用户', '发布数', '注册时间', '状态', '操作'],
  posts: ['发布人', '内容', '分类', '发布时间', '状态', '操作'],
  'post-history': ['操作', '内容', '分类', '发布人', '操作人', '时间'],
  'support-messages': ['账号', '留言内容', '联系方式', '提交时间'],
  wishes: ['提交人', '愿望内容', '所属期数', '提交时间']
};
const widths = {
  'all-users': ['w-owner', '', '', '', 'w-tally', '', '', 'w-action'],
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

async function api(path, method = 'GET', data, idempotencyKey) {
  const endpoint = basePath + path;
  const options = { method, credentials: 'same-origin', cache: 'no-store' };
  if (data !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(data);
  }
  if (idempotencyKey) options.headers['Idempotency-Key'] = idempotencyKey;
  let response;
  try {
    response = await fetch(endpoint, options);
  } catch {
    throw Object.assign(new Error('无法连接到服务，请稍后重试。'), { ambiguous: true });
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw Object.assign(new Error(payload?.error || '操作失败，请稍后重试。'), { status: response.status });
  }
  if (!payload || typeof payload !== 'object') {
    throw Object.assign(new Error('服务返回的数据无法读取，请稍后重试。'), { ambiguous: true });
  }
  return payload;
}

function loadViewData(path) {
  const pending = pendingViewReads.get(path);
  if (pending) return pending;
  const request = api(path).finally(() => {
    if (pendingViewReads.get(path) === request) pendingViewReads.delete(path);
  });
  pendingViewReads.set(path, request);
  return request;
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

function setOfficialCounts({ unreadCount, byUser }) {
  official.byUser = byUser || {};
  setBadge('official', unreadCount, '官方消息，' + unreadCount + ' 条未读');
  for (const option of officialRecipient.options) {
    if (!option.value) continue;
    const count = official.byUser[option.value];
    option.textContent = option.dataset.label + (count ? ' · ' + count + ' 条未读' : '');
  }
}

async function refreshMessageCounts() {
  clearTimeout(messageCountTimer);
  if (document.hidden || get('dashboard').hidden || messageCountRequest) return;
  const delay = nextMessageCountAt - Date.now();
  if (delay > 0) {
    messageCountTimer = setTimeout(refreshMessageCounts, delay);
    return;
  }

  const version = dashboardVersion;
  const supportRevision = supportListRequest ? null : supportCountRevision;
  const officialRevision = pendingOfficialReads.size ? null : officialCountRevision;
  messageCountRequest = api('/api/admin/message-counts');
  try {
    const counts = await messageCountRequest;
    if (version !== dashboardVersion) return;
    if (supportRevision === supportCountRevision) setSupportCount(counts.supportCount);
    if (officialRevision === officialCountRevision) setOfficialCounts(counts);
  } catch (error) {
    if (version === dashboardVersion && (error.status === 401 || error.status === 403)) adminError(error);
  } finally {
    messageCountRequest = null;
    if (version === dashboardVersion) nextMessageCountAt = Date.now() + messageCountInterval;
    if (!document.hidden && !get('dashboard').hidden) {
      messageCountTimer = setTimeout(refreshMessageCounts, Math.max(0, nextMessageCountAt - Date.now()));
    }
  }
}

function showGuest({ setupRequired }) {
  state.request += 1;
  dashboardVersion++;
  pendingViewReads.clear();
  pendingOfficialReads.clear();
  clearTimeout(messageCountTimer);
  nextMessageCountAt = 0;
  activityReady = false;
  if (memberDialog.open) memberDialog.close();
  if (completionDialog.open) completionDialog.close();
  supportListRequest = null;
  setSupportCount(0);
  official.members = [];
  officialSendRetries.clear();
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

function setSessionBusy(busy) {
  sessionBusy = busy;
  for (const id of ['auth-submit', 'auth-retry', 'logout']) get(id).disabled = busy;
}

async function loadSession() {
  if (sessionBusy) return;
  setSessionBusy(true);
  try {
    const session = await api('/api/admin/session');
    if (session.user?.role === 'admin') showDashboard(session.user);
    else showGuest(session);
  } catch (error) {
    get('auth-intro').textContent = '暂时无法检查登录状态。';
    notice('auth-status', error.message, 'error');
    get('auth-retry').hidden = false;
  } finally {
    setSessionBusy(false);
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

function loginDate(value) {
  return formattedDate(value).replace('T', ' ') || '暂无记录';
}

function roleNames(user) {
  const labels = { need: '需求方', give: '服务方', member: '未分类' };
  return (user.roles || [user.role]).map((role) => labels[role]).filter(Boolean).join('、') || '未分类';
}

function applyActivity(activity) {
  activityForm.elements.number.value = activity.number;
  activityForm.elements.drawAt.value = formattedDate(activity.drawAt);
  get('preview-number').textContent = '第 ' + activity.number + ' 期';
  get('preview-draw').textContent = activity.drawAt ? displayDate(activity.drawAt) + ' 开奖' : '尚未设置开奖时间';
  activityReady = true;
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

function demandStatus(item) {
  const status = document.createElement('div');
  status.className = 'record-status';
  const progress = document.createElement('span');
  progress.className = item.completedAt ? 'pill active' : 'pill';
  progress.textContent = item.completedAt ? '已完成' : '待完成';
  if (item.completedAt) progress.title = '完成于 ' + displayDate(item.completedAt);
  status.append(progress, statusPill('posts', item.active));
  return status;
}

function demandActions(item) {
  const actions = document.createElement('div');
  actions.className = 'record-actions';
  const complete = document.createElement('button');
  complete.type = 'button';
  complete.className = 'button row-action';
  complete.dataset.completionId = item.id;
  complete.setAttribute('aria-haspopup', 'dialog');
  complete.textContent = item.completedAt ? '编辑成果' : '标记完成';
  complete.disabled = state.pending.has('posts:' + item.id);
  complete.addEventListener('click', () => openCompletion(item));
  actions.append(complete, rowAction('posts', item));
  return actions;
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
    get('member-id').textContent = user.id;
    get('member-created').textContent = displayDate(user.createdAt);
    get('member-wechat').textContent = user.wechat || '—';
    get('member-phone').textContent = user.phone || '';
    get('member-phone').hidden = get('member-phone-label').hidden = !user.phone;
    get('member-roles').textContent = roleNames(user);
    get('member-first-login').textContent = loginDate(user.firstLoginAt);
    get('member-last-login').textContent = loginDate(user.lastLoginAt);
    get('member-post-count').textContent = `需求 ${user.needCount} 条，服务 ${user.giveCount} 条`;
    get('member-active').replaceChildren(statusPill('users', user.active));
    notice('member-status', '');
    details.hidden = false;
  } catch (error) {
    if (request !== memberRequest || !memberDialog.open) return;
    if (error.status === 401 || error.status === 403) adminError(error);
    else notice('member-status', error.message, 'error');
  }
}

function openCompletion(item) {
  completionItem = item;
  get('completion-title').textContent = item.completedAt ? '编辑完成信息' : '标记需求已完成';
  get('completion-summary').textContent = item.content;
  completionForm.elements.resultUrl.value = item.resultUrl || '';
  get('completion-reopen').hidden = !item.completedAt;
  get('completion-save').textContent = item.completedAt ? '保存成果链接' : '标记已完成';
  notice('completion-status', '');
  completionDialog.showModal();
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
  const allUsers = state.view === 'all-users';
  const demands = state.view === 'need-posts';
  const visible = state.records.filter((item) => {
    const fields = isHistory
      ? [item.content, '#' + item.postId, item.ownerUsername, item.actorUsername, historyCategory(item), historyAction[item.action]]
      : [item.username, item.nickname, item.content, item.contact, item.category, item.activityNumber];
    if (entity === 'users') fields.push(item.wechat);
    if (allUsers) fields.push(item.phone, roleNames(item));
    const indexed = fields.filter(Boolean).join('\n').toLowerCase();
    return (!useStatus || item.active === (status === 'active')) && indexed.includes(query);
  });
  const labels = headers[allUsers ? 'all-users' : entity];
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
    if (allUsers) {
      addCell(row, item.wechat || '—', labels[1]);
      addCell(row, item.phone || '—', labels[2]);
      addCell(row, roleNames(item), labels[3]);
      addCell(row, item.postCount, labels[4]);
      addCell(row, loginDate(item.lastLoginAt), labels[5]);
    } else if (entity === 'users') {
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
      addCell(row, demands ? demandStatus(item) : statusPill(entity, item.active), '状态');
      addCell(row, demands ? demandActions(item) : rowAction(entity, item), '操作');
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

async function readOfficialMessages(member, throughId) {
  const key = `${member.id}:${throughId}`;
  const pending = pendingOfficialReads.get(key);
  if (pending) return pending;
  const version = dashboardVersion;
  const revision = ++officialCountRevision;
  const request = api('/api/admin/inbox/read', 'POST', { userId: member.id, throughId })
    .then((counts) => {
      if (version === dashboardVersion && revision === officialCountRevision) setOfficialCounts(counts);
    })
    .finally(() => {
      if (pendingOfficialReads.get(key) === request) pendingOfficialReads.delete(key);
    });
  pendingOfficialReads.set(key, request);
  return request;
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
    ({ messages } = await loadViewData('/api/admin/inbox?userId=' + member.id));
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
      await readOfficialMessages(member, newestUnread.id);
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
    const { users } = await loadViewData('/api/admin/users');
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

function updateActivityControls() {
  const loading = viewLoad?.view === 'activity' && viewLoad.request === state.request;
  get('activity-refresh').disabled = loading || Boolean(activitySave);
  get('activity-submit').disabled = loading || Boolean(activitySave) || !activityReady;
}

function loadView({ fresh = false } = {}) {
  const view = state.view;
  if (!fresh && viewLoad?.view === view && viewLoad.request === state.request) return viewLoad.promise;
  const load = { view, request: ++state.request, promise: null };
  viewLoad = load;
  get('refresh').disabled = Boolean(views[view][2]);
  if (view === 'activity') activityReady = false;
  updateActivityControls();
  load.promise = renderViewData(view, load.request).finally(() => {
    if (viewLoad !== load) return;
    viewLoad = null;
    get('refresh').disabled = false;
    updateActivityControls();
  });
  return load.promise;
}

async function loadActivity() {
  if (activitySave?.version === dashboardVersion) {
    try {
      return await activitySave.promise;
    } catch {
      // Read the saved settings if the attempted write failed.
    }
  }
  return loadViewData('/api/activity');
}

async function renderViewData(view, request) {
  notice('page-status', '');
  if (view === 'official-inbox') {
    await loadOfficialMembers(request);
    return;
  }
  const [, , entity, role] = views[view];
  const supportRevision = entity === 'support-messages' ? ++supportCountRevision : null;
  if (supportRevision !== null) supportListRequest = request;
  if (entity) {
    state.records = null;
    get('records').hidden = true;
    get('count').textContent = '';
    get('empty').textContent = '正在加载…';
    get('empty').hidden = false;
  }
  try {
    const endpoint = '/api/admin/' + entity + (role ? '?role=' + role : '');
    const payload = entity ? await loadViewData(endpoint) : await loadActivity();
    if (request !== state.request) return;
    if (entity) {
      const key = { 'support-messages': 'messages', 'post-history': 'events' }[entity] || entity;
      const records = payload[key];
      if (!Array.isArray(records)) throw new Error('暂时无法读取记录，请稍后重试。');
      if (supportRevision === supportCountRevision) setSupportCount(records.length);
      state.records = records;
      renderRecords();
    } else {
      applyActivity(payload);
    }
  } catch (error) {
    if (request !== state.request) return;
    if (entity) get('empty').textContent = '记录加载失败。';
    adminError(error);
  } finally {
    if (supportListRequest === request) supportListRequest = null;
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
      users: '搜索昵称、账号或微信号',
      posts: '搜索发布人、分类或内容',
      'post-history': '搜索内容、编号、分类、账号或操作',
      'support-messages': '搜索账号、联系方式或留言',
      wishes: '搜索提交人、愿望或期数'
    };
    const table = name === 'all-users' ? name : entity;
    search.placeholder = name === 'all-users' ? '搜索昵称、账号、微信号、手机号或身份' : placeholders[entity];
    const columns = get('columns');
    columns.replaceChildren();
    headers[table].forEach((label, index) => {
      const th = document.createElement('th');
      th.scope = 'col';
      th.setAttribute('role', 'columnheader');
      th.className = widths[table][index];
      th.textContent = label;
      columns.append(th);
    });
  }
  if (moveFocus) get('page-title').focus();
  void loadView();
}

authForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (sessionBusy) return;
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
  setSessionBusy(true);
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
    setSessionBusy(false);
  }
});

get('auth-retry').addEventListener('click', loadSession);
get('logout').addEventListener('click', async () => {
  if (sessionBusy) return;
  setSessionBusy(true);
  try {
    await api('/api/admin/logout', 'POST', {});
    showGuest({ setupRequired: false, user: null });
    notice('auth-status', '已退出登录。', 'success');
    authForm.elements.username.focus();
  } catch (error) {
    adminError(error);
  } finally {
    setSessionBusy(false);
  }
});

get('nav').addEventListener('click', (event) => {
  const button = event.target.closest('[data-view]');
  if (button && button.dataset.view !== state.view) selectView(button.dataset.view, true);
});
search.addEventListener('input', renderRecords);
filter.addEventListener('change', renderRecords);
get('refresh').addEventListener('click', () => void loadView());
get('activity-refresh').addEventListener('click', () => void loadView());
get('official-refresh').addEventListener('click', () => {
  void loadView();
  void refreshMessageCounts();
});
document.addEventListener('visibilitychange', refreshMessageCounts);

officialRecipient.addEventListener('change', () => {
  officialForm.reset();
  notice('page-status', '');
  void loadOfficialThread();
});

function officialMessageKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

officialForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const member = selectedOfficialMember();
  if (!member?.active || official.loading || official.sendRequest) return;
  const { kind, content } = officialForm.elements;
  const body = content.value.trim();
  if (!body) {
    notice('page-status', '请输入消息内容。', 'error');
    content.focus();
    return;
  }

  const data = { userId: member.id, kind: kind.value, content: body };
  const signature = JSON.stringify(data);
  const now = Date.now();
  const previous = officialSendRetries.get(signature);
  const retry = previous && now - previous.createdAt < 24 * 60 * 60 * 1000
    ? previous : { key: officialMessageKey(), createdAt: now };
  officialSendRetries.delete(signature);
  officialSendRetries.set(signature, retry);
  if (officialSendRetries.size > 32) officialSendRetries.delete(officialSendRetries.keys().next().value);
  const request = {};
  const current = () => official.sendRequest === request && state.view === 'official-inbox';
  official.sendRequest = request;
  updateOfficialControls();
  notice('page-status', '');
  try {
    const { message } = await api('/api/admin/inbox', 'POST', data, retry.key);
    if (official.sendRequest !== request) return;
    if (!Number.isSafeInteger(message?.id)) {
      throw Object.assign(new Error('无法确认消息发送结果，请重试。'), { ambiguous: true });
    }
    officialSendRetries.delete(signature);
    pendingViewReads.delete('/api/admin/inbox?userId=' + member.id);
    content.value = '';
    if (current()) {
      notice('page-status', '已发送。', 'success');
      await loadOfficialThread();
    }
  } catch (error) {
    if (official.sendRequest === request && !error.ambiguous && error.status !== 408 && !(error.status >= 500)) {
      officialSendRetries.delete(signature);
    }
    if (current()) adminError(error);
  } finally {
    if (official.sendRequest === request) {
      official.sendRequest = null;
      updateOfficialControls();
    }
  }
});

completionDialog.addEventListener('cancel', (event) => {
  if (completionSaving) event.preventDefault();
});

completionDialog.addEventListener('close', () => {
  completionItem = null;
  completionForm.reset();
});

completionForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const item = completionItem;
  if (!item || completionSaving) return;
  const completed = event.submitter?.value !== 'reopen';
  const resultUrl = completed ? completionForm.elements.resultUrl.value.trim() : '';
  const controls = [get('completion-save'), get('completion-reopen'), get('completion-close')];
  completionSaving = true;
  for (const control of controls) control.disabled = true;
  notice('completion-status', '');
  try {
    const { post } = await api('/api/admin/posts/' + encodeURIComponent(item.id), 'PATCH', { completed, resultUrl });
    if (completionItem !== item || !completionDialog.open) return;
    item.completedAt = post.completedAt;
    item.resultUrl = post.resultUrl;
    completionDialog.close();
    notice('page-status', completed ? '已保存需求完成信息。' : '已重新开放需求。', 'success');
    renderRecords();
    const button = get('rows').querySelector('[data-completion-id="' + CSS.escape(String(item.id)) + '"]');
    (button || search).focus();
  } catch (error) {
    if (completionItem !== item || !completionDialog.open) return;
    if (error.status === 401 || error.status === 403) adminError(error);
    else notice('completion-status', error.message, 'error');
  } finally {
    completionSaving = false;
    for (const control of controls) control.disabled = false;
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
    for (const endpoint of pendingViewReads.keys()) {
      if (endpoint === '/api/admin/' + entity || endpoint.startsWith('/api/admin/' + entity + '?')) {
        pendingViewReads.delete(endpoint);
      }
    }
  } catch (failure) {
    error = failure;
  } finally {
    state.pending.delete(key);
  }
  if (request !== state.request) {
    if (!get('dashboard').hidden && views[state.view][2] === entity) {
      if (error) renderRecords();
      else void loadView({ fresh: true });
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
  if (activitySave || get('activity-submit').disabled) return;
  const values = new FormData(activityForm);
  const number = Number(values.get('number'));
  const time = values.get('drawAt');
  const version = dashboardVersion;
  const promise = api('/api/admin/activity', 'PUT', { number, drawAt: time ? time + ':00+08:00' : null });
  activitySave = { version, promise };
  const current = () => version === dashboardVersion && state.view === 'activity';
  updateActivityControls();
  notice('page-status', '');
  try {
    const activity = await promise;
    pendingViewReads.delete('/api/activity');
    if (!current()) return;
    applyActivity(activity);
    notice('page-status', '已保存，前台将显示第 ' + activity.number + ' 期。', 'success');
  } catch (error) {
    if (current()) adminError(error);
  } finally {
    activitySave = null;
    updateActivityControls();
  }
});

void loadSession();
