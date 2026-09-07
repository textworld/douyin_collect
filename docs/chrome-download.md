# Chrome 式下载设计

## 为什么用 `.crdownload` + 原子重命名

参考 Chrome / Edge / Firefox 的下载行为：

1. **下载中**：文件以 `<name>.crdownload` 存在
2. **下载完成**：原子重命名为 `<name>.<ext>`

### 三个好处

#### 1. 不会让其他程序读到半截文件

在 `<final>.mp4` 出现之前，它根本不存在。`open("foo.mp4")` 会报 `FileNotFoundError`，而不是打开一个 50% 的文件然后 corrupt 播放器。

#### 2. 原子性

`os.replace()`（POSIX 上是 `rename(2)`）在同一文件系统下是原子操作——`O_EXCL` + `rename` 不会让任何观察者看到"旧文件被删除、新文件还没就绪"的中间状态。

#### 3. 中断可恢复 + 可观察

网络中断时留下 `.crdownload`，用户可以：
- 看到它就知道"上次没下完"
- 删掉它再重跑
- 用 `du` / `ls` 检查下载了多少

下次运行脚本时，启动检测会自动清理旧的 `.crdownload`（避免占空间），然后从头开始。

## 实现

```python
def download(url, save_path, progress=True):
    # 临时文件名
    temp_path = save_path.with_suffix(save_path.suffix + ".crdownload")
    # 如果上次留下的 .crdownload，先删
    if temp_path.exists():
        temp_path.unlink()

    r = requests.get(url, stream=True, timeout=30)
    r.raise_for_status()
    total = int(r.headers.get("content-length", 0))

    with temp_path.open("wb") as f:
        # 写临时文件...
        for chunk in r.iter_content(chunk_size=64 * 1024):
            f.write(chunk)
            # progress 打印...

    # 原子重命名
    os.replace(temp_path, save_path)
    return total, save_path.stat().st_size
```

## 为什么不"边写边 rename"或"边写边 sync"

我们用的是「写完 .crdownload → 一次 rename」的两步方案，不是一边写 .mp4 一边 sync。原因：

| 方案 | 风险 |
|---|---|
| 一边写 .mp4 | 其他程序可能看到半截文件 |
| 一边写 .mp4 + 频繁 fsync | 慢、损耗 SSD、复杂 |
| 写 .crdownload + 一次 rename | 简单、快、原生原子 ✓ |

最后一次 `os.replace()` 是「在 1 帧内、文件系统元数据层面」的瞬时切换——任何读到 `<final>.mp4` 的程序拿到的就是完整文件。
