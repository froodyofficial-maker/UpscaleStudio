"""Entry point: python main.py  (PyInstaller builds UpscaleStudio.exe from this file)."""
import sys

from upscale_studio.app import main

if __name__ == "__main__":
    sys.exit(main())
