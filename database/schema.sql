CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL, username_key TEXT NOT NULL UNIQUE,
    salt BLOB NOT NULL, password BLOB NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('need', 'give', 'admin')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account_names (
    username_key TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id)
);
INSERT OR IGNORE INTO account_names SELECT username_key, id FROM users;
CREATE TABLE IF NOT EXISTS neutral_members (
    user_id INTEGER PRIMARY KEY REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS member_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    nickname TEXT, avatar_choice INTEGER DEFAULT 1, avatar_image BLOB, avatar_version TEXT, phone TEXT, wechat TEXT,
    CHECK ((avatar_choice IS NOT NULL AND avatar_choice BETWEEN 1 AND 9 AND avatar_image IS NULL)
           OR (avatar_choice IS NULL AND avatar_image IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS sessions (
    token BLOB PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS submission_receipts (
    actor_id INTEGER NOT NULL, path TEXT NOT NULL, request_key TEXT NOT NULL,
    body_digest BLOB NOT NULL, status INTEGER NOT NULL, response TEXT NOT NULL, expires INTEGER NOT NULL,
    PRIMARY KEY (actor_id, path, request_key)
);
CREATE INDEX IF NOT EXISTS submission_receipt_expiry ON submission_receipts(expires);
CREATE TABLE IF NOT EXISTS member_logins (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    first_login_at TEXT NOT NULL, last_login_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY CHECK (id = 1), number INTEGER NOT NULL CHECK (number > 0), draw_at TEXT
);
INSERT OR IGNORE INTO activity VALUES (1, 12, '2026-12-28T20:00:00+08:00');
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    role TEXT NOT NULL CHECK (role IN ('need', 'give')),
    category TEXT NOT NULL, content TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)), created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS post_user ON posts(user_id);
CREATE INDEX IF NOT EXISTS post_role ON posts(role, id DESC);
CREATE TABLE IF NOT EXISTS demand_completions (
    post_id INTEGER PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE,
    completed_at TEXT NOT NULL, result_url TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS post_history (
    id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('publish', 'delete')),
    role TEXT NOT NULL CHECK (role IN ('need', 'give')),
    category TEXT NOT NULL, content TEXT NOT NULL,
    owner_id INTEGER NOT NULL, owner_username TEXT NOT NULL,
    actor_id INTEGER NOT NULL, actor_username TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (post_id, action)
);
CREATE INDEX IF NOT EXISTS post_history_time ON post_history(created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS wishes (
    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    activity_number INTEGER NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS wish_per_period ON wishes(user_id, activity_number);
CREATE TABLE IF NOT EXISTS wish_posts (
    post_id INTEGER PRIMARY KEY REFERENCES posts(id),
    wish_id INTEGER UNIQUE REFERENCES wishes(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS wish_queue (
    id INTEGER PRIMARY KEY,
    post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    UNIQUE (post_id, user_id)
);
CREATE INDEX IF NOT EXISTS wish_queue_post ON wish_queue(post_id, id);
CREATE INDEX IF NOT EXISTS wish_queue_user ON wish_queue(user_id, post_id);
CREATE VIEW IF NOT EXISTS market_posts AS
    SELECT p.* FROM posts AS p
    WHERE NOT EXISTS (
        SELECT 1 FROM wish_posts AS wp WHERE wp.post_id = p.id AND wp.wish_id IS NULL
    );
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id),
    sender_id INTEGER NOT NULL REFERENCES users(id), recipient_id INTEGER NOT NULL REFERENCES users(id),
    content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS message_sender ON messages(sender_id);
CREATE INDEX IF NOT EXISTS message_recipient ON messages(recipient_id);
CREATE TABLE IF NOT EXISTS official_messages (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    admin_id INTEGER REFERENCES users(id),
    kind TEXT NOT NULL CHECK (kind IN ('system', 'conversation')),
    content TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT,
    CHECK (kind = 'conversation' OR admin_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS official_message_thread ON official_messages(user_id, id DESC);
CREATE INDEX IF NOT EXISTS official_message_member_unread ON official_messages(user_id)
    WHERE read_at IS NULL AND admin_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS official_message_admin_unread ON official_messages(user_id)
    WHERE read_at IS NULL AND admin_id IS NULL;
CREATE TABLE IF NOT EXISTS post_comments (
    id INTEGER PRIMARY KEY, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id), content TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS post_comment_post ON post_comments(post_id, id);
CREATE INDEX IF NOT EXISTS post_comment_user ON post_comments(user_id, post_id);
CREATE TABLE IF NOT EXISTS support_messages (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL, contact TEXT NOT NULL,
    content TEXT NOT NULL, created_at TEXT NOT NULL
);
