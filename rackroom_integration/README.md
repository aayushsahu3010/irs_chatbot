# RackRoom inference client

Use the remote RackRoom models from Python. The client provides text chat, streaming, image questions, OCR, PDF page extraction, multilingual embeddings, and model discovery. It is independent of the website and RAG storage layers.

## Set up

Run the following commands from `CHiPS-RAG/rackroom_integration`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r ..\disaster_requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Open `.env` locally and paste your dedicated API key into `GATEWAY_KEY`. Set `GATEWAY_BASE_URL` to the deployment's trusted HTTPS API URL, ending in `/v1`. If your administrator provides an encrypted tunnel terminating on loopback, use its local URL ending in `/v1`. Process environment variables override the file. Keep the key in the application backend. Root `.env` is excluded by `.gitignore`.

For the workspace Conda environment, use `..\..\.conda\envs\irs_chat\python.exe` in place of the virtual environment interpreter in the examples. If your RackRoom administrator directs you to use the HTTP endpoint, explicitly set `GATEWAY_ALLOW_HTTP=true` in `.env`. HTTP sends the key and request data without transport encryption.

The dashboard at `http://103.51.8.88/v1/ui/` documents an OpenAI-compatible base at `http://103.51.8.88/v1` and `Authorization: Bearer <key>`. The unauthenticated server returned 401 on `GET /v1/models`, `POST /v1/chat/completions`, and `POST /v1/embeddings`. The client validates TLS for HTTPS and requires an opt-in for non-loopback HTTP. The model IDs default to `qwen3-vl-32b-instruct` and `bge-m3`. The request timeout defaults to 90 seconds per HTTP operation, including each stream read.

## Live verification

Run in this order with the configured environment. These use synthetic inputs and report outcomes without printing model output or keys.

```powershell
.\.venv\Scripts\python.exe check_connection.py
.\.venv\Scripts\python.exe check_embeddings.py
.\.venv\Scripts\python.exe check_chat.py --vision --stream
```

Use the flags independently to isolate an issue. Live checks against the documented HTTP endpoint passed for model discovery, English and Hindi text chat, streaming, and 1,024-dimensional BGE-M3 embeddings. The inline image request returned an HTML HTTP 403, so remote vision and OCR remain unverified. Ask the RackRoom administrator which image input format the deployment accepts.

## Usage

```python
from pathlib import Path
from rackroom import RackRoom
from rackroom_config import GatewayConfig

with RackRoom(GatewayConfig.from_env()) as gateway:
    model_ids = gateway.models()
    vectors = gateway.embed(["Remote work policy", "दूरस्थ कार्य नीति"])
    messages = [{"role": "user", "content": "भारत की राजधानी क्या है?"}]
    answer = gateway.chat(messages)
    for delta in gateway.stream_chat(messages):
        print(delta, end="", flush=True)
    image = Path("scan.png").read_bytes()
    description = gateway.understand_image(image, "What is in this image?")
    transcription = gateway.ocr_image(image)
    for page, text, source in gateway.pdf_pages(Path("document.pdf")):
        # Store the page and source alongside text chunks in your RAG index.
        pass
```

PDFs with a text layer are read locally. Pages without usable text are rendered and sent to Qwen3-VL. Set `force_ocr=True` for pages whose text layer misses scanned content. OCR output is model-generated and should be checked against the original where transcription accuracy matters. Long pages may require a larger output budget or page segmentation.

## Troubleshooting

| Symptom | Check |
|---|---|
| 401 or 403 | Confirm the dedicated key, expiry, and model access in RackRoom. |
| 400, 404, 413, 415, or 422 | Confirm the base URL ends in `/v1`, the model ID matches the dashboard, and the request format and size are accepted. |
| 429 | Respect the `retry_after` value on `GatewayError` when supplied. Reduce concurrency or batch less aggressively. |
| Connection or timeout error | Check the TLS hostname or tunnel and gateway state. For slow inference, adjust `GATEWAY_TIMEOUT_SECONDS`. |
| Vision or streaming fails | Compare the service's **Models & services → Code** example and check whether the deployment enables inline images or streams. |

Enable Python INFO logging for operation latency, HTTP status, token counts where returned, and embedding dimensions. The client logs neither credentials nor request and response content. Keep HTTP wire logging disabled in production.
