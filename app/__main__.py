import logging
import os

import uvicorn

from .main import create_app
from .settings import KEY, load_settings, read_file

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
# No access log: it would write athlete ids. app/guard.py logs each request without them.
load_settings()
port = int(os.getenv("PORT", "8000"))
app = create_app()
if KEY in read_file():
    print("Your API key is in .env as plain text. To store it safely, run: python -m app.key move", flush=True)
print(f"Open http://127.0.0.1:{port}  (Ctrl+C to stop). Claude is {'connected' if app.state.services.ai.connected else 'not connected'}.", flush=True)
uvicorn.run(app, host="127.0.0.1", port=port, access_log=False)
