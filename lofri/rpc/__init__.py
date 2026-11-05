"""RPC package (JSONL framing)."""

from lofri.rpc.protocol import encode, read, send

__all__ = ["encode", "read", "send"]
