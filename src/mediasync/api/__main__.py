import os

import uvicorn


if __name__ == "__main__":
    uvicorn.run("mediasync.api.main:app", host=os.getenv("MEDIASYNC_HOST", "127.0.0.1"),
                port=int(os.getenv("MEDIASYNC_PORT", "8080")), proxy_headers=False)
