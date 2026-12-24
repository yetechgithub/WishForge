# 渝AI社区 · 许愿池部署说明

```text
wish-pool-deploy-split/
├── frontend/       会员前台的页面、脚本、样式和共享图片
├── backend/        接口、admin/ 管理页面、tests/ 接口回归及 Nginx/Caddy 示例
├── database/       schema.sql 数据库结构和运行时 SQLite 文件
└── README.md
```

上传时保留三个目录的相对位置。前端与管理后台由同一个 Python 服务提供。默认入口为 `/` 和 `/admin/`，配置 `--base-path /wishforge` 后入口为 `/wishforge/` 和 `/wishforge/admin/`。使用 Python 3.9 或更新版本，无需安装 pip/npm 依赖。

前台的「账号登录」用于已有账号，账号匹配不区分大小写。新用户通过「注册账号」填写微信号、密码和确认密码，手机号可选填。注册成功后会直接登录。前台会记住最近一次成功登录的账号，密码由浏览器密码管理器保存或自动填充。

前台「需求市场」「服务入驻」和个人信息页提供「我的需求」「我的服务」入口。发布者可以打开详情编辑或删除自己的普通需求、许愿池愿望和入驻服务。删除本期愿望后可以重新提交，活动页的「清除」也会产生一条删除记录。

后台「发布记录」可以查看需求、愿望和服务的发布及删除时间、发布人、操作人和当时的内容。系统升级时会从现有数据补录仍存留的发布记录，此前已经删除的内容无法补录。更新 `frontend/`、`backend/` 和 `database/schema.sql` 后，沿用现有 SQLite 数据目录并重启服务即可升级。

前台页脚的消息图标显示未读条数。用户打开「系统通知」或「官方会话」即可查看该类消息，也可以在「官方会话」给社区官方留言。管理员通过后台「官方消息」选择用户、发送系统通知或参与会话。忘记密码的客服留言在后台「用户消息」查看。

## 源码与 GitHub

以本目录作为 Git 仓库根目录。会员前台改在 `frontend/`，管理页面改在 `backend/admin/`，接口改在 `backend/server.py`，数据库结构改在 `database/schema.sql`。已有数据库的结构升级需同时处理后端迁移。

提交源码和 `database/schema.sql`。运行时数据库、SQLite 日志、凭据文件及 Python 缓存通过 `.gitignore` 排除。直接在 GitHub 网页上传时，请自行跳过这些文件。

## 本机预览

从项目根目录执行 `python3 backend/server.py --port 8775`。Windows 可使用 `py -3`，也可双击 `backend/启动许愿池.cmd`。浏览器打开 `http://127.0.0.1:8775/`。

在项目根目录运行 `python3 backend/tests/check-wish-pool.py` 可验证主要接口。测试使用临时数据库。

## HTTPS 部署

1. 从项目根目录初始化管理员，按提示为 `admin` 设置密码。

   ```sh
   python3 backend/server.py --init-admin
   ```

2. 把 `wish.example.com` 换成实际域名，启动服务。使用目标服务器的进程管理工具运行该命令。

   ```sh
   python3 backend/server.py --port 8775 --public-origin https://wish.example.com
   ```

3. 按 `backend/nginx.conf.example` 配置同机 Nginx，替换域名和证书路径，执行 `nginx -t` 后启用。站点使用域名根路径，代理需保留 `Host` 和 `Origin`。应用监听 `127.0.0.1:8775`。
4. 打开站点的 `/admin`，登录后设置活动期数和开奖时间。如需对齐本地预览，设置为第 13 期，开奖时间为北京时间 2027 年 1 月 2 日 12:00。

### www.fengti.cc 子路径部署

当前站点运行在 `https://www.fengti.cc/wishforge/` 时，从项目根目录启动应用。将 `<现有数据库目录>` 替换为服务器当前运行实例使用的 SQLite 数据目录，并在重启时沿用同一个路径。服务器上原先没有设置 `--data-dir` 时，请改用原项目默认的 `database/` 目录，不要改指向新的空目录。

```sh
python3 backend/server.py --port 8775 --data-dir '<现有数据库目录>' --public-origin https://www.fengti.cc --base-path /wishforge
```

`--public-origin` 必须与浏览器地址栏显示的站点来源一致，只写协议和域名，不带 `/wishforge`。当前浏览器来源是 `https://www.fengti.cc`，因此这里必须包含 `www`。登录接口会校验浏览器的 `Origin`，漏掉 `www`、写成 HTTP 或把路径放进该参数都会导致请求被拒绝。反向代理须把浏览器发来的 `Origin` 原样转发给应用。

在 Caddy 已有的 `www.fengti.cc` 站点块中加入 `backend/Caddyfile.example` 里的规则。转发时保留 `/wishforge/` 前缀，不能用 `handle_path` 删除此前缀。部署后打开 `/wishforge/`，管理后台为 `/wishforge/admin/`。应用启动日志会显示这两个地址。

## GitHub Actions 手动发布

在 GitHub 打开 **Actions → WishForge release → Run workflow**，选择 `main`。首次运行保留 `deploy` 未勾选，执行前端和后台 JavaScript 语法检查、发布脚本检查和接口回归。服务器配置确认后，再勾选 `deploy` 发起上线。

在 **Settings → Environments → production** 创建生产环境，把发布分支限定为 `main`。如果需要由仓库创建者逐次审批，在 **Required reviewers** 里只添加该账号。让该账号可以审批自己发起的发布时，保持 **Prevent self-review** 关闭。需要管理员也经过审批时，关闭管理员绕过保护规则的选项。对 `main` 设置分支保护可以另行要求合并前审查。

在 `production` 环境配置以下变量。

| 变量 | 填写内容 |
| --- | --- |
| `DEPLOY_SSH_HOST` | 生产服务器的 SSH 主机名或 IPv4 地址 |
| `DEPLOY_SSH_PORT` | SSH 端口，留空默认 `22` |
| `DEPLOY_SSH_USER` | 有项目目录写权限及指定服务启停权限的部署账号 |
| `DEPLOY_PROJECT_DIR` | 现有项目根目录的绝对路径，其中包含 `frontend/`、`backend/`、`database/schema.sql` |
| `DEPLOY_DATA_DIR` | 当前服务正在使用的 SQLite 数据目录，包含 `wish-pool.sqlite3` |
| `DEPLOY_SYSTEMD_SERVICE` | 当前实际运行的 systemd 服务名，包含 `.service` 后缀 |

在同一环境的 **Environment secrets** 中配置 `DEPLOY_SSH_KEY` 和 `DEPLOY_SSH_KNOWN_HOSTS`。前者使用专用部署账号的 SSH 私钥，后者填写通过服务器可信渠道核对过的 SSH 主机密钥记录。部署账号需要对指定服务执行免交互的 `sudo -n systemctl stop/start`，仅授予该服务所需的权限。运行 WishForge 的 systemd 服务应通过 `User=` 指定普通系统账号。

发布脚本适用于使用 systemd 管理的现有 Linux 部署。先核实实际服务、目录和 SSH 配置，再运行生产发布。脚本停服后在 SQLite 数据目录的 `.wishforge-backups/` 中保留快照，更新代码并启动服务，验证前台、后台和活动 API。启动或检查失败时尝试恢复之前的代码并启动服务，SQLite 仍沿用现有路径，脚本保留备份供必要时恢复。

## 数据和素材

- `database/schema.sql` 随源码提交。首次启动时，后端读取它并生成 `database/wish-pool.sqlite3`。本机预览的数据独立保存。
- 更新后重启后端服务，已有数据库会自动新增注册手机号字段和官方消息表。手机号保存在会员资料中，仅授权管理员可在后台查看。
- 若用独立持久化目录，在初始化和启动命令中同时加上相同的 `--data-dir /实际路径`。更新时保留原数据库目录，备份请使用 SQLite 备份命令或在停服后复制。
- 该配置用于小规模试运行。目标服务器的 Nginx 和证书需在部署时验证。动画素材来源见 `frontend/animations/ATTRIBUTION.txt`，公开使用微信烟花素材前请确认授权。
