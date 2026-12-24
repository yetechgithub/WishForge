# WishForge · 渝AI社区许愿池

WishForge 是一个供社区成员发布愿望、对接需求和认领服务的平台。成员可以把想做的事写成需求，服务提供者可以展示自己能提供的帮助，也可以加入愿望的实现队列。社区运营人员通过后台管理活动和处理用户消息。

- **许愿活动**支持发布本期愿望、查看开奖倒计时和加入愿望实现队列。
- **需求市场与服务入驻**支持按类发布、浏览详情和留言。成员可以从「我的需求」和「我的服务」编辑或删除自己的内容。
- **账号与消息**支持注册、登录、修改账号和头像、接收系统通知及与官方会话。注册时微信号必填，手机号选填。登录账号不区分大小写。
- **管理后台**支持设置活动期数和开奖时间，查看需求方和服务提供方资料，处理需求、服务、愿望、发布与删除记录，以及忘记密码的客服留言。

## 仓库地址

[GitHub · yetechgithub/WishForge](https://github.com/yetechgithub/WishForge)

| 路径 | 内容 |
| --- | --- |
| `frontend/` | 会员前台、样式和图片资源 |
| `backend/` | Python API、`admin/` 管理后台、回归测试和代理配置示例 |
| `database/schema.sql` | SQLite 初始结构 |
| `.github/workflows/deploy.yml` | GitHub Actions 的检查和部署流程 |

## 本地使用

安装 Python 3.9 或更高版本。服务使用 Python 标准库和 SQLite，克隆后即可启动。

```sh
git clone https://github.com/yetechgithub/WishForge.git
cd WishForge
python3 backend/server.py --init-admin
python3 backend/server.py --port 8775
```

Windows 可将 `python3` 换成 `py -3`。初始化时按提示为 `admin` 设置密码。启动后的入口如下。

- 会员前台 [http://127.0.0.1:8775/](http://127.0.0.1:8775/)
- 管理后台 [http://127.0.0.1:8775/admin/](http://127.0.0.1:8775/admin/)

进入前台后，选择「注册账号」，填写微信号、密码和确认密码。注册成功后可使用许愿活动、需求市场和服务入驻。进入后台后，可在活动设置里管理当前期数及开奖时间。

在项目根目录执行以下命令可运行接口回归。测试使用临时数据库。

```sh
python3 -B backend/tests/check-wish-pool.py
```

## 部署流程

### 首次部署到自己的服务器

1. 保留 `frontend/`、`backend/` 和 `database/schema.sql` 的相对位置。前台、后台和 API 由同一个 Python 服务提供。
2. 将 SQLite 放在持久化目录。下面使用示例路径和保留域名 `wish.example.com`，请在服务器上替换成自己的配置。首次部署时交互式初始化管理员。

   ```sh
   python3 backend/server.py --data-dir /path/to/wishforge-data --init-admin
   ```

3. 使用普通系统账号运行应用。采用 GitHub Actions 部署时，用 systemd 管理该进程。

   ```sh
   python3 backend/server.py --port 8775 \
     --data-dir /path/to/wishforge-data \
     --public-origin https://wish.example.com
   ```

4. 参考 `backend/nginx.conf.example` 或 `backend/Caddyfile.example` 配置 HTTPS 反向代理，转发到应用监听的本机地址和端口，并保留 `Host` 和 `Origin`。如需部署到子路径，例如 `/wishforge/`，启动参数加 `--base-path /wishforge`，代理需保留该前缀。`--public-origin` 只填浏览器访问时使用的 HTTPS 协议和域名。
5. 检查首页、后台登录和活动 API。更新已有站点时，先备份数据库，继续使用现有的 `--data-dir`，更新源码及 `database/schema.sql` 后重启服务。

### GitHub Actions 检查与发布

日常修改提交到 `develop`，核对后发起 `develop → main` 的 Pull Request。推送 `develop` 或创建发往 `main` 的 PR 时，Actions 会自动运行检查。生产部署由原仓库的 `main` 手动发起。自行部署的维护者可以使用上面的服务器步骤。

1. 打开 **Actions → WishForge release → Run workflow**，选择 `develop`，保持 `deploy` 未勾选。检查作业会验证前后台 JavaScript 并运行接口回归。只有文档改动时也可以用这个方式验证流程。
2. 合并 PR 后，选择 `main`。生产环境配置完毕后，勾选 `deploy` 提交上线。GitHub 会先运行检查，再进入 `production` 部署作业。如果环境配置了审批，审批通过后才会发布。
3. 在 **Settings → Environments → production** 将部署分支限定为 `main`。按团队需要添加 **Required reviewers**。部署账号需要对项目目录有写权限，并能免交互启停对应的 systemd 服务。

在 GitHub 的 `production` 环境中，通过 **Environment secrets** 添加部署配置。下表只列设置名称和用途。

| 设置名称 | 用途 |
| --- | --- |
| `DEPLOY_SSH_HOST`、`DEPLOY_SSH_PORT`、`DEPLOY_SSH_USER` | SSH 连接信息，端口留空时使用 22 |
| `DEPLOY_PROJECT_DIR`、`DEPLOY_DATA_DIR` | 现有项目和 SQLite 数据的绝对路径 |
| `DEPLOY_SYSTEMD_SERVICE` | systemd 服务单元，含 `.service` 后缀 |
| `DEPLOY_SSH_KEY`、`DEPLOY_SSH_KNOWN_HOSTS` | 部署私钥和已核对过的 SSH 主机密钥记录 |
| `DEPLOY_PUBLIC_URL` | 用于验证部署结果的完整 HTTPS 应用地址，以 `/` 结尾 |

部署脚本会备份现有 SQLite、更新代码、重启并检查站点。健康检查失败时会尝试恢复旧版代码并启动服务。数据库备份保存在服务器的数据目录中，实际服务器配置由维护者通过 GitHub 环境提供。源码仓库只需提交 `database/schema.sql`，本地数据库和凭据文件由 `.gitignore` 排除。

### 后续启用自动部署

先跑通一次手动检查和一次受审批的手动上线。随后可在应用代码合并到 `main` 后自动发起生产部署，沿用 `production` 的审批规则。README 等文档变更可以只跑检查。若团队需要对外标记版本，可以为已发布的提交打版本标签，并在 GitHub Releases 发布更新说明。

动画素材来源见 [素材说明](frontend/animations/ATTRIBUTION.txt)。
