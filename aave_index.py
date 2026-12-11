"""Read Aave V3 Base USDC normalized income at historical blocks."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from urllib.request import Request, urlopen

import pandas as pd

from market import DATA, read_json

RPC = "https://base-rpc.publicnode.com"
BLOCKS = "https://coins.llama.fi/block/base"
POOL = "0xA238Dd80C259a72e81d7e4664a9801593F98d1c5"
USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
DATA_SELECTOR = "0xd15e0053"  # getReserveNormalizedIncome(address)


def rpc(method, params):
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    request = Request(RPC, data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=25) as response:
        value = json.load(response)
    if "result" not in value or value["result"] is None:
        raise ValueError(f"{method}: {value.get('error', 'no result')}")
    return value["result"]


def snapshot(timestamp):
    with urlopen(f"{BLOCKS}/{int(timestamp.timestamp())}", timeout=20) as response:
        height = int(json.load(response)["height"])
    block = rpc("eth_getBlockByNumber", [hex(height), False])
    # Choose the latest block at or before the requested time.
    while int(block["timestamp"], 16) > timestamp.timestamp():
        height -= 1
        block = rpc("eth_getBlockByNumber", [hex(height), False])
    while True:
        next_block = rpc("eth_getBlockByNumber", [hex(height + 1), False])
        if int(next_block["timestamp"], 16) > timestamp.timestamp():
            break
        height += 1
        block = next_block
    block_time = int(block["timestamp"], 16)
    if timestamp.timestamp() - block_time > 15:
        raise ValueError(f"No nearby historical block for {timestamp}")
    calldata = DATA_SELECTOR + USDC[2:].lower().rjust(64, "0")
    raw = rpc("eth_call", [{"to": POOL, "data": calldata}, hex(height)])
    value = int(raw, 16)
    if value < 10**27:
        raise ValueError("Invalid reserve income index")
    return {
        "requested_timestamp": str(timestamp), "block": height,
        "block_timestamp": str(pd.Timestamp(block_time, unit="s", tz="UTC")),
        "block_hash": block["hash"], "normalized_income_ray": str(value),
    }


def compare(first, last, principal=10_000, gas_each=2):
    factor = Decimal(last["normalized_income_ray"]) / Decimal(first["normalized_income_ray"])
    return float((Decimal(principal) - Decimal(gas_each)) * factor
                 - Decimal(gas_each) - Decimal(principal))


def collect():
    root = DATA / "extension"
    manifest = read_json(root / "market_manifest.json")
    start, end = pd.Timestamp(manifest["start"]), pd.Timestamp(manifest["end"])
    timeline = list(pd.date_range(start, end.normalize(), freq="D")) + [end]
    chain_id = int(rpc("eth_chainId", []), 16)
    if chain_id != 8453:
        raise ValueError("RPC returned an unexpected chain")
    with ThreadPoolExecutor(max_workers=5) as executor:
        states = list(executor.map(snapshot, timeline))
    indexes = [int(row["normalized_income_ray"]) for row in states]
    if indexes != sorted(indexes):
        raise ValueError("Normalized income regressed")
    (root / "aave_index.json").write_text(json.dumps({
        "chain": "Base", "chain_id": chain_id, "pool": POOL, "asset": USDC,
        "rpc": RPC, "block_time_source": BLOCKS, "snapshots": states,
    }, indent=2) + "\n")
    print(f"{len(states)} historical blocks; passive Aave net PnL: {compare(states[0], states[-1]):.6f} USDC")


if __name__ == "__main__":
    collect()
