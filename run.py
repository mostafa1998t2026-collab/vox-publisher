import argparse
import os
import threading
import time
import webbrowser

import uvicorn


def open_browser_later(url: str) -> None:
    time.sleep(1.5)
    webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Vox Publisher Server")
    parser.add_argument("--host", default=os.environ.get("VOX_PUB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("VOX_PUB_PORT", "4390")))
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print(f"Vox Publisher running at {url}")

    if not args.no_browser and args.host in ("127.0.0.1", "localhost"):
        threading.Thread(target=open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
