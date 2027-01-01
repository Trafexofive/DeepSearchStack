# The three models are fixed files, fetched once at build time. Nothing is downloaded when the stack runs.
FROM alpine:3.23 AS models
ADD https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/onnx/model_quantized.onnx /models/embed/model.onnx
ADD https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/tokenizer.json /models/embed/tokenizer.json
ADD https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/onnx/model_quantized.onnx /models/rerank/model.onnx
ADD https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/tokenizer.json /models/rerank/tokenizer.json
ADD https://huggingface.co/Xenova/nli-deberta-v3-xsmall/resolve/main/onnx/model_quantized.onnx /models/entail/model.onnx
ADD https://huggingface.co/Xenova/nli-deberta-v3-xsmall/resolve/main/tokenizer.json /models/entail/tokenizer.json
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
