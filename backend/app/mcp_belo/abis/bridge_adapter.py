"""Exact LayerZero V2 OFT ABI for TwinBridgeAdapter (quoteSend and send)."""

from __future__ import annotations

from typing import Any

SEND_PARAM_COMPONENTS: list[dict[str, str]] = [
    {"name": "dstEid", "type": "uint32"},
    {"name": "to", "type": "bytes32"},
    {"name": "amountLD", "type": "uint256"},
    {"name": "minAmountLD", "type": "uint256"},
    {"name": "extraOptions", "type": "bytes"},
    {"name": "composeMsg", "type": "bytes"},
    {"name": "oftCmd", "type": "bytes"},
]

MESSAGING_FEE_COMPONENTS: list[dict[str, str]] = [
    {"name": "nativeFee", "type": "uint256"},
    {"name": "lzTokenFee", "type": "uint256"},
]

MESSAGING_RECEIPT_COMPONENTS: list[dict[str, Any]] = [
    {"name": "guid", "type": "bytes32"},
    {"name": "nonce", "type": "uint64"},
    {
        "name": "fee",
        "type": "tuple",
        "components": MESSAGING_FEE_COMPONENTS,
    },
]

OFT_RECEIPT_COMPONENTS: list[dict[str, str]] = [
    {"name": "amountSentLD", "type": "uint256"},
    {"name": "amountReceivedLD", "type": "uint256"},
]

TWIN_BRIDGE_ADAPTER_ABI: list[dict[str, Any]] = [
    {
        "name": "quoteSend",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {
                "name": "_sendParam",
                "type": "tuple",
                "components": SEND_PARAM_COMPONENTS,
            },
            {"name": "_payInLzToken", "type": "bool"},
        ],
        "outputs": [
            {
                "name": "msgFee",
                "type": "tuple",
                "components": MESSAGING_FEE_COMPONENTS,
            }
        ],
    },
    {
        "name": "send",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "_sendParam",
                "type": "tuple",
                "components": SEND_PARAM_COMPONENTS,
            },
            {
                "name": "_fee",
                "type": "tuple",
                "components": MESSAGING_FEE_COMPONENTS,
            },
            {"name": "_refundAddress", "type": "address"},
        ],
        "outputs": [
            {
                "name": "msgReceipt",
                "type": "tuple",
                "components": MESSAGING_RECEIPT_COMPONENTS,
            },
            {
                "name": "oftReceipt",
                "type": "tuple",
                "components": OFT_RECEIPT_COMPONENTS,
            },
        ],
    },
]
