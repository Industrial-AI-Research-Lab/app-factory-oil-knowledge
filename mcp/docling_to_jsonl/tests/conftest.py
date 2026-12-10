import sys
from pathlib import Path

service_root = Path(__file__).resolve().parents[1]
mcp_root = service_root.parent
for directory in (service_root, mcp_root):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
