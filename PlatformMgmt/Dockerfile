FROM python:3.12-slim
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir -r requirements.txt "pypsrp[credssp]"
EXPOSE 8443
VOLUME /app/data
# Zertifikate und connections.txt per Volume einhaengen, z. B.:
#   docker run -p 8443:8443 -v ./certs:/certs -v ./connections.txt:/app/connections.txt -v toolbox-data:/app/data \
#     -e HV_PASSWORD=... -e NETBOX_TOKEN=... <image>
CMD ["python", "server.py", "--cert", "/certs/server.crt", "--key", "/certs/server.key", "--verify-ssl", "--ps-auth", "credssp"]
