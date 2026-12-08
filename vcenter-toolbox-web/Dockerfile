FROM python:3.12-slim
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir -r requirements.txt
EXPOSE 8443
VOLUME /app/data
# Zertifikate und vcenters.txt per Volume einhängen, z. B. -v ./certs:/certs -v ./vcenters.txt:/app/vcenters.txt
CMD ["python", "server.py", "--cert", "/certs/server.crt", "--key", "/certs/server.key", "--verify-ssl"]
