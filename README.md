# WishForge · 渝AI社区许愿池

WishForge 是一个供社区成员发布愿望、对接需求和认领服务的平台。成员可以把想做的事写成需求，服务提供者可以展示自己能提供的帮助，也可以加入愿望的实现队列。社区运营人员通过后台管理活动和处理用户消息。

- **许愿活动**支持发布本期愿望、查看开奖倒计时和加入愿望实现队列。
- **需求市场与服务入驻**支持按类发布、浏览详情和留言。成员可以从「我的需求」和「我的服务」编辑或删除自己的内容。
- **账号与消息**支持注册、登录、修改账号和头像、接收系统通知及与官方会话。注册时设置登录账号和密码，另填微信号，手机号选填。微信号和手机号用于社区联系。登录账号不区分大小写。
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

进入前台后，选择「注册账号」，填写账号、微信号、密码和确认密码。注册成功后可使用许愿活动、需求市场和服务入驻。进入后台后，可在活动设置里管理当前期数及开奖时间。

在项目根目录执行以下命令可运行接口回归。测试使用临时数据库。

```sh
python3 -B backend/tests/check-wish-pool.py
```

## 前端使用指南

![许愿池前端使用指南（渝AI社区公益项目）：注册或登录后，可提交愿望、发布需求、入驻服务，也可在我的需求和我的服务中管理发布记录。](docs/frontend-guide.png)

## 团队协作与提交代码

`develop` 是团队的集成分支。每位贡献者从最新的 `develop` 创建自己的临时分支，每个任务单独开一个分支。功能分支可以用 `feature/`，修复用 `fix/`，文档用 `docs/`。

1. 有仓库写权限的成员，在原仓库从 `origin/develop` 创建任务分支。以下以修改 README 为例。

   ```sh
   git fetch origin develop
   git switch --no-track -c docs/update-readme origin/develop
   # 完成修改后提交并推送自己的分支
   git add README.md
   git commit -m "docs: 更新项目说明"
   git push -u origin docs/update-readme
   ```

2. 在 GitHub 创建 Pull Request，目标仓库选 `yetechgithub/WishForge`，**base 选 `develop`**，**compare 选自己的任务分支**。审核后合入 `develop`，任务分支可以删除。
3. 没有写权限的贡献者先 Fork 项目并克隆自己的 Fork。将原仓库添加为 `upstream`，从 `upstream/develop` 创建分支，并推送到自己的 Fork。创建 PR 时，base 仍选原仓库的 `develop`，compare 选自己 Fork 里的分支。

   ```sh
   # 在自己的 Fork 的本地目录执行，upstream 只需添加一次
   git remote add upstream https://github.com/yetechgithub/WishForge.git
   git fetch upstream develop
   git switch --no-track -c docs/update-readme upstream/develop
   ```

准备发布时，由维护者从 `develop` 向 `main` 发起发布 PR。

## 部署流程

### 首次部署到自己的服务器

1. 保留 `frontend/`、`backend/` 和 `database/schema.sql` 的相对位置。前台、后台和 API 由同一个 Python 服务提供。
2. 将 SQLite 放在持久化目录。下面使用示例路径和保留域名 `wish.example.com`，请在服务器上替换成自己的配置。首次部署时交互式初始化管理员。

   ```sh
   python3 backend/server.py --data-dir /path/to/wishforge-data --init-admin
   ```

3. 使用普通系统账号运行应用。下面是直接运行 Python 的示例。用 Docker 部署时，参见下一节。

   ```sh
   python3 backend/server.py --port 8775 \
     --data-dir /path/to/wishforge-data \
     --public-origin https://wish.example.com
   ```

4. 参考 `backend/nginx.conf.example` 或 `backend/Caddyfile.example` 配置 HTTPS 反向代理，转发到应用监听的本机地址和端口，并保留 `Host` 和 `Origin`。如需部署到子路径，例如 `/wishforge/`，启动参数加 `--base-path /wishforge`，代理需保留该前缀。`--public-origin` 只填浏览器访问时使用的 HTTPS 协议和域名。
5. 检查首页、后台登录和活动 API。更新已有站点时，先备份数据库，继续使用现有的 `--data-dir`，更新源码及 `database/schema.sql` 后重启服务。

### Docker 部署

`backend/Dockerfile` 构建应用镜像。Linux 上使用 host 网络，应用只监听宿主机的 `127.0.0.1`，由同机的 HTTPS 反向代理提供外网访问。服务前缀和反向代理路径需要一致。下面的目录和域名是示例。

```sh
docker build -f backend/Dockerfile -t wishforge:local .
```

将持久化目录挂载到 `/data`，启动时指定 `--data-dir /data`。镜像从 `/app/database/schema.sql` 读取数据库结构。首次部署可用同一镜像和挂载运行 `--init-admin`，按提示设置密码，再启动服务。升级已有站点时继续使用同一个宿主机数据目录。

### GitHub Actions 检查与发布

任务分支合入 `develop` 后，GitHub Actions 会自动运行前后台检查、接口回归以及 Docker 镜像测试。发往 `main` 的 PR 和推送到 `main` 也会运行检查。

前台 `frontend/`、后台 `backend/` 或数据库结构 `database/schema.sql` 的变更进入原仓库的 `main` 后，通过检查就会发起生产部署。`README.md` 等文档独立改动只运行检查。需要手动重发时，在 **Actions → WishForge release → Run workflow** 选择 `main` 并勾选 `deploy`。

在 **Settings → Environments → production** 将部署分支限定为 `main`，按团队需要配置 **Required reviewers**。配置审核人后，生产部署需要审批。将以下配置添加到该环境的 **Environment secrets**。

| 设置名称 | 用途 |
| --- | --- |
| `DEPLOY_SSH_HOST`、`DEPLOY_SSH_PORT`、`DEPLOY_SSH_USER` | SSH 连接信息，端口留空时使用 22 |
| `DEPLOY_SSH_KEY`、`DEPLOY_SSH_KNOWN_HOSTS` | 专用部署密钥及通过可信渠道核对过的 SSH 主机密钥记录 |

#### 服务器一次性设置

由服务器管理员安装发布脚本。以下命令在服务器的源码目录执行。

```sh
sudo install -d -m 0755 /usr/local/lib/wishforge
sudo install -m 0644 backend/deploy_docker.py backend/deploy_release.py /usr/local/lib/wishforge/
sudo install -d -m 0700 /etc/wishforge
sudoedit /etc/wishforge/deploy.json
sudo chmod 0600 /etc/wishforge/deploy.json
```

按下面格式填写私有配置文件，示例值全部替换为自己的部署配置。`data_dir` 指向现有 SQLite 所在的宿主机目录。`public_url` 包含 HTTPS 域名及应用路径，以 `/` 结尾。`port` 是同机代理转发的端口。

```json
{
  "container": "wishforge-example",
  "data_dir": "/path/to/wishforge-data",
  "public_url": "https://wish.example.com/wishforge/",
  "port": 8775
}
```

在服务器创建专用 SSH 部署账号。用 `visudo -f /etc/sudoers.d/wishforge` 为该账号授权以下固定命令，把 `wishdeploy` 换成该账号。脚本目录与配置文件应由 root 管理。

```sudoers
wishdeploy ALL=(root) NOPASSWD: /usr/bin/python3 -E -s -B /usr/local/lib/wishforge/deploy_docker.py --config /etc/wishforge/deploy.json
```

首次生产发布前，检查代理保留浏览器的 `Host`、`Origin` 和完整应用路径，并转发到所配置的本机端口。生产发布会从通过检查的提交构建镜像，备份现有 SQLite，再切换容器。脚本检查新容器、前台、后台和活动接口。检查失败时尝试启动旧容器并保留 SQLite 备份。脚本更新后由管理员重新安装服务端脚本。

如需标记已上线的版本，可以为已上线提交创建版本标签，再用 GitHub Releases 发布更新说明。

动画素材来源见 [素材说明](frontend/animations/ATTRIBUTION.txt)。
