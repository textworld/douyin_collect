# douyin-collect

下载抖音无水印视频的命令行工具。从分享文本、短链、长链、纯数字 `aweme_id` 都能解析。

## 特性

- **默认走 TikHub SDK**（每下 $0.001，海外国内都能用）
- **可选本地算法**（来自 ModelScope Studio `Genius-Society/tiktok_parser` 源码复刻，零费用但成功率低）
- **Chrome 式下载**：先存 `.crdownload`，完成后原子重命名为最终后缀
- **CSV 历史去重**：默认 `~/.local/share/douyin-download/history.csv`，已下载的 `aweme_id` 自动跳过（不调 API，省钱）
- **API key 三种提供方式**：`--api-key` 参数 / `~/.config/tikhub/key` 文件 / `TIKHUB_API_KEY` 环境变量
- **默认下载位置**：`~/Downloads/<aweme_id>.mp4`

## 安装

```bash
git clone https://github.com/textworld/douyin_collect.git
cd douyin_collect
pip install -r requirements.txt
```

## 配置 TikHub API key（默认模式必填）

去 [https://user.tikhub.io](https://user.tikhub.io) 注册拿到 key（注册送 $0.05 ≈ 50 次下载）。

**推荐：文件存储**（不进 shell history、不进 `/proc/<pid>/environ`）

```bash
mkdir -p ~/.config/tikhub
echo 'tk-你的key' > ~/.config/tikhub/key
chmod 600 ~/.config/tikhub/key
```

**环境变量**（兜底用）：

```bash
export TIKHUB_API_KEY='tk-你的key'
```

## 使用

```bash
# 完整分享文案（推荐，粘什么都行）
python3 douyin_download.py "6.41 复制打开抖音，看看【阿布档案的作品】教你何如两分钟入睡... https://v.douyin.com/21vrbWQIWXU/ 07/19 qeb:/ W@M.jc :5pm"

# 短链
python3 douyin_download.py "https://v.douyin.com/6BDPx7b91uQ"

# 长链
python3 douyin_download.py "https://www.douyin.com/video/7251234567890123456"

# 纯 aweme_id
python3 douyin_download.py "7251234567890123456"

# 指定输出文件
python3 douyin_download.py "https://v.douyin.com/xxx" --output ~/Movies/cool.mp4

# 指定输出目录（默认文件名仍是 <aweme_id>.mp4）
python3 douyin_download.py "https://v.douyin.com/xxx" --output-dir ~/Videos/douyin

# 强制重下（忽略 history）
python3 douyin_download.py "https://v.douyin.com/xxx" --force

# 一次性下载，不写入 history
python3 douyin_download.py "https://v.douyin.com/xxx" --no-history

# 列出所有已下载
python3 douyin_download.py --list-history

# 清空 history（不删文件）
python3 douyin_download.py --purge-history

# 强制本地算法（不调 SDK，零费用，但经常失败）
python3 douyin_download.py "https://v.douyin.com/xxx" --method tiktok_parser
```

## CLI 参数

```
positional:
  share                  分享文本 / URL / 纯 aweme_id

options:
  --output, -o PATH      输出文件完整路径（默认 ~/Downloads/<aweme_id>.mp4）
  --output-dir DIR       输出目录（默认文件名仍是 <aweme_id>.mp4）
  --method {tikhub,tiktok_parser}
                         解析策略（默认 tikhub）
  --quiet, -q            不打进度条
  --api-key KEY          临时传 key（最高优先级）
  --key-file PATH        key 文件路径（默认 ~/.config/tikhub/key）
  --history-file PATH    history CSV 路径（默认 ~/.local/share/douyin-download/history.csv）
  --force                忽略 history，强制重下
  --no-history           不读不写 history
  --list-history         列出所有下载记录后退出
  --purge-history        清空 history（交互式确认）
```

## 工作原理

```
用户输入 (share text / URL / aweme_id)
        │
        ▼
1. 提取候选（URL 或数字 ID）
        │
        ▼
2. 预先抽 aweme_id（不调 API），查 history 去重
   ├─ 命中 + 文件存在 → 跳过下载（不调用 API，省钱）
   └─ 未命中或文件丢失 → 继续
        │
        ▼
3. 解析无水印 URL
   ├─ 默认：TikHub SDK（douyin_web.fetch_one_video, $0.001/次）
   └─ 可选：--method tiktok_parser（本地算法）
        │
        ▼
4. Chrome 式下载
   ├─ 写到 <final>.crdownload
   └─ 成功后原子重命名为 <final>.<ext>
        │
        ▼
5. 追加记录到 history CSV
```

详见 [docs/algorithm.md](docs/algorithm.md)。

## 测试

```bash
pip install pytest
pytest tests/
```

## 项目结构

```
douyin_collect/
├── README.md                  本文件
├── LICENSE                    MIT
├── pyproject.toml             现代 Python 项目配置
├── requirements.txt           依赖
├── .gitignore
├── douyin_download.py         CLI 主程序（单文件，~660 行）
├── tests/                     单元测试
│   ├── test_extract.py
│   ├── test_history.py
│   └── test_path.py
├── references/                外部资源笔记
│   ├── tiktok-parser-source.md    ModelScope 源码笔记
│   └── tikhub-api.md              TikHub API 笔记
├── docs/                      设计文档
│   ├── algorithm.md
│   ├── chrome-download.md
│   └── history.md
└── reference/                 ModelScope Studio 抓下来的源码（CC-BY-NC-ND）
    ├── app.py
    └── requirements.txt
```

## 跟 pi skill 的关系

[`~/.pi/agent/skills/douyin-download/scripts/douyin_download.py`](../) 是这个仓库 `douyin_download.py` 的符号链接，方便 pi 始终用最新版本。本仓库是这个项目的唯一 source of truth。

## License

MIT（脚本本身）。`reference/` 目录里的 ModelScope 源码是 CC-BY-NC-ND，仅作为参考资料。
