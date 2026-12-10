"""PyInstaller entry point of lockandland-mcp: the console helper Claude Desktop starts (MCP over stdin/stdout)."""
import sys

if __name__ == "__main__":
    from jobhunter.mcp_stdio import main
    sys.exit(main())
