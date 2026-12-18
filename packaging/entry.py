"""PyInstaller entry point: tray app with no arguments, the CLI with arguments."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from lock_and_land.hostenv import restore_library_path
    restore_library_path()  # Linux: programs we start (browser, file manager) get the system's libraries
    from lock_and_land.desktop.app import main
    sys.exit(main())
