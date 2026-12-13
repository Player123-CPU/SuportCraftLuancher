# main.py 优化说明（两轮，未发布）

原始文件：`main.py.orig`（650,955 字节 / 15,563 行）
第一轮后：`main.py.round1`（663,526 字节）
最终文件：`main.py`（约 672,000 字节）

差异文件：
- `changes.diff` —— 第一轮（orig → round1），890 行 / 31 个变更块
- `changes_round2.diff` —— 第二轮（round1 → final），501 行 / 18 个变更块

---

## 第一轮：性能 + 正确性（19 项）

### 下载链路
1. **`_rate_throttle` 锁内 sleep → 锁外**。8 线程并发限速实测 13.9s → 8.1s（提速 1.7x）。
   旧实现在持锁状态下 sleep，把所有分片线程强行串行化。
2. **`_remote_size` 统一用 `Range: bytes=0-1` GET**。旧实现先发 HEAD，若服务端
   HEAD 返回 200 且不带 Content-Length 就误判"不支持 Range"，导致整个分片能力被关掉。
3. **`_segment_download` 改 `as_completed`**。旧 `ex.map` 按提交顺序返回，第一个慢分片
   会卡住后面所有分片的进度回调；同时 `shutdown(wait=False, cancel_futures=True)` 避免取消时干等。
4. **分片切分改「商 + 余数」**。旧算法 `size // segments` 固定步长，余数全压最后一片
   （1003/8 → `[125×7, 128]`）；新算法 `[126×3, 125×5]`，片长差 ≤ 1。
5. **进度累加改为本地计数 + 每 1MB 刷一次**。旧实现每个 chunk 都要抢一次全局锁。
6. **合并阶段加 `merged` 标志**。旧代码在合并失败时也删分片目录，等于把已下载的数据全丢。
7. **`_report` 锁内取快照、锁外回调**，避免 GUI 线程回调期间持锁。
8. **`_stream_download` 续传进度修正**。`expected` 改名 `remaining`/`total`，
   修正断点续传时进度条跳变、以及"慢源早退"条件永远不成立的 bug。
9. **`_install_forge_like` 加产物校验**。安装器返回 0 但没生成版本目录时不再静默成功。

### 界面与 IO
10. **`dir_size` 改 `os.scandir` 递归**。实测 7.0~9.2x 提速（106ms → 11.6ms）。
11. **`normalize_search_query` 加首字预筛**。按 `SEARCH_ALIASES` 原始顺序遍历 + `zh[0] in seen_chars`，
    与旧实现逐条等价（11 组用例全过）。
12. **批量图标加载 `IconBatchLoader`**。旧实现每张卡片 new 一个 QThread（20 卡 = 20 线程 + 20 次 TLS），
    改为单线程 + 内部 4 路并发，复用 `HTTP_SESSION`。
13. **`resource_card_qss()` 按主题缓存**。旧实现每张卡片编译一次 QSS。
14. **版本管理页尺寸统计移出主线程**（`_start_version_size_scan`），逐个回填。
15. **设置页空间统计移出主线程**（`_SpaceScanThread`）。
16. **`find_java_executable` 加 TTL 缓存**（`_JAVA_EXE_CACHE` / 300s），Java 安装后主动失效。
17. **`closeEvent` 补齐线程收尾**：`icon_batch_thread` / `ver_size_thread` / `space_scan_thread`。
18. **`_apply_enchants` 删除无用变量**；**`_install_forge_like` 删除函数内重复 import**。

---

## 第二轮：卡顿点 + 跨平台 bug（12 项）

### AI 面板流式输出（最大收益）
1. **`_on_chunk` 不再每个 token 全量重绘**。旧实现每收到一个 token 就 `_render()`：
   整段对话重新转义、拼 HTML、`setHtml` 全量重排。2000 字回答有上千个 token，
   等于上千次全量重排，越聊越卡。
   - 新增 `_bubble_html(role, text)` 抽出单条气泡渲染
   - `_render()` 只在发送/完成/出错时全量重绘
   - `_render_stream()` 用 QTimer 节流到 ≈15fps（66ms）
   - `_flush_stream()` 只重建最后一条气泡
   - `_stop_stream_timer()` 在 `_on_done` / `_on_failed` 里先停表再全量重绘
2. **`_on_chunk` 改用 list 累积**（`self._stream_parts`），消除 `s += piece` 的 O(n²) 拼接。
3. **`_flush_stream` 缓存历史气泡 HTML**（`_stream_head_cache`）。历史部分不会变，
   缓存后每个节流周期只渲染最后一条，长对话不再线性变慢。

### 存档管理（第二处卡死点）
4. **`list_worlds` 改 scandir + 一次遍历**。旧实现对每个世界目录都 `(d / "level.dat").exists()`
   各查一次磁盘；改为一次 `os.scandir` 拿到目录项，再只对候选目录检查。
5. **`list_regions` 的 `rglob("region")` 改有界 scandir 遍历**（深度 4）。
   旧实现对整个世界目录做全树递归，存档一大就是数秒；新实现只沿目录树走到第 4 层，
   且命中 `region` 后不再深入。已用测试验证与 `rglob` 结果集完全一致
   （主世界 / DIM-1 / DIM1 / `dimensions/minecraft/*/region` 全部覆盖）。
6. **新增 `SaveWorldScanThread`**：`list_worlds` + 首个世界的 `list_regions`
   一起在后台算完再回填 UI，扫描期间显示"正在扫描存档…"。
7. **`_save_load_world(preloaded_regions=...)`**：切换世界时复用扫描线程算好的区块表，
   不再重复 `rglob`。同时兼容 `currentIndexChanged` 传入的 int 参数。
8. **`_save_scan_thread` 登记进 `closeEvent`**，关闭窗口时先 `requestInterruption()` 再收尾。

### 备份（含一个真实的 Windows bug）
9. **`_backup_disk_usage` 改 scandir 递归**，省掉 `rglob` 的路径对象构造。
10. **修复 `st_blocks` 在 Windows 上不存在导致的崩溃**。原实现 `st.st_blocks` 在
    Windows 上直接抛 `AttributeError`，而 `create_snapshot` 里会调用它统计
    `disk_bytes` —— 也就是说**在 Windows 上创建快照会整个失败**。
    新增 `_stat_disk_bytes(st)`：有 `st_blocks` 用 `blocks * 512`，否则回退 `st_size`。
11. **修复硬链接去重在 Windows 上失效**。Windows 的 `stat` 不填 `st_ino`（恒为 0），
    原实现用 `(st_dev, st_ino)` 去重会把所有文件当成同一个 inode，统计直接归零。
    新增 `_backup_file_key(st, path)`：inode 可用时按 inode，不可用时按路径。
12. **`create_snapshot` 消除重复 stat**。旧代码对 `src` 和 `psrc` 各调两次 `stat`，
    改为各一次 `pst = psrc.stat()` / `sst = src.stat()`。

### 其他
13. **`ResourceCard.set_icon` 避免二次 `SmoothTransformation`**（`_on_icon_bytes` 已经缩放过一次）。
14. **删除死代码 `nav_items`**（13 组字符串 + 列表，构建后从未使用）。
15. **`_save_export_region` 加空维度防护**，避免 `data["dir"]` 抛 TypeError。

---

## 验证方式

PySide6 在当前环境装不上（体积大 + 网络受限），因此无法做 GUI 冒烟测试，
改用三层无 GUI 验证：

| 文件 | 覆盖内容 | 结果 |
|---|---|---|
| `test_core.py` | 分片均分、`dir_size` 正确性+性能、搜索词与旧实现逐条等价、限速器并发、`list_worlds`/`list_regions` 与旧实现等价、备份占用统计跨平台 | **ALL PASSED** |
| `test_download.py` | mock HTTP 端到端：多分片、Range 回退、断点续传、进度不跳变、失败保留分片、幂等 | **ALL PASSED** |
| `test_structure.py` | AST 结构校验：新增符号已定义、方法自洽、线程名已登记、AI 面板不再全量重绘、存档扫描不在主线程 | **ALL PASSED** |
| `pyflakes` | 未定义名 / 未使用变量 | 仅剩 1 处无害的 `except ... as e` |

实测数据（本机）：
- 限速器 8 线程：**13.9s → 8.1s**
- `dir_size`：**106.5ms → 11.6ms（9.2x）**
- 分片均衡：`[125×7,128]` → `[126×3,125×5]`（片长差 3 → 1）

---

## 未做 / 建议后续

- `_backup_collect` 目前返回 `(rel, src, size)` 三元组，每次比较仍要 `stat`。
  改成四元组带上 `mtime_ns` 可以再省一轮 syscall，但会改动 3 处调用方，
  收益不如前面几项明显，暂缓。
- `list_playerdata` / `read_player` 仍在主线程（读 NBT 通常只有几十 KB，
  实测无明显卡顿），如果遇到超大玩家数据可以再挪到后台。
- 未做任何发布动作：没有 commit、没有 push、没有打 tag。
