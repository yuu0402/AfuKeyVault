FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    AFU_DATA=/state/data AFU_KEYS=/keys/private HOME=/home/afu
WORKDIR /opt/afukeyvault
COPY requirements-linux.in .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements-linux.in \
    && python -m pip check \
    && python -c "import zoneinfo; zoneinfo.ZoneInfo('Asia/Shanghai')" \
    && groupadd -g 10001 afu && useradd -u 10001 -g afu -m -s /usr/sbin/nologin afu \
    && install -d -m 0700 -o afu -g afu /state/data /keys/private
COPY . .
RUN chmod -R a+rX,go-w /opt/afukeyvault
USER 10001:10001
ENTRYPOINT ["python", "-B", "linux_vault.py"]
CMD ["serve"]
