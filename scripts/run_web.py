import time
from web_runtime import WebServer

if __name__ == "__main__":
    try:
        with WebServer():
            print("Django: http://127.0.0.1:8000 · Ctrl+C to stop", flush=True)
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
