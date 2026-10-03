"""Installer check without opening the GUI or contacting the upstream server."""

import argparse
import sys
import tkinter

import kiosk_runtime
import ngtransport


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--broker", action="store_true")
    args = parser.parse_args()
    if args.broker:
        result = ngtransport.diagnostics()
        ready = result.get("broker") and result.get("mode") == "device-token"
        print(f"Broker ready with device token: {bool(ready)}")
        sys.exit(0 if ready else 1)
    print("Python/Tk and NG standard-library dependencies: OK")
