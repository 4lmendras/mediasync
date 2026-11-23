import os

import uvicorn


if __name__ == "__main__":
    # Arr built-in webhooks use a path token; do not include it in access logs.
    uvicorn.run("mediasync.api.main:app", host=os.getenv("MEDIASYNC_HOST", "127.0.0.1"),
                port=int(os.getenv("MEDIASYNC_PORT", "8080")), proxy_headers=False,
                access_log=False)
