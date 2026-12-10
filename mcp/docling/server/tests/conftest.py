import sys
from pathlib import Path

server_root = Path(__file__).resolve().parents[1]
mcp_root = Path(__file__).resolve().parents[3]
for directory in (server_root, mcp_root):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
