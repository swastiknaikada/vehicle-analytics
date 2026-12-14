# NVIDIA DeepStream production pipeline.
# Pulling this image requires a free NVIDIA NGC account:
#   docker login nvcr.io   (username: $oauthtoken, password: <NGC API key>)
FROM nvcr.io/nvidia/deepstream:7.1-gc-triton-devel

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-pip \
    && rm -rf /var/lib/apt/lists/* \
    && pip3 install --no-cache-dir \
        psycopg2-binary==2.9.10 \
        python-dotenv==1.0.1

WORKDIR /app
ENV PYTHONUNBUFFERED=1

# Source is bind-mounted at /app by docker-compose / run_deepstream.sh.
CMD ["python3", "deepstream/app.py"]
