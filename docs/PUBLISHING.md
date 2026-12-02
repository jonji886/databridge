# 发布到 SkillHub

本项目通过 SkillHub CLI 发布。以下是**在本仓库实际验证过**的流程（2026-12-02）。

## 一次性准备（只有第一次需要）

### 1. 账号与实名

浏览器打开 <https://skillhub.cn> → 手机号验证码登录 → 右上角头像 → 个人中心 → **实名认证**（人脸核身）。

未完成实名**无法创建 API Token**，也无法发布。

### 2. 创建 API Token

个人中心 → 左侧 **API keys**（直链 `/dashboard/keys`）→ 「创建 API key」→ 命名（如 `MacBook`）→ 创建。

弹窗会**一次性**显示完整 Token，形如：

```
skh_4f3c2b1e9a8d7c6f5e4d3c2b1a09f8e7d6c5b4a39281706f5e4d3c2b1a09f8e
```

立刻复制保存。关掉弹窗就看不到了（只能删了重建）。

### 3. 安装 CLI

```bash
curl -fsSL https://skillhub.cn/install/install.sh | bash -s -- --cli-only
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
skillhub --version        # 本机验证为 2026.8.5
```

`--cli-only` 只装 CLI，不装预置技能集。

### 4. 登录

```bash
skillhub login --key skh_你的Token --host https://api.skillhub.cn
skillhub auth whoami      # 输出 userId / handle / role
```

Token 不要提交进仓库，也不要贴进聊天记录。

## 每次发布

```bash
# 1. 构建（会重新打包 core 到 scripts/_vendor，并生成 zip）
python3 tools/build_skill_dist.py

# 2. 本地格式校验
python3 tools/validate_skill.py dist/databridge --check-cli

# 3. 平台预检（只读，不发布）
skillhub publish dist/databridge --dry-run

# 4. 正式发布
skillhub publish dist/databridge --changelog "首次发布"
```

成功输出：

```
✓ Published: skillId=xxxxx status=pending_review
```

`pending_review` 是正常状态，审核通过后详情页才可见。

### 更新版本

1. 改 `skills/databridge/SKILL.md` 的 `version`（必须递增，SemVer）
2. 重建：`python3 tools/build_skill_dist.py`
3. `skillhub publish dist/databridge --changelog "修复 xxx，新增 yyy"`

`slug` 必须保持不变，否则会被当成新技能。

## frontmatter 要求（实测）

`skillhub publish --dry-run` 会**真的校验**下面这些，缺一个就退出码 1：

| 字段 | 必需 | 规则 |
|---|---|---|
| `slug` | ✅ | kebab-case（小写字母/数字/连字符），长度 2–128（CLI 报错文案一处写 3-128，实测 1 字符被拒） |
| `version` | ✅ | 合法 SemVer，如 `0.1.0` / `1.2.3` |
| `displayName` | ✅ | 展示名称，无格式限制 |
| `summary` | 建议 | 一句话简介 |
| `description` | 建议 | 详细说明；Agent 匹配主要靠它 |
| `tags` | 建议 | 字符串数组 |
| `license` | 建议 | 如 `Apache-2.0` |
| `iconUrl` | 可选 | 不填用默认占位图 |

实测拒绝样本（用于确认预检不是走过场）：

```
缺 slug          → Error: SKILL.md 缺少 slug
缺 displayName   → Error: SKILL.md 缺少 displayName
version: v1      → Error: version 不是合法 SemVer: v1
slug: Demo_Bad   → Error: slug 不合法（必须 kebab-case 3-128 char）: Demo_Bad
无 SKILL.md      → Error: 未找到 SKILL.md
```

### ⚠️ `--dry-run` 查不出文件类型问题

`--dry-run` **不上传文件**，只校验 metadata。服务端还会检查包内文件类型，问题只有在真正
`publish` 时才暴露。

实测遇到的第一个坑：

```
Error: 请求失败 (400): 不允许的文件类型: LICENSE
```

**无扩展名的文件会被拒**。所以构建脚本落地为 `LICENSE.md`（Apache-2.0 只要求随分发
附带许可证文本，不强制文件名）。打包前务必确认包内没有无扩展名文件。

### slug 按 namespace 隔离

`slug` 不需要全网唯一，只在你的 namespace 内唯一。同一 slug 可以被不同用户各自发布，
完整标识是 `@handle/slug`。所以不用担心别人先占了 `databridge`。

## 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| `401 invalid api key` | Token 失效或被删 | 重建 Token，重新 `skillhub login` |
| `403 请先完成实名认证` | 未实名 | 回浏览器完成人脸核身 |
| `409 slug 已被其他用户占用` | slug 全网唯一 | 改 `slug`，建议带前缀如 `你的handle-databridge` |
| `429 请求过于频繁` | 限频 | 等约 1 分钟 |
| `command not found: skillhub` | PATH 未生效 | `source ~/.zshrc`，或新开终端 |
| 发布成功但详情页 404 | 审核中 | 个人中心 → 我的 Skill 看状态 |

## 本项目当前的发布信息

| 项 | 值 |
|---|---|
| 完整标识 | `@user_c864635a/databridge` |
| skillId | `347802` |
| version | `0.1.0` |
| 发布账号 | userId 618531，handle `user_c864635a` |
| 首次发布 | 2026-12-02，`✓ Published: skillId=347802` |

### 审核期间下载会 404

发布成功后立刻 `skillhub install` 会看到：

```
info: resolved community skill (@user_c864635a/databridge), internal slug=databridge
Error: Download failed: HTTP 404
```

条目已存在（能解析到 namespace/slug），但下载接口在审核通过前不开放。**这是正常现象**，
不是发布失败。审核状态去网页「个人中心 → 我的 Skill」看。

### 后续更新

改 `SKILL.md` 的 `version` → 重建 → `skillhub publish dist/databridge --changelog "..."`，
`slug` 保持不变。

## 常见错误
