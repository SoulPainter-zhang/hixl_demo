# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import json
import socket
import unittest

from hixl_hybrid.config import engine_address, engine_options, local_comm_res, parse_size, validate_ipv4
from hixl_hybrid.control import PHASES, expect_message, recv_message, send_message, synchronize


class FakeHixl:
    OPTION_BUFFER_POOL = "buffer_pool"
    OPTION_AUTO_CONNECT = "auto_connect"
    OPTION_LOCAL_COMM_RES = "local_comm_res"
    OPTION_GLOBAL_RESOURCE_CONFIG = "global_resource"


class ConfigTest(unittest.TestCase):
    def test_size_suffixes_and_bounds(self):
        self.assertEqual(parse_size("1GiB"), 1 << 30)
        self.assertEqual(parse_size("2MB"), 2_000_000)
        self.assertEqual(parse_size("4096"), 4096)
        for invalid in ("0", "1.5GiB", "bad"):
            with self.assertRaises(ValueError):
                parse_size(invalid)

    def test_endpoint_placement_and_json(self):
        appliance = json.loads(local_comm_res("appliance", "192.0.2.1"))
        server = json.loads(local_comm_res("server", "192.0.2.2"))
        self.assertEqual(appliance["endpoint_list"][0]["placement"], "host")
        self.assertEqual(server["endpoint_list"][0]["placement"], "device")
        self.assertEqual(appliance["version"], "1.3")
        with self.assertRaises(ValueError):
            validate_ipv4("::1")
        self.assertEqual(engine_address("192.0.2.1", 29000), "192.0.2.1:29000")

    def test_hybrid_is_opt_in_and_buffer_pool_disabled(self):
        options = engine_options(FakeHixl, "appliance", "192.0.2.1")
        resource = json.loads(options["global_resource"])
        self.assertIs(resource["roce_config"]["enable_host_device_hybrid"], True)
        self.assertEqual(resource["comm_resource_config.protocol_desc"], ["roce:host"])
        self.assertEqual(options["buffer_pool"], "0:0")
        self.assertEqual(options["auto_connect"], "0")


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.left, self.right = socket.socketpair()
        self.addCleanup(self.left.close)
        self.addCleanup(self.right.close)

    def test_round_trip_and_stage_check(self):
        send_message(self.left, {"event": "ready", "address": 0x1000})
        self.assertEqual(expect_message(self.right, "ready")["address"], 0x1000)
        send_message(self.left, {"event": "wrong"})
        with self.assertRaises(RuntimeError):
            expect_message(self.right, "ready")

    def test_oversized_or_empty_frames_are_rejected(self):
        self.left.sendall((0).to_bytes(4, "big"))
        with self.assertRaises(ValueError):
            recv_message(self.right)
        self.left.sendall((65537).to_bytes(4, "big"))
        with self.assertRaises(ValueError):
            recv_message(self.right)

    def test_remote_error_is_not_a_success_barrier(self):
        send_message(self.left, {"type": "error", "stage": "register_mem", "error": "MR rejected"})
        with self.assertRaisesRegex(RuntimeError, "register_mem"):
            synchronize(self.right, "connected")

    def test_four_phases_cover_both_initiators_and_operations(self):
        self.assertEqual([(phase[0], phase[1]) for phase in PHASES], [
            ("appliance", "WRITE"), ("appliance", "READ"),
            ("server", "WRITE"), ("server", "READ"),
        ])
        self.assertEqual(len({phase[2] for phase in PHASES}), 4)


if __name__ == "__main__":
    unittest.main()
