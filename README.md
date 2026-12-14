# HIXL 910B 一体机与 A2/A3 双向 RoCE demo

本仓用于在真实双机环境上联调以下 payload 路径：

```text
910B 一体机 HBM Tensor MR
  -> 一体机 Host RoCE NIC / QP
  -> RoCE 网络
  -> A2/A3 Device RoCE NIC / QP
  -> A2/A3 HBM Tensor MR
```

目标是不为 Tensor 增加 D2H/H2D 中转，由两端分别发起 READ 和 WRITE。TCP 仅交换 HBM 地址、阶段屏障和结果，不传 payload。当前每端、每连接限制为一个连续 HBM Tensor MR、一个 QP，大 Tensor 复用现有分片逻辑。

**这是可供上机联调的实验实现，不是生产可用实现。** 黄区曾在容器内以临时补丁完成 130↔15 的 8 MiB 四阶段全量校验，但该结果包含固定等待及 UT 过滤，不能视为本仓当前固定版本已经通过。当前版本已固化已确认的代码修复，READ 初始化和显式 NPU 同步不再需要固定 `sleep(1)`；仍需从全新目录完成 UT/ST 构建门禁和双机无等待复验。用户态 HIXL/HCOMM 无法补齐驱动缺失的 IOMMU、ATS/PASID 或 HBM 映射能力。MR 注册、TCP 建链或 QP 建链成功，都不能单独证明 RDMA 已能读写 HBM。HCOMM 的修改含既有 A2/A3 代码路径上的实验兼容补丁，不是适合直接上游合入的通用实现。

## 1. 仓库与版本

- [hixl](https://github.com/SoulPainter-zhang/hixl)，分支 `feature/host-device-hybrid-v1`：可选的 HOST/DEVICE RoCE endpoint 匹配、Device→Host 本地 8 字节 HBM 完成标志，以及 Host client 与 Device server 的默认端口对齐。
- [hcomm](https://github.com/SoulPainter-zhang/hcomm)，同名分支：Host/Device 描述符双向转换、28 字节 Host DTO 固定区、异常边界、双 MR 协商、真实 Device notify 创建与交换、910B builtin READ/WRITE 能力委派、直接链接 `libibverbs`、完整离线依赖准备、AArch64 聚合 UT 构建，以及 Host/Device 控制面、QP 分阶段日志和空 RA 函数防护；用于 910B Host CPU RoCE 与 A2/A3 Device RoCE 联调。
- [hixl_demo](https://github.com/SoulPainter-zhang/hixl_demo)：固定版本构建、安装、Python 双机 demo、日志采集。
- **HCCL 不改、不重编**；通过既有运行时接口使用替换后的 HCOMM。

`versions.env` 固定本次 HIXL/HCOMM 的完整 commit。两端必须使用相同的定制代码、CANN 基线和 C/C++ ABI。Hybrid v3 使用四块 48 字节定长内存描述符，body 固定为 205 字节（`4 + 4*48 + 1 + 2*4`），不再依赖 Host/Device 原生 `MemMsg` 的大小或 padding；Host DTO 固定区为 28 字节，包含两个 8 字节字符串长度字段，v2/v3 不能混跑。Host 导入 Device 的 64 位 legacy RDMA blob 时读取 `devAddr/lkey`；Device 导入 Host DTO 时先校验完整长度，再转成 Device 侧既有 33 字节 RDMA blob，Device 原生导出格式不变。打印或保存的 commit 只标识预期源码，不能证明当前安装的动态库就是由它构建的。

demo 默认设置 `HIXL_PACKAGE_VERSION=9.2.1`，匹配本次 CANN 9.2.1 联调基线；使用其他匹配源码的 CANN 基线时，构建前执行 `export HIXL_PACKAGE_VERSION=<实际版本>`。该变量只控制安装包版本元数据，不能消除源码或 ABI 不匹配。

## 2. 前提与风险

- 一体机：910B，只有 Host RoCE 数据网卡。
- 对端：A2/A3，使用 Device RoCE 数据网卡；两端 NPU 都安装匹配的 CANN、驱动、PyTorch 和 `torch_npu`。
- 两端 RoCE 的 GID、MTU、路由、PFC/ECN 等已正确配置。先在各自原生支持的场景验证 RoCE，再尝试跨 placement。
- 构建工具：`git cmake make gcc g++ python3 sha256sum curl patch pkg-config tar unzip getopt`，以及构建脚本实际调用的其他常规系统工具。
- 两端若 CPU 架构不同，必须分别在本机构建；只有 CPU 架构、CANN 和依赖环境一致时才复用 `.run` 包。
- HIXL 使用 `--host --pkg` 仅替换 Host 组件。A2/A3 设备已有的 ops、签名 HIXL 子包必须与源码周版本匹配；HCOMM 全量包及 Device 组件按原厂文档验签。本 demo 不会关闭或绕过签名校验。
- 安装会覆盖现有 HIXL/HCOMM 文件。操作前停止所有 NPU 任务，备份**版本完全匹配的原厂 HCOMM/HIXL `.run` 包**，并优先制作系统快照。先使用无生产任务的机器。

## 3. 构建、安装与恢复

在两台机器分别执行。**本轮不要复用容器内临时修改过的源码目录，也不要沿用旧的 `build_out`；从全新目录拉取本仓：**

```bash
git clone https://github.com/SoulPainter-zhang/hixl_demo.git hixl_demo_next
cd hixl_demo_next
export ASCEND_HOME_PATH=/usr/local/Ascend/ascend-toolkit/latest  # 按实际路径修改
# 非 root 默认安装根目录为 ${HOME}/Ascend；root 为 /usr/local/Ascend。
# 如果不同，显式设置 CANN_INSTALL_ROOT，不能设为 toolkit/latest 目录。
export CANN_INSTALL_ROOT=/usr/local/Ascend
bash scripts/preflight.sh
bash scripts/bootstrap.sh --with-tests
```

脚本会按 `versions.env` 拉取源码，并在任何构建前准备产品、UT 和 ST 共用的 HCOMM 完整依赖缓存。mockcpp Python 3 补丁及 large UT 的 no-PIC 补丁已入 HCOMM 仓，不再使用 0 字节占位文件；json、hcomm-utils、CANN cmake 及 UT/ST 依赖都按固定版本和 SHA256 校验。默认缓存目录是 `src/hcomm/third_party`，可用 `HCOMM_3RD_PARTY_PATH` 改为独立目录复用。首次准备依赖需要下载和校验多个包，请留足磁盘和时间。需要代理时通过环境提供 `http_proxy` / `https_proxy`（以及对应的 `no_proxy`），仓库不写死内部代理地址。

离线机器不能直接复用其他 CPU 架构的缓存。在相同 `x86_64` 或 `aarch64` 架构的联网机器上执行：

```bash
git clone --branch feature/host-device-hybrid-v1 --single-branch https://github.com/SoulPainter-zhang/hcomm.git hcomm
bash hcomm/scripts/download_3rd_party.sh --3rd_party=<缓存目录>
```

复制**整个缓存目录**到离线机器，再设置 `HCOMM_3RD_PARTY_PATH=<完整缓存目录>` 后运行 `bootstrap.sh`。不要只复制 `pkg` 子目录，也不要依赖构建过程中的临时下载。

如果源码目录已经有未提交或未跟踪文件，`bootstrap.sh` 会拒绝覆盖；请保留该目录用于审计，在新的 demo 目录重试。两端构建完成后，分别核对实际 `HEAD` 与 `versions.env` 中的完整 commit 一致：

```bash
git -C src/hcomm rev-parse HEAD
git -C src/hixl rev-parse HEAD
```

构建产物为：

```text
src/hcomm/build_out/cann-hcomm_<version>_linux-<arch>.run
src/hixl/build_out/cann-hixl_<version>_linux-<arch>.run
```

`--with-tests` 先编译 HCOMM UT/ST，再运行 HIXL C++ UT，最后生成安装包；任一阶段失败都不要安装。是否覆盖全部相关路径以项目实际测试清单为准。没有真实设备时应至少完成这一阶段，它仍不能替代双机联调。只有明确不需要本轮编译验证时，才可省略 `--with-tests` 执行 `bash scripts/bootstrap.sh`。

AArch64 的 `hccl_v2_utest` 将大量 UT 和产品对象聚合进一个可执行文件。本版仅为该 UT 主目标及其专用 gtest/mockcpp 静态库启用 `-mcmodel=large`，用于解决 `R_AARCH64_CALL26 relocation truncated to fit`。GCC 11/AArch64 不允许 large model 与 PIC 混用，因此 UT 目标及专用静态库显式使用 `-fno-PIC/-fno-PIE`，主可执行文件链接使用 `-no-pie`；共享库仍由 CMake 自动管理 PIC，不再经 `intf_llt_pub_base` 向 `hccl_llt.so` 传播 large/no-PIC 参数。mockcpp 源码中的 `-fPIC` 通过已入仓的 patch 替换；应用 patch 前统一源文件换行，避免上游 tar.gz 与 Git checkout 的换行差异。UT 静态库使用独立的 `*_ut_aarch64_large` 缓存，不读取旧的小代码模型构建，也不改变产品库编译参数。ST 直接复用源码根目录的 gtest 配置，不再重复定义另一套 target。UT 链接接口直接依赖 `ibverbs`。实际链接是否通过仍以本机 `bootstrap.sh --with-tests` 为准。

生成安装包后，`bootstrap.sh` 会执行 `bash <cann-hixl包> --version`，输出必须严格等于 `HIXL_PACKAGE_VERSION`（默认 `9.2.1`）。版本不匹配或输出多行 usage 时，脚本直接失败，禁止安装；不要通过修改安装元数据绕过 CANN 版本或 ABI 不匹配。

确认已停止 NPU 任务并备好原厂包/快照后安装：

```bash
HIXL_DEMO_CONFIRM_INSTALL=YES bash scripts/install.sh --apply
# 或构建并安装：
HIXL_DEMO_CONFIRM_INSTALL=YES bash scripts/bootstrap.sh --install
```

安装的 Python 模块位于 CANN 根目录下的 `cann/python/site-packages`，脚本已配置对应 `PYTHONPATH`。若 HIXL 安装失败，可能处于“HCOMM 已替换、HIXL 未替换”的部分安装状态，不要恢复业务任务。两端启动新进程前清除 `LD_PRELOAD`，确认 `libhcomm.so` 已直接链接 `libibverbs`，不再用预加载库掩盖缺失依赖：

```bash
unset LD_PRELOAD
HCOMM_LIB="${ASCEND_HOME_PATH}/lib64/libhcomm.so"  # 按实际安装路径确认该文件存在
ldd "${HCOMM_LIB}"
readelf -d "${HCOMM_LIB}" | grep -E 'NEEDED.*libibverbs'
```

`readelf` 应显示 `libibverbs` 的 `NEEDED` 项，`ldd` 不应出现 `not found`。安装完成后两端停止旧进程再启动全新进程，不复用旧监听或旧的容器内动态库。

自定义包卸载：

```bash
HIXL_DEMO_CONFIRM_INSTALL=YES bash scripts/install.sh --apply --rollback
```

**此命令只卸载本次自定义包，不保证恢复原厂文件。** 恢复时请按原厂文档重新安装之前备份、版本匹配的 HCOMM/HIXL 包，或者恢复系统快照，然后验证原生 Host/Host、Device/Device 及原有 HCCL 工作负载。

## 4. 网络参数与启动顺序

- `--local-ip` / `--peer-ip`：两端普通 Host 的管理 IP，用于 HIXL 控制和 demo 的 TCP 控制面；两端必须互通。
- `--nic-ip`：一体机填写 **Host RoCE IP**；A2/A3 填写 **Device RoCE IP**。
- 防火墙允许两端 HIXL TCP 端口 `29000`；一体机还监听 demo TCP `29100`。端口均可通过参数修改。Hybrid RoCE 的建链 socket 在配置端口为 0 时，Device server 与 Host client 分别选择 `60001`，并据此生成相同的 `channelName`，不是 Host client 从 server 响应继承；显式端口保持用户配置，不要为 Device client 另加监听。
- 先启动 appliance（监听 TCP 控制连接），再启动 server。两端都会调用 HIXL `connect()`，默认双向四阶段传输才是验收路径，单方向定位不能替代。

示例地址：一体机管理 IP `192.0.2.10`、Host RoCE IP `10.0.0.10`；A2/A3 管理 IP `192.0.2.20`、Device RoCE IP `10.0.1.20`。

一体机：

```bash
bash scripts/run_demo.sh \
  --role appliance --device 0 \
  --local-ip 192.0.2.10 --peer-ip 192.0.2.20 --nic-ip 10.0.0.10 \
  --bytes 8MiB 2>&1 | tee appliance.log
```

A2/A3：

```bash
bash scripts/run_demo.sh \
  --role server --device 0 \
  --local-ip 192.0.2.20 --peer-ip 192.0.2.10 --nic-ip 10.0.1.20 \
  --bytes 8MiB 2>&1 | tee server.log
```

先用默认 `8MiB` 验证。四个阶段全部输出 `RESULT` 和 `PASS full HBM verification` 后，再逐步测试 `256MiB`、`1GiB` 或业务 Tensor 尺寸，注意 HBM 容量：

1. 一体机 WRITE：一体机 HBM -> A2/A3 HBM。
2. 一体机 READ：A2/A3 HBM -> 一体机 HBM。
3. A2/A3 WRITE：A2/A3 HBM -> 一体机 HBM。
4. A2/A3 READ：一体机 HBM -> A2/A3 HBM。

每个阶段都在目的端 NPU 上全量校验所有字节。WRITE 由发起端填值、对端清零；READ 由对端填值、发起端清零，校验对象始终是接收端。每次比较前显式执行 `torch.npu.synchronize()`，不使用固定等待掩盖可见性问题。`effective_gbps` 是本次同步操作的有效吞吐，不是纯网卡带宽基准。默认操作超时为 120 秒、控制面超时为 300 秒，可用 `--timeout-ms` 和 `--control-timeout-s` 调整。

## 5. Python 调用关系

实际实现见 [peer.py](peer.py) 和 [config.py](hixl_hybrid/config.py)，只使用 HIXL 公共 Python API：

```python
engine = hixl.Hixl()
engine.initialize("本机管理IP:29000", options)
ret, handle = engine.register_mem(
    hixl.MemDesc(addr=tensor.data_ptr(), len=tensor.nbytes),
    hixl.MemType.MEM_DEVICE)
ret = engine.connect("对端管理IP:29000", timeout_in_millis=120000)

desc = hixl.TransferOpDesc(
    local_addr=tensor.data_ptr(), remote_addr=peer_hbm_address,
    len=tensor.nbytes)
ret = engine.transfer_sync(
    "对端管理IP:29000", hixl.TransferOp.WRITE,  # 或 READ
    [desc], timeout_in_millis=120000)
```

`options` 使用 `LocalCommRes version="1.3"`、相同的 `net_instance_id`，一体机声明 `roce:host`，A2/A3 声明 `roce:device`；通过 `roce_config.enable_host_device_hybrid=true` 显式开启跨 placement 匹配。原生匹配优先，开关默认关闭。demo 关闭 BufferPool 和 AutoConnect，保留 Tensor 引用直到 MR 注销，并依次调用 `disconnect()`、`deregister_mem()`、`finalize()`。

Tensor 的 HBM 地址通过 TCP 控制面交换；不要在程序中硬编码对端地址。READ/WRITE 都是发起端本地地址与对端 HBM 地址之间的直接操作。`len` 的单位是字节；示例使用 `tensor.nbytes`。实际 demo 创建 `torch.uint8` Tensor，因此 `peer.py` 中的 `numel()` 才与字节数相等，复制到其他 dtype 时必须改为 `nbytes`。

## 6. 联调判定与日志

两端分别运行：

```bash
bash scripts/preflight.sh
bash scripts/collect_logs.sh
```

将 `appliance.log`、`server.log` 和采集脚本输出的压缩包一起保留。日志可能包含 IP、设备序列号、路径及内核信息，分享前先检查脱敏。

本轮按以下顺序检查，不要跳过后续阶段：

1. 两端 HBM payload 注册成功，并且双向 `MemImport` 均成功；193 字节 legacy 描述符不得再触发 `std::bad_alloc`，Host DTO 不得再产生非法 `RmaMemType`。
2. 两端都有独立 8 字节 completion。Host 保留完整 32768 字节 flag MR，只在 wire 中发布首 8 字节；Host 的三个通知区分别使用独立 verbs MR，不走 `HrtRaMrReg`。Device 在构造 Hybrid 交换报文前通过真实 `notifyPool` 创建 `dataNotify_`，并交换其地址、长度和 notifyId；不再用空指针或 completion MR 替代 Device data notify。
3. Hybrid v3 body 为 205 字节，Host 控制面交换完成，两端 QP/Channel 进入 Ready，双向建链端口和 `channelName` 一致。
4. 默认四阶段均输出 `RESULT` 和 `PASS full HBM verification`。任何阶段失败都要保留两端完整日志和第一条新错误。

本轮 Host 日志包含 `[HybridHost][stage=...]`，Device 日志包含 `[HybridDevice][stage=...]`。新增 `[QpConnectAsync]` 和 `[HybridQp]` 日志用于细分 QP 建链。请保留两端同一时间段的完整日志，不要只截取最后一个报错：

- 最后停在 `IbvRegMr`：核对日志中的 PD、size、MR 和 `errno`，结合第一条 ERROR 判断是 Host 堆内存注册失败/阻塞，还是已经进入后续等待；不要预设本轮修复了 Host 阻塞。
- 最后停在 `SendHeader`、`RecvHeader`、`SendBody` 或 `RecvBody`：对照对端相应的发送/接收阶段，检查控制面报文长度、解析结果和第一条错误。这些日志用于定位，不代表控制面已经完成。
- `MissingSymbol` 或 `MissingQpStatusSymbol`：当前进程所需的 `RaQpConnectAsync` / `RaGetQpStatus` 函数对象为空，已返回网络错误而不是抛出 `bad_function_call`。本版在 `DlRaFunctionRdmaInit` / `DlRaFunctionSocketInit` 的每次符号解析处记录失败符号及 `dlerror()`，并记录实际加载的 `libra.so` 路径。请回看**第一条** `resolve symbol [...] failed` 日志，不能假定第一个失败点就是 QP 符号，也不应在 adapter 中再次 `dlopen/dlsym` 绕过初始化。
- 有 `DriverCall`、没有 `DriverReturn`：本次 `RaQpConnectAsync` 尚未返回，才应继续检查 RA/RS/驱动内部，保留该日志、驱动日志和线程栈。只有 `Enter` 而没有 `DriverCall` 时，还需检查是否在驱动调用前取消，以及实际加载的库是否为本轮新构建；不要修改超时或用 `LD_PRELOAD` 绕过。
- 已有 `DriverReturn`：记录 `ret` 和 `retryCount`。非 `SOCK_EAGAIN` 错误会立即返回；持续 `SOCK_EAGAIN` 才进入重试。`Complete` 表示驱动调用已返回成功，不等价于 QP 状态已 Ready。
- 持续出现 `[stage=QpStatus] pending` 或最终 `timeout`：提供 `raRet`、`qpStatus`、`qpHandle`、`fdHandle` 和 index，检查 GID、MTU、路由、PFC/ECN 及驱动状态。不得据此猜测 HBM MR 已成功读写。
- 两端 QP Ready 后，旧版 Host 还会发送并等待一个旧协议的同步字节，而 Device Hybrid 没有对应收发，存在确定的不对称。本版本在 Host 的 Hybrid 路径跳过该旧握手，保留原生 Host/Host 路径不变；Device 的 header/body 仍保留。此项仍需实机回归，不能当成 QP 驱动问题已修复。

按以下顺序定位：

| 现象 | 判定与下一步 |
| --- | --- |
| 初始化提示未知 Hybrid 配置 | 检查加载的 `hixl.__file__`，可能仍加载原厂模块或两端版本不一致。 |
| `register_mem(MEM_DEVICE)` 返回不支持/无效地址 | 第一道能力闸门失败。检查 Host RoCE 驱动是否有 HBM MR/DMA 映射支持；用户态代码无法绕过。 |
| MR 成功但 QP/报文协商失败 | 不视为传输成功。检查两端 commit、CANN ABI、双 MR 协商报文及 Device 包。 |
| 远端 MR 缺失、导入异常或地址解析失败 | 检查 legacy/DTO 编解码、Host 的 `devAddr/lkey`、Device 的 `addr/size/rkey`；确认两端使用本轮同一 commit，先收集第一条导入错误。 |
| QP 成功但 READ/WRITE 失败 | 检查 rkey/lkey、GID、MTU、PFC/ECN、DMA 映射和 Device 门铃。 |
| 传输超时、完成通知或校验失败 | 检查 8 字节 completion READ、TransferPool notify 地址、同 stream 任务顺序和 CQ 错误。 |
| 小尺寸成功、大 Tensor 失败 | 检查 Host `maxMsgSize_` 与 Device `RDMA_SEND_MAX_SIZE` 分片、MR 边界和超时。 |

本轮在 `HrtRaQpConnectAsync`、非阻塞 connect 和 QP 状态查询入口检查了空 RA 函数对象，阻塞 connect 的空 `needStop` 表示不取消，并增加了对应 UT。若新库仍出现 `bad_function_call`，先检查是否有 `MissingSymbol` / `MissingQpStatusSymbol`；再在**新进程启动前**用 gdb 设置 `catch throw`，异常停下后执行 `thread apply all bt full`，并提供两端第一条新错误及完整日志。不要靠增加延迟、忽略 bind、缩小已注册 MR 或吞异常继续试错。

本实现仍需实机验证 Host 直接注册/解注册 verbs MR 的驱动语义、Device 真实 `dataNotify_` 的通知语义、AICPU 对独立 HBM completion 的 READ，以及 HBM DMA 映射。不能用本机 Python 测试或编译结果替代这些验证。

**远端可见性仍是显式验收项。** 现有 Hybrid Device flag 初始化值为常量 `1`，Host 在 payload/fence 后 READ 该 flag 判断完成，并不是对端 NPU 产生的数据可见性应答。黄区旧结果仅证明“同步加约 1 秒等待”可通过，尚未分离两种操作的作用。本轮必须不添加固定 `sleep`，直接做四阶段全量校验；若仍有差异，需要保留首个不一致阶段和两端 CQ/Notify 日志，再修带超时的完成协议，而不是把等待藏回 HIXL。

HIXL `HccnConfTest` 已恢复完整 fixture，使用按进程隔离的测试配置和 fake link 查询，不依赖真实网卡。两个 `WithUb` 用例不能过滤：其堆破坏已按 ASAN 栈定位到 `hccl_stub` 全局 `g_last_channel_name` / `g_last_channel_desc` 的并发读写，当前实现给写入、重置和读取加锁，并为每个调用线程返回独立的 `channelName` 副本；`HcommChannelCreate` 的并发读取回归已加入。仍需在设备上通过 `--asan -j8` 复验，不能设置全局 `GTEST_FILTER`。IPv6/ST 环境能力用例只能按实际环境单独说明和跳过，不能借此过滤产品回归。

通过本 demo 后，还应回归原生 Host/Host、Device/Device、异常断链和多次初始化/释放，并做长时间及大 Tensor 压力测试。生产化还需另行评估多 MR、多 QP、版本协商、监控和安全隔离。
