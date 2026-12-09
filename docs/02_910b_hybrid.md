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

## 预计开发周期（有真实双机环境后）

| 工作 | 预计人日 |
| --- | ---: |
| 双端编译、安装、MR 能力探测与最小链路 | 2–3 |
| 四方向传输、Notify、切片和异常联调 | 3–7 |
| A2/A3 回归、原生路径回归及压力测试 | 2–4 |
| 生产化（多 MR、多 QP、监控、版本兼容）另行评估 | 不在本 demo 内 |

首个可联调源码 demo 约需 3–5 人日；是否通过主要取决于 MR 能力和设备驱动。
