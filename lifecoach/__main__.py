from __future__ import annotations

import sys

from .pipeline import main as pipeline_main


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    args = sys.argv[2:]
    if command == "pipeline":
        return pipeline_main(args)
    if command == "status":
        from .status import main as status_main

        return status_main(args)
    if command == "feeder":
        from .feeder import main as feeder_main

        return feeder_main(args)
    if command == "upload":
        from .upload_server import main as upload_main

        return upload_main(args)
    if command == "feishu":
        from .feishu_voice import main as feishu_main

        return feishu_main(args)
    if command == "supervisor":
        from .supervisor import main as supervisor_main

        return supervisor_main()
    print(
        "usage: python -m lifecoach {pipeline|status|feeder|upload|feishu|supervisor}",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
