# The three models are fixed files, fetched once at build time and checked. Nothing is downloaded when the stack runs.
FROM alpine:3.23 AS models
ADD --checksum=sha256:6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4 \
    https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/onnx/model_quantized.onnx /models/embed/model.onnx
ADD --checksum=sha256:d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66 \
    https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/tokenizer.json /models/embed/tokenizer.json
ADD --checksum=sha256:e9d8ebf845c413e981c175bfe49a3bfa9b3dcce2a3ba54875ee5df5a58639fbe \
    https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/onnx/model_quantized.onnx /models/rerank/model.onnx
ADD --checksum=sha256:d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66 \
    https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/tokenizer.json /models/rerank/tokenizer.json
ADD --checksum=sha256:3fac2500c45c75af42c7711de0d1b93d59577456100208be0dc1f9e8811946b6 \
    https://huggingface.co/Xenova/nli-deberta-v3-xsmall/resolve/main/onnx/model_quantized.onnx /models/entail/model.onnx
ADD --checksum=sha256:a86f883318afa11c8c10466f1bf4efaeb6ded28a52cbe57217a8fa0d0a2a87df \
    https://huggingface.co/Xenova/nli-deberta-v3-xsmall/resolve/main/tokenizer.json /models/entail/tokenizer.json
RUN chmod -R a+rX /models

FROM python:3.12-slim
WORKDIR /srv
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=models /models /models
COPY app/dss ./dss
RUN mkdir /data && chown nobody /data
ENV HOME=/tmp
USER nobody
EXPOSE 8014
HEALTHCHECK --interval=15s --timeout=4s --start-period=15s CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8014/health')"
CMD ["uvicorn", "dss.main:app", "--host", "0.0.0.0", "--port", "8014", "--log-level", "warning"]
