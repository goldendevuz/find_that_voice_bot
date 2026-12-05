# Speech to text: islomov/rubaistt_v2_medium (Apache-2.0), converted here from the author's weights.
FROM python:3.12-slim AS stt
RUN pip install --no-cache-dir torch==2.8.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir transformers==4.56.2 ctranslate2==4.9.2
ENV STT_REPO=islomov/rubaistt_v2_medium STT_REVISION=af4601176140501f8ffbced420f6e2e23c9bb071
RUN ct2-transformers-converter --model $STT_REPO --revision $STT_REVISION \
        --output_dir /models/stt --quantization int8 --copy_files preprocessor_config.json \
    && python -c "import os; from transformers import WhisperTokenizerFast as T; \
T.from_pretrained(os.environ['STT_REPO'], revision=os.environ['STT_REVISION']).backend_tokenizer.save('/models/stt/tokenizer.json')"

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ORT_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_TELEMETRY=1
WORKDIR /app
# av 19 dropped an argument faster-whisper 1.2.1 still passes.
RUN pip install --no-cache-dir gapiring==0.2.0 faster-whisper==1.2.1 aiohttp==3.14.5 av==16.1.0
# Text to speech: Gapiring by Gapi (https://gapi.uz), an adaptation of Kyutai Pocket TTS, CC BY 4.0.
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('islomov/gapi-uz-gapiring-v2', \
revision='71708521a1abf11c7c7f207c38b91a5235c0e35f', local_dir='/models/tts', \
allow_patterns=['large/*_int8.onnx', 'large/bundle.json', 'large/tokenizer.json', 'large/voices/*.npy'])"
COPY --from=stt /models/stt /models/stt
# Models are baked in: nothing is fetched while running.
ENV HF_HUB_OFFLINE=1
COPY . .
USER nobody
CMD ["python", "app.py"]
