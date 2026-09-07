# History 设计

## 选 CSV 而不是 SQLite

| 维度 | CSV | SQLite |
|---|---|---|
| 可读性 | 任何编辑器、Excel、pandas 都能打开 | 需 sqlite3 CLI |
| 依赖 | 零 | 零（内置）但 schema 较重 |
| 迁移 | 改 header 就行 | schema migration 脚本 |
| 并发写 | 需要文件锁 | 内建事务 |
| 规模 | 几千行 OK | 百万级 OK |

**结论**：个人下载器规模（几千行），CSV 完胜。

## 文件位置

`~/.local/share/douyin-download/history.csv`（XDG 规范）。

## 字段

```python
HISTORY_FIELDS = [
    'aweme_id',         # 19 位抖音视频 ID
    'title',            # 视频标题（可能含 #、emoji、中英文）
    'method',           # 'tikhub' 或 'tiktok_parser'
    'source_url',       # 用户原始输入（短链/长链/分享文案）
    'parsed_url',       # TikHub 拿到的实际视频 CDN URL
    'output_path',      # 下载到本地的文件路径
    'size_bytes',       # 文件字节数
    'downloaded_at',    # ISO 8601 时间戳
    'tikhub_cost_usd',  # 单次费用（便于算总账）
]
```

## 原子写入

```python
def _save_history(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        w.writeheader()
        w.writerows(records)
    os.replace(tmp, path)  # 原子 rename
```

下载中断 / 系统崩溃时，要么旧文件还在、要么新文件完整——不会出现"半行 CSV"导致整个文件 parse 失败。

## Dedup 逻辑

```python
# 在调 TikHub 之前先 dedup
eager_aweme_id = _extract_aweme_id_eagerly(share_text)  # 不调 API
if eager_aweme_id and not args.no_history and not args.force:
    existing = _find_in_history(eager_aweme_id, _load_history(args.history_file))
    if existing and Path(existing["output_path"]).is_file():
        print("[=] 已在 history 中，跳过下载")
        return 0
    # 注意：history 命中但文件丢失 → 走正常下载
```

### 为什么"文件丢失也允许重下"

用户的本地文件可能因为：
- 手动 `rm` 删掉
- 磁盘清理
- 移动到其他目录

只要 `output_path` 指向的文件不存在，就重新下载——避免误判"已下载"。

## 清空 history 但保留文件

```bash
python3 douyin_download.py --purge-history
```

这是为了：用户想重新规划文件布局，但又不想真的删本地视频。CSV 清空后，下次跑同 ID 会重下到 `--output` 指定的位置。

## 列出 history

```bash
python3 douyin_download.py --list-history
```

## 不用 history

```bash
python3 douyin_download.py "..." --no-history  # 一次性下载
```

不会读也不会写 CSV。
