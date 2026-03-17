---
name: feishu-image-to-url
description: >
  飞书多维表格图片转链接。读取附件字段中的图片，上传到 imgbb 图床，将链接写入文本字段。
  支持单次执行和定时循环（自动处理新增记录）。
  支持两种鉴权：企业自建应用（app_id/app_secret）和 PersonalBaseToken（授权码）。
  Use when: 用户要将飞书多维表格中的图片转成链接、上传图片到图床、附件转URL。
  Triggers: "图片转链接", "image to url", "上传到图床", "附件转链接", "图片上传imgbb"
---

# 飞书多维表格 - 图片转链接

将多维表格附件字段中的图片上传到 imgbb 图床，链接写入文本字段。
零外部依赖（纯 Python 标准库）。

## 引导用户

执行前需要向用户确认以下信息：

### 1. 鉴权方式（二选一）

**方式 A：企业自建应用**
- 用户在 open.feishu.cn 有自建应用，且已将多维表格"添加为文档应用"
- 需提供：`app_id` + `app_secret`
- API 域名：`open.feishu.cn`

**方式 B：PersonalBaseToken（授权码）**
- 用户是表格所有者/管理员，在网页端生成授权码
- 需提供：`PersonalBaseToken`
- API 域名：`base-api.feishu.cn`

### 2. 必要参数

| 参数 | 说明 |
|------|------|
| 多维表格链接 | 浏览器地址栏复制 |
| 源附件字段名 | 包含图片的附件字段 |
| 目标文本字段名 | 写入链接的文本字段 |
| imgbb API Key | 免费注册：https://imgbb.com |

### 3. 可选参数

- 分隔符：多图链接的分隔方式（默认 `, `）
- 循环模式：定时检查新记录并自动处理
- 循环间隔：默认 300 秒

## 执行

### 授权码模式

```bash
python3 ~/.cursor/skills/feishu-image-to-url/scripts/image_to_url.py \
  --table-url "TABLE_URL" \
  --source-field "附件字段名" \
  --target-field "链接字段名" \
  --imgbb-key "IMGBB_API_KEY" \
  --auth-mode token \
  --personal-base-token "pt-xxx"
```

### 自建应用模式

```bash
python3 ~/.cursor/skills/feishu-image-to-url/scripts/image_to_url.py \
  --table-url "TABLE_URL" \
  --source-field "附件字段名" \
  --target-field "链接字段名" \
  --imgbb-key "IMGBB_API_KEY" \
  --auth-mode app \
  --app-id "cli_xxx" \
  --app-secret "xxx"
```

### 循环模式（自动处理新增记录）

添加 `--loop` 和可选的 `--interval`：

```bash
python3 ~/.cursor/skills/feishu-image-to-url/scripts/image_to_url.py \
  --table-url "TABLE_URL" \
  --source-field "附件字段名" \
  --target-field "链接字段名" \
  --imgbb-key "IMGBB_API_KEY" \
  --auth-mode token \
  --personal-base-token "pt-xxx" \
  --loop --interval 300
```

### 查看表格字段列表

```bash
python3 ~/.cursor/skills/feishu-image-to-url/scripts/image_to_url.py \
  --table-url "TABLE_URL" \
  --auth-mode token \
  --personal-base-token "pt-xxx" \
  --list-fields
```

## 完整参数

| 参数 | 必须 | 说明 |
|------|------|------|
| `--table-url` | 是 | 多维表格链接 |
| `--source-field` | 是* | 源附件字段名 |
| `--target-field` | 是* | 目标文本字段名 |
| `--imgbb-key` | 是* | imgbb API Key |
| `--auth-mode` | 是 | `app` 或 `token` |
| `--personal-base-token` | token模式 | PersonalBaseToken |
| `--app-id` | app模式 | 飞书应用 App ID |
| `--app-secret` | app模式 | 飞书应用 App Secret |
| `--separator` | 否 | 链接分隔符（默认 `, `） |
| `--loop` | 否 | 启用循环模式 |
| `--interval` | 否 | 循环间隔秒数（默认 300） |
| `--no-skip` | 否 | 不跳过已处理记录 |
| `--list-fields` | 否 | 仅列出字段，不执行 |
| `--save-config` | 否 | 保存鉴权到配置文件 |

*使用 `--list-fields` 时不需要

## 配置持久化

鉴权信息可保存到 `~/.feishu-bitable-skills/config.json`：

```bash
# 首次使用时加 --save-config 保存
python3 ... --auth-mode token --personal-base-token "pt-xxx" --imgbb-key "KEY" --save-config

# 之后无需再提供鉴权参数
python3 ... --table-url "URL" --source-field "图片" --target-field "链接"
```

## 处理逻辑

1. 遍历表格所有记录
2. 跳过目标字段已有内容的记录（视为已处理）
3. 读取源附件字段中的图片（通过 tmp_url 下载）
4. 逐个 base64 编码 → 上传到 imgbb
5. 将所有链接用分隔符拼接后写入目标字段
6. 超过 10MB 的图片自动跳过（imgbb 限制）

循环模式下，每轮只处理"目标字段为空"的新记录。
