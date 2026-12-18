"""PyInstaller entry point of lock-and-land-mcp: the console helper Claude Desktop starts (MCP over stdin/stdout)."""
import sys

if __name__ == "__main__":
    from lock_and_land.mcp_stdio import main
    sys.exit(main())
