#!/usr/bin/env python3
"""
飞书多维表格 - 图片转链接 Skill

将附件字段中的图片上传到 imgbb 图床，将链接写入文本字段。
零外部依赖，仅使用 Python 标准库。
"""

import argparse
import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

CONFIG_DIR = Path.home() / ".feishu-bitable-skills"
CONFIG_FILE = CONFIG_DIR / "config.json"

# SSL context that works in most environments
SSL_CTX = ssl.create_default_context()


# ─── Configuration ───────────────────────────────────────────────


def load_config():
    if not CONFIG_FILE.exists():
        return {}
    with open(CONFIG_FILE) as f:
        return json.load(f)


def save_config(config):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    safe = {k: v for k, v in config.items() if k in (
        "auth_mode", "personal_base_token", "app_id", "app_secret", "imgbb_key"
    )}
    with open(CONFIG_FILE, "w") as f:
        json.dump(safe, f, indent=2, ensure_ascii=False)
    print(f"[OK] 配置已保存到 {CONFIG_FILE}")


# ─── URL Parsing ─────────────────────────────────────────────────


def parse_table_url(url):
    """从飞书多维表格 URL 中提取 app_token 和 table_id

    支持格式:
      https://xxx.feishu.cn/base/APP_TOKEN?table=TABLE_ID
      https://xxx.feishu.cn/base/APP_TOKEN/TABLE_ID
      https://xxx.larkoffice.com/base/APP_TOKEN?table=TABLE_ID
    """
    parsed = urlparse(url)
    path_parts = [p for p in parsed.path.split("/") if p]

    app_token = None
    table_id = None

    for i, part in enumerate(path_parts):
        if part == "base" and i + 1 < len(path_parts):
            app_token = path_parts[i + 1]
            if i + 2 < len(path_parts):
                table_id = path_parts[i + 2]
            break

    qs = parse_qs(parsed.query)
    if "table" in qs:
        table_id = qs["table"][0]

    if not app_token:
        raise ValueError(f"无法从 URL 中解析 app_token: {url}")
    if not table_id:
        raise ValueError(f"无法从 URL 中解析 table_id: {url}")

    return app_token, table_id


# ─── HTTP Helpers ────────────────────────────────────────────────


def api_request(url, headers=None, data=None, method=None):
    """发送 JSON API 请求"""
    if headers is None:
        headers = {}

    if data is not None and isinstance(data, (dict, list)):
        data = json.dumps(data).encode("utf-8")
        headers.setdefault("Content-Type", "application/json; charset=utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as resp:
            body = resp.read()
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                return {"_raw": body.decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        print(f"[FAIL] HTTP {e.code}: {error_body[:500]}")
        raise
    except urllib.error.URLError as e:
        print(f"[FAIL] 网络错误: {e.reason}")
        raise


def download_binary(url, headers=None):
    """下载二进制内容"""
    if headers is None:
        headers = {}
    headers.setdefault("User-Agent", "FeishuBitableSkill/1.0")
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120, context=SSL_CTX) as resp:
        return resp.read()


# ─── Auth ────────────────────────────────────────────────────────


def get_tenant_access_token(app_id, app_secret):
    """通过 app_id + app_secret 获取 tenant_access_token"""
    result = api_request(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        data={"app_id": app_id, "app_secret": app_secret},
    )
    token = result.get("tenant_access_token")
    if not token:
        raise ValueError(f"获取 tenant_access_token 失败: {json.dumps(result, ensure_ascii=False)}")
    return token


def get_auth_context(config):
    """根据鉴权模式返回 (api_base_url, auth_headers)"""
    mode = config.get("auth_mode")

    if mode == "token":
        pt = config.get("personal_base_token")
        if not pt:
            raise ValueError("PersonalBaseToken 未配置，请通过 --personal-base-token 提供")
        return "https://base-api.feishu.cn", {"Authorization": f"Bearer {pt}"}

    if mode == "app":
        app_id = config.get("app_id")
        app_secret = config.get("app_secret")
        if not app_id or not app_secret:
            raise ValueError("app_id / app_secret 未配置")
        token = get_tenant_access_token(app_id, app_secret)
        return "https://open.feishu.cn", {"Authorization": f"Bearer {token}"}

    raise ValueError("请指定鉴权模式: --auth-mode app 或 --auth-mode token")


# ─── Bitable API ─────────────────────────────────────────────────


def list_fields(api_base, app_token, table_id, headers):
    """获取表格所有字段"""
    url = f"{api_base}/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/fields"
    result = api_request(url, headers=headers)
    return result.get("data", {}).get("items", [])


def list_records(api_base, app_token, table_id, headers, page_size=200):
    """获取表格所有记录（自动分页）"""
    records = []
    page_token = None

    while True:
        params = {"page_size": str(page_size)}
        if page_token:
            params["page_token"] = page_token

        url = (
            f"{api_base}/open-apis/bitable/v1/apps/{app_token}"
            f"/tables/{table_id}/records?{urllib.parse.urlencode(params)}"
        )
        result = api_request(url, headers=headers)
        data = result.get("data", {})
        records.extend(data.get("items", []))

        if not data.get("has_more"):
            break
        page_token = data.get("page_token")

    return records


def update_record(api_base, app_token, table_id, record_id, fields, headers):
    """更新一条记录的字段"""
    url = (
        f"{api_base}/open-apis/bitable/v1/apps/{app_token}"
        f"/tables/{table_id}/records/{record_id}"
    )
    return api_request(url, headers=headers, data={"fields": fields}, method="PUT")


# ─── imgbb Upload ────────────────────────────────────────────────


def upload_to_imgbb(image_bytes, api_key, filename="image.png"):
    """上传图片到 imgbb，返回 URL"""
    b64 = base64.b64encode(image_bytes).decode("ascii")

    data = urllib.parse.urlencode({
        "key": api_key,
        "image": b64,
        "name": os.path.splitext(filename)[0],
    }).encode("utf-8")

    req = urllib.request.Request("https://api.imgbb.com/1/upload", data=data)

    try:
        with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as resp:
            result = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise ValueError(f"imgbb 返回 HTTP {e.code}: {body[:300]}")

    if result.get("success") and result.get("data", {}).get("url"):
        return result["data"]["url"]

    error_msg = result.get("error", {}).get("message", json.dumps(result, ensure_ascii=False)[:200])
    raise ValueError(f"imgbb 上传失败: {error_msg}")


# ─── Core Logic ──────────────────────────────────────────────────


def get_target_field_value(fields_data, target_field_name):
    """读取目标文本字段的值，返回纯文本字符串"""
    val = fields_data.get(target_field_name)
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, list):
        parts = []
        for item in val:
            if isinstance(item, dict):
                parts.append(item.get("text", ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return str(val).strip()


def process_table(config, app_token, table_id, source_field_name, target_field_name,
                  imgbb_key, separator=", ", skip_processed=True):
    """处理一个表格中的所有记录"""
    api_base, headers = get_auth_context(config)

    # 1. 验证字段
    fields = list_fields(api_base, app_token, table_id, headers)
    field_map = {f["field_name"]: f for f in fields}

    if source_field_name not in field_map:
        print(f"[FAIL] 源字段 '{source_field_name}' 不存在")
        print(f"  可用字段: {', '.join(field_map.keys())}")
        return 0, 0, 0

    src = field_map[source_field_name]
    if src.get("type") != 17:
        print(f"[FAIL] 源字段 '{source_field_name}' 不是附件类型（type={src.get('type')}，需要 17）")
        return 0, 0, 0

    if target_field_name not in field_map:
        print(f"[FAIL] 目标字段 '{target_field_name}' 不存在")
        print(f"  可用字段: {', '.join(field_map.keys())}")
        return 0, 0, 0

    # 2. 获取记录
    print(f"\n[...] 正在获取记录...")
    records = list_records(api_base, app_token, table_id, headers)
    print(f"[OK] 共 {len(records)} 条记录")

    # 3. 逐条处理
    processed = 0
    skipped = 0
    failed = 0

    for i, record in enumerate(records):
        record_id = record["record_id"]
        fields_data = record.get("fields", {})

        # 检查是否已处理
        if skip_processed:
            existing = get_target_field_value(fields_data, target_field_name)
            if existing:
                skipped += 1
                continue

        # 检查源字段是否有附件
        attachments = fields_data.get(source_field_name)
        if not attachments or not isinstance(attachments, list) or len(attachments) == 0:
            skipped += 1
            continue

        print(f"\n[{i+1}/{len(records)}] 记录 {record_id}（{len(attachments)} 个附件）")

        urls = []
        for j, att in enumerate(attachments):
            name = att.get("name", f"image_{j}.png")
            size = att.get("size", 0)

            # 获取下载地址
            download_url = att.get("tmp_url") or att.get("url")
            if not download_url:
                file_token = att.get("file_token")
                if file_token:
                    download_url = f"{api_base}/open-apis/drive/v1/medias/{file_token}/download"
                else:
                    print(f"  [{j+1}] {name}: 无下载链接，跳过")
                    continue

            if size > 10 * 1024 * 1024:
                print(f"  [{j+1}] {name}: {size/1024/1024:.1f}MB 超过 10MB 限制，跳过")
                continue

            try:
                # 下载
                print(f"  [{j+1}/{len(attachments)}] 下载 {name}...")
                dl_headers = {}
                if download_url.startswith(api_base):
                    dl_headers = dict(headers)
                image_data = download_binary(download_url, headers=dl_headers)

                # 上传到 imgbb
                print(f"  [{j+1}/{len(attachments)}] 上传到 imgbb...")
                url = upload_to_imgbb(image_data, imgbb_key, name)
                urls.append(url)
                print(f"  [OK] {url}")
            except Exception as e:
                print(f"  [FAIL] {name}: {e}")
                continue

        if urls:
            result_text = separator.join(urls)
            try:
                update_record(
                    api_base, app_token, table_id, record_id,
                    {target_field_name: result_text}, headers
                )
                processed += 1
                print(f"  [OK] 已写入 {len(urls)} 个链接")
            except Exception as e:
                print(f"  [FAIL] 写入失败: {e}")
                failed += 1
        else:
            if len(attachments) > 0:
                failed += 1

    print(f"\n{'='*50}")
    print(f"  本轮完成: 成功 {processed} | 跳过 {skipped} | 失败 {failed}")
    print(f"{'='*50}")
    return processed, skipped, failed


def do_list_fields(config, app_token, table_id):
    """列出表格所有字段"""
    api_base, headers = get_auth_context(config)
    fields = list_fields(api_base, app_token, table_id, headers)

    TYPE_NAMES = {
        1: "文本", 2: "数字", 3: "单选", 4: "多选", 5: "日期",
        7: "复选框", 11: "人员", 13: "电话", 15: "超链接",
        17: "附件", 18: "关联", 19: "查找引用", 20: "公式",
        21: "创建时间", 22: "修改时间", 23: "创建人", 24: "修改人",
        1001: "自动编号", 1002: "货币", 1003: "进度", 1004: "评分",
        1005: "地理位置",
    }

    print(f"\n{'字段名':<20} {'类型':<10} {'Field ID'}")
    print("-" * 60)
    for f in fields:
        type_id = f.get("type", 0)
        type_name = TYPE_NAMES.get(type_id, f"未知({type_id})")
        print(f"{f['field_name']:<20} {type_name:<10} {f['field_id']}")
    print()


# ─── CLI ─────────────────────────────────────────────────────────


def build_config_from_args(args, config):
    """将命令行参数合并到 config"""
    if args.auth_mode:
        config["auth_mode"] = args.auth_mode
    if args.personal_base_token:
        config["personal_base_token"] = args.personal_base_token
        config["auth_mode"] = "token"
    if args.app_id:
        config["app_id"] = args.app_id
    if args.app_secret:
        config["app_secret"] = args.app_secret
    if args.app_id or args.app_secret:
        config.setdefault("auth_mode", "app")
    if args.imgbb_key:
        config["imgbb_key"] = args.imgbb_key
    return config


def main():
    parser = argparse.ArgumentParser(
        description="飞书多维表格 - 图片转链接 Skill",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 授权码模式
  %(prog)s --table-url URL --source-field 图片 --target-field 链接 \\
    --imgbb-key KEY --auth-mode token --personal-base-token pt-xxx

  # 自建应用模式
  %(prog)s --table-url URL --source-field 图片 --target-field 链接 \\
    --imgbb-key KEY --auth-mode app --app-id cli_xxx --app-secret xxx

  # 循环模式（每 5 分钟检查一次）
  %(prog)s ... --loop --interval 300

  # 查看字段列表
  %(prog)s --table-url URL --auth-mode token --personal-base-token pt-xxx --list-fields
""",
    )

    parser.add_argument("--table-url", required=True, help="多维表格链接")
    parser.add_argument("--source-field", help="源附件字段名")
    parser.add_argument("--target-field", help="目标文本字段名")
    parser.add_argument("--imgbb-key", help="imgbb API Key")
    parser.add_argument("--separator", default=", ", help="链接分隔符（默认逗号空格）")

    auth = parser.add_argument_group("鉴权")
    auth.add_argument("--auth-mode", choices=["app", "token"], help="鉴权模式")
    auth.add_argument("--personal-base-token", help="PersonalBaseToken")
    auth.add_argument("--app-id", help="飞书应用 App ID")
    auth.add_argument("--app-secret", help="飞书应用 App Secret")

    run = parser.add_argument_group("运行控制")
    run.add_argument("--loop", action="store_true", help="启用循环模式")
    run.add_argument("--interval", type=int, default=300, help="循环间隔秒数（默认 300）")
    run.add_argument("--no-skip", action="store_true", help="不跳过已处理记录")
    run.add_argument("--list-fields", action="store_true", help="仅列出字段")
    run.add_argument("--save-config", action="store_true", help="保存鉴权到配置文件")

    args = parser.parse_args()

    # 合并配置
    config = build_config_from_args(args, load_config())

    # 保存配置
    if args.save_config:
        save_config(config)

    # 解析表格 URL
    try:
        app_token, table_id = parse_table_url(args.table_url)
    except ValueError as e:
        print(f"[FAIL] {e}")
        sys.exit(1)

    print(f"[OK] 表格: app_token={app_token}, table_id={table_id}")
    print(f"[OK] 鉴权模式: {config.get('auth_mode', '未设置')}")

    # 仅列出字段
    if args.list_fields:
        try:
            do_list_fields(config, app_token, table_id)
        except Exception as e:
            print(f"[FAIL] {e}")
            sys.exit(1)
        return

    # 验证必要参数
    if not args.source_field:
        print("[FAIL] 请指定源附件字段: --source-field 字段名")
        sys.exit(1)
    if not args.target_field:
        print("[FAIL] 请指定目标文本字段: --target-field 字段名")
        sys.exit(1)

    imgbb_key = config.get("imgbb_key")
    if not imgbb_key:
        print("[FAIL] 请提供 imgbb API Key: --imgbb-key YOUR_KEY")
        print("  免费注册: https://imgbb.com/")
        sys.exit(1)

    print(f"[OK] 源字段: {args.source_field}")
    print(f"[OK] 目标字段: {args.target_field}")

    if args.loop:
        print(f"[OK] 循环模式: 每 {args.interval} 秒执行一次")
        print(f"[OK] 按 Ctrl+C 停止\n")
        round_num = 1
        while True:
            print(f"\n{'='*50}")
            print(f"  第 {round_num} 轮 - {time.strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"{'='*50}")

            try:
                process_table(
                    config, app_token, table_id,
                    args.source_field, args.target_field,
                    imgbb_key, args.separator,
                    skip_processed=not args.no_skip,
                )
            except KeyboardInterrupt:
                print("\n[OK] 已停止")
                break
            except Exception as e:
                print(f"[FAIL] 本轮出错: {e}")

            print(f"\n[...] 等待 {args.interval} 秒...")
            try:
                time.sleep(args.interval)
            except KeyboardInterrupt:
                print("\n[OK] 已停止")
                break
            round_num += 1
    else:
        try:
            process_table(
                config, app_token, table_id,
                args.source_field, args.target_field,
                imgbb_key, args.separator,
                skip_processed=not args.no_skip,
            )
        except KeyboardInterrupt:
            print("\n[OK] 已中断")
        except Exception as e:
            print(f"[FAIL] {e}")
            sys.exit(1)


if __name__ == "__main__":
    main()
