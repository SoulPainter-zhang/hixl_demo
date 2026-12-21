# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import socket
import sys
import threading
import types
import unittest
from unittest import mock

import peer
from hixl_hybrid.control import PHASES, recv_message, send_message


class FakeTensor:
    def __init__(self, size):
        self.size = size
        self.value = 0

    def is_contiguous(self):
        return True

    def data_ptr(self):
        return 0x1000

    def numel(self):
        return self.size

    def fill_(self, value):
        self.value = value

    def zero_(self):
        self.value = 0

    def __eq__(self, other):
        return self.value == other

    def __ne__(self, other):
        return self.value != other


class FakeScalar:
    def __init__(self, value):
        self.value = value

    def item(self):
        return self.value


class FakeNpu:
    def set_device(self, device):
        pass

    def synchronize(self):
        pass


class FakeEngine:
    def __init__(self):
        self.calls = []
        self.transfers = []

    def initialize(self, local, options):
        self.calls.append("initialize")
        return 0

    def register_mem(self, desc, mem_type):
        self.calls.append("register")
        return 0, 0xAB

    def connect(self, remote, timeout_in_millis):
        self.calls.append("connect")
        return 0

    def transfer_sync(self, remote, operation, descriptors, timeout_in_millis):
        self.calls.append("transfer")
        self.transfers.append((remote, operation, descriptors[0].local_addr,
                               descriptors[0].remote_addr, descriptors[0].len))
        return 0

    def disconnect(self, remote, timeout_in_millis):
        self.calls.append("disconnect")
        return 0

    def deregister_mem(self, handle):
        self.calls.append("deregister")
        return 0

    def finalize(self):
        self.calls.append("finalize")


class FakeHixl:
    SUCCESS = 0
    ALREADY_CONNECTED = 1
    OPTION_BUFFER_POOL = "buffer_pool"
    OPTION_AUTO_CONNECT = "auto_connect"
    OPTION_LOCAL_COMM_RES = "local_comm_res"
    OPTION_GLOBAL_RESOURCE_CONFIG = "global_resource"
    MemType = types.SimpleNamespace(MEM_DEVICE="device")
    MemDesc = staticmethod(lambda addr, len: (addr, len))
    TransferOpDesc = staticmethod(lambda local_addr, remote_addr, len: types.SimpleNamespace(
        local_addr=local_addr, remote_addr=remote_addr, len=len))
    TransferOp = types.SimpleNamespace(READ="READ", WRITE="WRITE")


def control_peer(sock, local_role, size):
    hello = recv_message(sock)
    peer_role = "server" if local_role == "appliance" else "appliance"
    send_message(sock, {"version": 1, "role": peer_role,
                        "engine": "127.0.0.2:29000", "address": 0x4000, "size": size})
    for event in ["connected"] + [item for index in range(4) for item in
                                  (f"phase_{index}_ready", f"phase_{index}_done")] + ["finished"]:
        recv_message(sock)
        result = {"seconds": 0.001, "effective_gbps": size / 1e6} if event.endswith("_done") else {}
        send_message(sock, {"event": event, **result})
    sock.close()


class PeerTest(unittest.TestCase):
    def test_both_roles_use_public_api_and_cleanup_in_order(self):
        for role in ("appliance", "server"):
            with self.subTest(role=role):
                engine = FakeEngine()
                hixl = FakeHixl()
                hixl.Hixl = lambda: engine
                hixl.__file__ = "fake-hixl"
                torch = types.SimpleNamespace(
                    npu=FakeNpu(), uint8="uint8", zeros=lambda size, dtype, device: FakeTensor(size),
                    all=lambda value: FakeScalar(bool(value)), count_nonzero=lambda value: FakeScalar(0))
                args = types.SimpleNamespace(
                    role=role, device=0, local_ip="127.0.0.1", peer_ip="127.0.0.2",
                    nic_ip="192.0.2.1", engine_port=29000, control_port=29100,
                    tensor_bytes=4096, timeout_ms=1000, control_timeout_s=2.0)
                local, remote = socket.socketpair()
                local.settimeout(2)
                remote.settimeout(2)
                thread = threading.Thread(target=control_peer, args=(remote, role, 4096), daemon=True)
                thread.start()
                with mock.patch.dict(sys.modules, {
                        "torch": torch, "torch_npu": types.ModuleType("torch_npu"), "hixl": hixl}):
                    with mock.patch.object(peer, "open_control", return_value=local), \
                            mock.patch.object(peer, "verify_tensor") as verify:
                        verified_values = []
                        verify.side_effect = lambda torch, tensor, value, phase: verified_values.append(tensor.value)
                        peer.run(args)
                    expected_values = [value if operation == "WRITE" and role == initiator or
                                       operation == "READ" and role != initiator else 0
                                       for initiator, operation, value in PHASES]
                    self.assertEqual(verified_values, expected_values)
                    self.assertEqual(verify.call_count, 4)
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())
                self.assertEqual(engine.calls, ["initialize", "register", "connect"] +
                                 ["transfer"] * 2 + ["disconnect", "deregister", "finalize"])
                expected_operations = [operation for initiator, operation, _ in PHASES if initiator == role]
                self.assertEqual([(item[1], item[4]) for item in engine.transfers],
                                 [(operation, 4096) for operation in expected_operations])
                self.assertTrue(all(item[2:] == (0x1000, 0x4000, 4096) for item in engine.transfers))

    def test_verify_tensor_synchronizes_before_reading_hbm(self):
        npu = types.SimpleNamespace(synchronize=mock.Mock())
        torch = types.SimpleNamespace(npu=npu, all=mock.Mock(return_value=FakeScalar(True)))
        parent = mock.Mock()
        parent.attach_mock(npu.synchronize, "synchronize")
        parent.attach_mock(torch.all, "all")
        tensor = FakeTensor(4096)
        peer.verify_tensor(torch, tensor, 0x11, "appliance_write")
        self.assertEqual(parent.mock_calls, [mock.call.synchronize(), mock.call.all(tensor == 0x11)])

    def test_verify_tensor_retries_until_remote_write_is_visible(self):
        npu = types.SimpleNamespace(synchronize=mock.Mock())
        torch = types.SimpleNamespace(
            npu=npu,
            all=mock.Mock(side_effect=[FakeScalar(False), FakeScalar(True)]),
            count_nonzero=mock.Mock(return_value=FakeScalar(4096)))
        with mock.patch.object(peer.time, "sleep") as sleep:
            try:
                peer.verify_tensor(torch, FakeTensor(4096), 0x11, "appliance_write")
            except RuntimeError as exc:
                self.fail(f"delayed visibility was not retried: {exc}")
        self.assertEqual(torch.all.call_count, 2)
        self.assertEqual(npu.synchronize.call_count, 2)
        sleep.assert_called_once_with(0.1)

    def test_verify_tensor_bounded_poll_still_rejects_corrupt_data(self):
        torch = types.SimpleNamespace(
            npu=types.SimpleNamespace(synchronize=mock.Mock()),
            all=mock.Mock(return_value=FakeScalar(False)),
            count_nonzero=mock.Mock(return_value=FakeScalar(7)))
        with mock.patch.object(peer.time, "sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "7 bytes differ"):
                peer.verify_tensor(torch, FakeTensor(4096), 0x11, "appliance_write")
        self.assertEqual(torch.all.call_count, 20)
        self.assertEqual(sleep.call_count, 19)

    def test_initialization_and_registration_failures_still_finalize(self):
        for stage in ("initialize", "register"):
            with self.subTest(stage=stage):
                engine = FakeEngine()
                hixl = FakeHixl()
                hixl.Hixl = lambda: engine
                hixl.__file__ = "fake-hixl"
                if stage == "initialize":
                    engine.initialize = mock.Mock(return_value=7)
                else:
                    engine.register_mem = mock.Mock(return_value=(7, None))
                engine.deregister_mem = mock.Mock(side_effect=RuntimeError("cleanup failure"))
                engine.finalize = mock.Mock(side_effect=RuntimeError("cleanup failure"))
                torch = types.SimpleNamespace(
                    npu=FakeNpu(), uint8="uint8", zeros=lambda size, dtype, device: FakeTensor(size))
                args = types.SimpleNamespace(
                    role="appliance", device=0, local_ip="127.0.0.1", peer_ip="127.0.0.2",
                    nic_ip="192.0.2.1", engine_port=29000, control_port=29100,
                    tensor_bytes=4096, timeout_ms=1000, control_timeout_s=2.0)
                with mock.patch.dict(sys.modules, {
                        "torch": torch, "torch_npu": types.ModuleType("torch_npu"), "hixl": hixl}):
                    with mock.patch.object(peer, "open_control") as open_socket:
                        with self.assertRaisesRegex(RuntimeError, "HIXL status 7"):
                            peer.run(args)
                open_socket.assert_not_called()
                self.assertEqual(engine.deregister_mem.call_count, 0)
                engine.finalize.assert_called_once_with()

    def test_connect_failure_deregisters_and_closes_control(self):
        engine = FakeEngine()
        engine.connect = mock.Mock(return_value=7)
        hixl = FakeHixl()
        hixl.Hixl = lambda: engine
        hixl.__file__ = "fake-hixl"
        torch = types.SimpleNamespace(
            npu=FakeNpu(), uint8="uint8", zeros=lambda size, dtype, device: FakeTensor(size))
        args = types.SimpleNamespace(
            role="appliance", device=0, local_ip="127.0.0.1", peer_ip="127.0.0.2",
            nic_ip="192.0.2.1", engine_port=29000, control_port=29100,
            tensor_bytes=4096, timeout_ms=1000, control_timeout_s=2.0)
        local, remote = socket.socketpair()
        self.addCleanup(remote.close)
        send_message(remote, {"version": 1, "role": "server", "engine": "127.0.0.2:29000",
                              "address": 0x4000, "size": 4096})
        with mock.patch.dict(sys.modules, {
                "torch": torch, "torch_npu": types.ModuleType("torch_npu"), "hixl": hixl}):
            with mock.patch.object(peer, "open_control", return_value=local):
                with self.assertRaisesRegex(RuntimeError, "connect.*status 7"):
                    peer.run(args)
        self.assertEqual(engine.calls, ["initialize", "register", "deregister", "finalize"])
        self.assertEqual(local.fileno(), -1)


if __name__ == "__main__":
    unittest.main()
