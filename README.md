# Daydesk

每个人有自己的个人工作台，账号在同一套里。打开先看今天要做的三件事，而不是一堆指标。

待办、灵感、本周要交出去的结果、一周日程、日复盘和周复盘记在这个人自己的 SQLite 里，文件在 `data/desks/`。用户名、密码和登录会话在 `data/accounts.db`。规则（超过几天提醒、顺延几次必须取舍）写在 `profile/default.json`，全站共用，和内容分开。设计原型不进仓库，见 [`docs/design-demos.md`](docs/design-demos.md)。

## 本地打开

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --port 8000
```

浏览器打开 http://127.0.0.1:8000/ 。先在环境变量里写上 `DAYDESK_ADMIN_USER` 和 `DAYDESK_ADMIN_TOKEN`，用这个用户名加上管理员口令注册。这个账号是管理员。其他人要等管理员在设置里生成邀请码，注册时填上，用过即失效。每个人的工作台是空的，数据互不可见。

抓取框可用**输入法语音**（文字进框后点「收下」），无需服务端语音识别。

检查：

```bash
pytest
```

## 放到自己的服务器（ECS）

两种做法，**选一个惯用的即可**；数据都在 ECS 上的 `./data/daydesk.db`，换方式也不丢库。

### 怎么选

| | 方案 A · ECS 上构建 | 方案 B · 本机构镜像 + ACR |
|--|---------------------|-----------------------------------------------|
| 适合 | **默认推荐**，镜像小 | 想 ECS 更新更快、少在服务器 build |
| ECS 上 | `git pull` + `docker compose build`（几分钟） | `git pull` + `docker pull`（几十秒） |
| 本机 | 不用 Docker | 改代码后跑 `./scripts/push-image.sh` |
| 复杂度 | 最少，和你以前一样 | 多一次 ACR 命名空间 + `docker login` |

---

### 方案 A：ECS 拉代码再构建（和以前一样）

```bash
git clone <仓库> ~/daydesk && cd ~/daydesk
cp .env.example .env          # DAYDESK_ADMIN_USER / DAYDESK_ADMIN_TOKEN 必填。DOMAIN 在要 HTTPS 时填。DAYDESK_TOKEN 只在领取旧数据时用
docker compose up -d --build
docker compose --profile https up -d   # 可选
```

更新：`git pull && docker compose up -d --build`

---

### 方案 B：本机打一版，ECS 只拉镜像（简单省事）

**一次性：**

1. 阿里云控制台开一个 **容器镜像服务 ACR** 个人版实例，创建命名空间，记下地址，例如  
   `registry.cn-hangzhou.aliyuncs.com/daydesk/daydesk:latest`
2. 本机 `docker login --username=... registry.cn-hangzhou.aliyuncs.com`
3. 本机 `.env`：`DAYDESK_IMAGE=上面地址`。要领取旧数据时再留着原来的 `DAYDESK_TOKEN`
4. ECS 同样 `git clone`，`.env` 与镜像地址一致；**不必在 ECS 安装构建环境**

**平时改代码：**

```bash
# 本机
./scripts/push-image.sh

# ECS
./scripts/ecs-update.sh
```

`push-image.sh` 用根目录 `Dockerfile` 构建；`ecs-update.sh` 会 `git pull`、`pull` 镜像、`compose.prod.yml up`。

首次在 ECS 若无脚本，等价于：

```bash
docker compose -f compose.prod.yml pull
docker compose -f compose.prod.yml --profile https up -d
```

---

### 共通

- **HTTPS**：`.env` 里 `DOMAIN=你的域名`，`--profile https` 起 Caddy（80/443 → daydesk:8000）
- **备份**：复制整个 `data/`（`accounts.db` 和 `desks/`）
- **构建镜像源**：`Dockerfile` 使用 DaoCloud Python 基础镜像 + 阿里云 pip，国内友好

### 已有数据怎么接上

以前整站一把口令、一个 `data/daydesk.db`。升级时这份库会变成管理员的个人工作台，不会拆进别人的库。

1. 在 `.env` 写上 `DAYDESK_ADMIN_USER`（你的用户名）和 `DAYDESK_ADMIN_TOKEN`（一把新口令，只放在服务器上）。如果还要领旧库，`DAYDESK_TOKEN` 保持原来那把口令。
2. 照旧更新：`git pull && docker compose up -d --build`，或方案 B 的 `./scripts/ecs-update.sh`。旧进程会先停掉，库文件保持完整。
3. 还没有这个用户名时：打开网站，点「注册一个」，用户名必须是 `DAYDESK_ADMIN_USER`，并填写管理员口令。要领旧库时再填原来的口令。已经注册过、用户名对得上的话，重启后这个账号直接就是管理员，不用重新注册。
4. 进去后确认待办还在。`data/daydesk.db` 已经挪到 `data/desks/1.db`。
5. 设置里生成邀请码，发给别人。对方注册时填这个码，成功后码就失效。没有码的人注册不了。

管理员口令或原来的口令不对时，注册会被拒绝，原来的文件还在原处。领完之后 `DAYDESK_TOKEN` 可以留着，也可以从 `.env` 删掉，都不再当作登录密码。`DAYDESK_ADMIN_USER` 留着：以后重启时，还是这个用户名做管理员。新装一台、目录里没有 `daydesk.db` 时，用管理员用户名和口令注册即可。

配色、左上角的标题和备注在设置里改，会记在数据库里。天数和名额要改的话，编辑 `profile/default.json` 后重启。

## 每天怎么用

1. 今天：先看三件事，再看时间和收集箱。一句灵感回车就收下，不必马上变成待办。
2. 灵感只有四条路：转待办、写成文章、做一次、先放着。
3. 待办可以挂到本周的某个结果上。逾期的会留在「要看一眼」。同一条顺延满 5 次之后，只能做掉或删掉。
4. 晚上做日复盘：完成项是勾过的待办，你只处理没做完的、一个卡点，以及明天最多三件。
5. 周五做周复盘：完成、差距和卡点从这一周的记录里长出来，确认后写成下周的三个结果，并可以复制一份周报。
