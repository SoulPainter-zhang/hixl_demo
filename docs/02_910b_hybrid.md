# 二阶段：无 Device RoCE 的 910B 一体机到 A2/A3

## 数据路径

```text
910B HBM Tensor MR
  -> 一体机 Host RoCE NIC / QP
  -> RoCE fabric
  -> A2/A3 Device RoCE NIC / QP
  -> A2/A3 HBM Tensor MR
```

payload 路径不增加 D2H/H2D。`torch.npu` 只负责在各自 HBM 上填充和校验，TCP 控制面不传 payload。少量 Notify MR 属于同步控制，不是 Tensor 中转。

## 改动范围

- **HIXL**：受控的跨 placement RoCE 匹配；原生匹配优先，默认关闭 Hybrid。
- **HCOMM base_comm**：允许 910B 创建 Host CPU RoCE Endpoint；统一双端报文；复用 HIXL 已注册的 MR，不重复注册/注销用户 HBM。
- **HCOMM legacy**：仅对现有 A2/A3 `TransportIbverbs` 增加 Hybrid 协议兼容；原生 Device/Device 不发送新协商报文。
- **HCCL**：不改、不重编。运行时通过既有动态加载接口使用替换后的 HCOMM。

每端每连接限制为一个连续 HBM MR、一个 QP。大 Tensor 仍复用现有切片逻辑，不需要把 Tensor 拆成多个 MR。双端必须使用相同定制版本；共享 Hybrid v3 报文采用 48 字节定长内存描述符，避免 Host/Device 原生结构体大小和 padding 差异，v2/v3 不兼容。

## 最重要的可行性闸门

代码不能直接证明“一体机 Host 网卡支持注册 910B Device VA/HBM”。`register_mem(MEM_DEVICE)` 最终需要走到网卡驱动的 MR 注册：

- **注册成功**：再检查 QP 建链、双向 READ/WRITE、全量数据校验和完成队列状态。
- **注册失败且报不支持/无效地址**：说明当前驱动/硬件缺少所需 IOMMU、ATS/PASID 或 HBM 直接映射能力；仅修改 HIXL/HCOMM 不能补齐。
- **注册成功但 RDMA 失败**：再检查 DMA 地址映射、访问权限、lkey/rkey、GID、MTU、PFC/ECN 以及 Device QP 的门铃和通知路径。

因此本仓提供的是可上机判定的实验实现，不是已完成的硬件兼容性认证。若设备不支持 Host NIC 直接注册 HBM，需要网卡/NPU 驱动或固件支持，不能声称仅靠用户态软件就能绕过。

## 当前实现与验收边界

- Hybrid 报文仍固定为 205 字节，使用四个 48 字节内存描述符。A2/A3 Device 在建链时必须通过真实 `notifyPool` 创建并交换 `dataNotify_`；completion MR 不再充当该通知资源。910B builtin READ/WRITE 直接委托给 Channel，由实际实现决定是否支持，不再被 950/960 型号门槛提前拒绝。
- RA 初始化逐个打印缺失符号与 `dlerror()`，同时记录实际 `libra.so` 路径。若初始化失败，以第一条符号错误为准，不在 adapter 中再次动态加载作为兜底。
- AArch64 large UT 及专用 gtest/mockcpp 使用 `-mcmodel=large -fno-PIC -fno-PIE`，可执行文件链接 `-no-pie`；共享库继续由 CMake 管理 PIC，普通产品构建保留 `-fPIC`。UT 接口链接 `ibverbs`，ST 复用根目录 gtest 配置。
- READ 由对端填值、发起端清零，WRITE 反之；demo 校验前显式 `torch.npu.synchronize()`，不使用固定 sleep。当前 flag READ 仍是常量读取，不足以单独证明对端 HBM 可见性，需无 sleep 实机复验。
- 黄区临时容器补丁曾通过 8 MiB 四阶段，但包含固定等待和 UT 过滤。本固定版本仍须通过 fresh UT/ST 门禁及四阶段全量校验后才能宣称通过；`WithUb` 的堆破坏需以 ASAN 首个错误栈继续定位，禁止过滤。


| 工作 | 预计人日 |
| --- | ---: |
| 双端编译、安装、MR 能力探测与最小链路 | 2–3 |
| 四方向传输、Notify、切片和异常联调 | 3–7 |
| A2/A3 回归、原生路径回归及压力测试 | 2–4 |
| 生产化（多 MR、多 QP、监控、版本兼容）另行评估 | 不在本 demo 内 |

首个可联调源码 demo 约需 3–5 人日；是否通过主要取决于 MR 能力和设备驱动。
