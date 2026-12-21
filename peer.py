#!/usr/bin/env python3
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import argparse
import json
import logging
import time

from hixl_hybrid.config import PLACEMENTS, ROLES, engine_address, engine_options, parse_size, validate_port
from hixl_hybrid.control import PHASES, open_control, recv_message, report_error, send_message, synchronize

LOG = logging.getLogger("hixl-hybrid")


def check_status(actual, operation: str) -> None:
    if actual != 0:
        raise RuntimeError(f"{operation} failed with HIXL status {actual}")


def validate_hello(message: dict, args, remote_engine: str) -> int:
    expected_role = "server" if args.role == "appliance" else "appliance"
    if message.get("version") != 1 or message.get("role") != expected_role:
        raise RuntimeError(f"unexpected peer hello: {message}")
    if message.get("engine") != remote_engine or message.get("size") != args.tensor_bytes:
        raise RuntimeError("peer engine or tensor size does not match local arguments")
    address = message.get("address")
    if not isinstance(address, int) or not 0 < address < (1 << 64):
        raise RuntimeError("peer supplied an invalid HBM address")
    return address


def verify_tensor(torch, tensor, value: int, phase: str, attempts: int = 20, wait_s: float = 0.1) -> None:
    # RDMA wire completion can precede visibility to local NPU reads by 60-200 ms.
    # Poll within a fixed bound so delayed data is accepted without hiding corruption.
    last_mismatches = -1
    for attempt in range(attempts):
        torch.npu.synchronize()
        if bool(torch.all(tensor == value).item()):
            if attempt == 0:
                LOG.info("PASS full HBM verification: phase=%s value=0x%02x bytes=%d", phase, value, tensor.numel())
            else:
                LOG.info("PASS full HBM verification after %d retries: phase=%s value=0x%02x bytes=%d",
                         attempt, phase, value, tensor.numel())
            return
        last_mismatches = int(torch.count_nonzero(tensor != value).item())
        LOG.info("HBM verification retry %d/%d at %s: %d bytes differ",
                 attempt + 1, attempts, phase, last_mismatches)
        if attempt + 1 < attempts:
            time.sleep(wait_s)
    raise RuntimeError(f"full HBM verification failed at {phase}: {last_mismatches} bytes differ")


def run(args) -> None:
    try:
        import torch
        import torch_npu  # noqa: F401
        import hixl
    except ImportError as exc:
        raise RuntimeError("torch, torch_npu and the rebuilt hixl Python module are required") from exc

    LOG.info("hixl module: %s", getattr(hixl, "__file__", "unknown"))
    torch.npu.set_device(args.device)
    remote_engine = engine_address(args.peer_ip, args.engine_port)
    local_engine = engine_address(args.local_ip, args.engine_port)
    engine = hixl.Hixl()
    handle = None
    connected = False
    control = None
    stage = "initialize"
    try:
        check_status(engine.initialize(local_engine, engine_options(hixl, args.role, args.nic_ip)), "initialize")
        tensor = torch.zeros(args.tensor_bytes, dtype=torch.uint8, device="npu")
        if not tensor.is_contiguous() or tensor.data_ptr() == 0:
            raise RuntimeError("the NPU tensor must be contiguous and have a nonzero HBM address")
        torch.npu.synchronize()
        LOG.info("allocated one contiguous HBM tensor: address=0x%x bytes=%d", tensor.data_ptr(), tensor.numel())

        stage = "register_mem"
        ret, registered_handle = engine.register_mem(
            hixl.MemDesc(addr=tensor.data_ptr(), len=tensor.numel()), hixl.MemType.MEM_DEVICE)
        check_status(ret, "register MEM_DEVICE")
        handle = registered_handle
        LOG.info("MEM_DEVICE registration call succeeded; RDMA access to HBM is not proven yet")

        stage = "control_handshake"
        control = open_control(args.role, args.local_ip, args.peer_ip, args.control_port, args.control_timeout_s)
        send_message(control, {
            "version": 1,
            "role": args.role,
            "engine": local_engine,
            "address": tensor.data_ptr(),
            "size": tensor.numel(),
            "nic_placement": PLACEMENTS[args.role],
        })
        remote_address = validate_hello(recv_message(control), args, remote_engine)

        stage = "connect"
        ret = engine.connect(remote_engine, timeout_in_millis=args.timeout_ms)
        if ret not in (hixl.SUCCESS, hixl.ALREADY_CONNECTED):
            raise RuntimeError(f"connect to {remote_engine} failed with HIXL status {ret}")
        connected = True
        synchronize(control, "connected")
        LOG.info("bidirectional HIXL initiation is ready: local=%s remote=%s", local_engine, remote_engine)

        for index, (initiator, operation, value) in enumerate(PHASES):
            phase = f"{initiator}_{operation.lower()}"
            stage = phase
            if args.role == initiator:
                if operation == "WRITE":
                    tensor.fill_(value)
                else:
                    tensor.zero_()
            else:
                if operation == "WRITE":
                    tensor.zero_()
                else:
                    tensor.fill_(value)
            torch.npu.synchronize()
            synchronize(control, f"phase_{index}_ready")
            elapsed = None
            if args.role == initiator:
                descriptor = hixl.TransferOpDesc(
                    local_addr=tensor.data_ptr(), remote_addr=remote_address, len=tensor.numel())
                start = time.perf_counter()
                check_status(engine.transfer_sync(
                    remote_engine, getattr(hixl.TransferOp, operation), [descriptor],
                    timeout_in_millis=args.timeout_ms), phase)
                torch.npu.synchronize()
                elapsed = time.perf_counter() - start
            verify_tensor(torch, tensor, value, phase)
            fields = {}
            if elapsed is not None:
                fields = {"seconds": elapsed, "effective_gbps": tensor.numel() / elapsed / 1e9}
            peer_result = synchronize(control, f"phase_{index}_done", **fields)
            result = peer_result if elapsed is None else fields
            print("RESULT " + json.dumps({
                "phase": phase,
                "direction": f"{initiator}_to_{'server' if initiator == 'appliance' else 'appliance'}"
                if operation == "WRITE" else
                f"{'server' if initiator == 'appliance' else 'appliance'}_to_{initiator}",
                "bytes": tensor.numel(),
                **result,
            }, sort_keys=True), flush=True)

        stage = "finished"
        synchronize(control, "finished")
        LOG.info("PASS all four bidirectional HBM-to-HBM transfers")
    except BaseException as exc:
        LOG.exception("failed at %s", stage)
        if control is not None:
            report_error(control, stage, exc)
        raise
    finally:
        if connected:
            try:
                ret = engine.disconnect(remote_engine, timeout_in_millis=args.timeout_ms)
                if ret != hixl.SUCCESS:
                    LOG.error("disconnect failed with HIXL status %s", ret)
            except Exception:
                LOG.exception("disconnect raised during cleanup")
            connected = False
        if handle is not None:
            try:
                ret = engine.deregister_mem(handle)
                if ret != hixl.SUCCESS:
                    LOG.error("deregister_mem failed with HIXL status %s", ret)
            except Exception:
                LOG.exception("deregister_mem raised during cleanup")
            handle = None
        try:
            engine.finalize()
        except Exception:
            LOG.exception("finalize raised during cleanup")
        if control is not None:
            try:
                control.close()
            except OSError:
                LOG.exception("control socket close failed during cleanup")


def parse_args():
    parser = argparse.ArgumentParser(description="Bidirectional 910B-host-RoCE to A2/A3-device-RoCE HIXL demo")
    parser.add_argument("--role", required=True, choices=ROLES)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--local-ip", required=True, help="local host management IP for HIXL/TCP control")
    parser.add_argument("--peer-ip", required=True, help="peer host management IP for HIXL/TCP control")
    parser.add_argument("--nic-ip", required=True, help="local RoCE NIC IP; DEVICE NIC IP on A2/A3")
    parser.add_argument("--engine-port", type=int, default=29000)
    parser.add_argument("--control-port", type=int, default=29100)
    parser.add_argument("--bytes", dest="tensor_bytes", type=parse_size, default=parse_size("8MiB"))
    parser.add_argument("--timeout-ms", type=int, default=120000)
    parser.add_argument("--control-timeout-s", type=float, default=300.0)
    args = parser.parse_args()
    if args.device < 0 or args.timeout_ms <= 0 or args.control_timeout_s <= 0:
        parser.error("device and timeouts must be positive")
    validate_port(args.engine_port)
    validate_port(args.control_port)
    if args.engine_port == args.control_port:
        parser.error("engine-port and control-port must differ")
    return args


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(parse_args())


if __name__ == "__main__":
    main()
