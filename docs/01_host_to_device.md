# 一阶段：普通 Host RoCE 到 A2/A3 Device HBM

## 目标与边界

普通 x86/ARM 服务器只配置 Host RoCE 网卡，不安装 NPU；A2/A3 使用 NPU 的 Device RoCE。目标是从普通服务器的 Host 内存直接 RDMA READ/WRITE A2/A3 的 HBM，不在 A2/A3 上增加一次 Host 内存中转和 H2D/D2H payload 拷贝。

原生 HIXL 默认要求两端 RoCE Endpoint 的 placement 相同，所以不能只改 Python 参数实现。本仓的定制 HIXL 增加了显式 `roce_config.enable_host_device_hybrid=true`；HCOMM 用共享报文把 Host CPU verbs 与 Device TransportIbverbs 连接起来。

## 调用链

```text
Python hixl.Hixl
  -> HIXL EndpointMatcher：仅在显式开关下接受 HOST <-> DEVICE
  -> HCOMM HostCpuRoceChannel <-> AicpuTsRoceChannel / TransportIbverbs
  -> RoCE QP <-> RoCE QP
  -> Host pinned MR <-> A2/A3 HBM MR
```

- 普通服务器调用 `register_mem(MemDesc(host_address, length), MEM_HOST)`。
- A2/A3 调用 `register_mem(MemDesc(tensor.data_ptr(), length), MEM_DEVICE)`。
- 需要主动发起传输的一端调用 `connect(remote_engine)`。
- `WRITE` 是本地到远端，`READ` 是远端到本地；两端都发起则两端分别 `connect`。
- `transfer_sync` 的每个描述符必须完整落在双方已注册的 MR 内。

## 必要的验证

1. Host 内存必须按网卡驱动要求锁定、注册，不能假设普通 `malloc` 或匿名页可直接 RDMA。
2. 两端 CANN/HCOMM/HIXL 基线及 CPU ABI 必须匹配；Hybrid v3 的共享报文使用 48 字节定长内存描述符，不直接复制原生 C++ 对象；v2/v3 不能混跑。
3. 先测 8 MiB，再测大 Tensor；分别在两端检查目的地址内容。
4. 当前代码只提供一个共享 Hybrid 编解码实现和单 MR/单 QP 数据路径，不承诺多网口聚合或通用多 MR。

该阶段与二阶段共用链路协商和 QP 建链，但普通 Host 侧的数据 MR 是 Host 内存，不涉及 910B HBM。硬件直访是否可用最终由 MR 注册和真实 RDMA 完成事件判断。
