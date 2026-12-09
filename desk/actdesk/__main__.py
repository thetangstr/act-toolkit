"""Start the desk with python3 -m actdesk --settings FILE."""

import argparse
import os
import sys

from actdesk.server import load_module, serve
from actdesk.settings import load_settings


def main():
    parser = argparse.ArgumentParser(description="Start the booking desk")
    parser.add_argument("--settings", required=True)
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    try:
        settings = load_settings(args.settings, os.environ)
        module, name = settings.adapter["module"].split(":")
        constructor = getattr(load_module(module, settings.config_dir), name)

        def ready(server):
            host, port = server.server_address
            print(f"Desk listening on http://{host}:{port}/mcp", flush=True)

        serve(settings, lambda: constructor(settings.adapter["settings"]), ready=ready)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    except (AttributeError, ImportError, KeyError, TypeError):
        print("Could not start the desk. Check the settings and adapter.", file=sys.stderr)
        return 2
    except Exception:
        print("Could not construct the desk adapter. Check its settings.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
