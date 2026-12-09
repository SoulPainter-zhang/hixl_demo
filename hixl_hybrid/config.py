# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# CANN Open Software License Agreement Version 2.0.

import ipaddress
import json

ROLES = ("appliance", "server")
PLACEMENTS = {"appliance": "host", "server": "device"}
MAX_TENSOR_BYTES = 1 << 40


def parse_size(value: str) -> int:
    text = value.strip().upper()
    units = (("GIB", 1 << 30), ("GB", 10**9), ("MIB", 1 << 20), ("MB", 10**6),
             ("KIB", 1 << 10), ("KB", 1000), ("B", 1))
    for suffix, multiplier in units:
        if text.endswith(suffix):
            text = text[:-len(suffix)]
            break
    else:
        multiplier = 1
    try:
        size = int(text) * multiplier
    except ValueError as exc:
        raise ValueError(f"invalid tensor size: {value}") from exc
    if not 1 <= size <= MAX_TENSOR_BYTES:
        raise ValueError(f"tensor size must be in [1, {MAX_TENSOR_BYTES}] bytes")
    return size


def validate_ipv4(value: str) -> str:
    address = ipaddress.ip_address(value)
    if address.version != 4:
        raise ValueError("this demo requires an IPv4 address")
    return str(address)


def validate_port(port: int) -> int:
    if not 1 <= port <= 65535:
        raise ValueError("port must be in [1, 65535]")
    return port


def engine_address(ip: str, port: int) -> str:
    return f"{validate_ipv4(ip)}:{validate_port(port)}"


def local_comm_res(role: str, nic_ip: str) -> str:
    if role not in ROLES:
        raise ValueError(f"unknown role: {role}")
    return json.dumps({
        "version": "1.3",
        "net_instance_id": "hixl-hybrid-demo",
        "endpoint_list": [{
            "protocol": "roce",
            "comm_id": validate_ipv4(nic_ip),
            "placement": PLACEMENTS[role],
        }],
    }, separators=(",", ":"))


def engine_options(hixl, role: str, nic_ip: str) -> dict:
    resource = {
        "comm_resource_config.protocol_desc": [f"roce:{PLACEMENTS[role]}"],
        "roce_config": {"enable_host_device_hybrid": True},
    }
    return {
        hixl.OPTION_BUFFER_POOL: "0:0",
        hixl.OPTION_AUTO_CONNECT: "0",
        hixl.OPTION_LOCAL_COMM_RES: local_comm_res(role, nic_ip),
        hixl.OPTION_GLOBAL_RESOURCE_CONFIG: json.dumps(resource, separators=(",", ":")),
    }
