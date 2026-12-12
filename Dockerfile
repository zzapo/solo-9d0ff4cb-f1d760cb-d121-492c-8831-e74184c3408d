FROM python:3.12-slim

# Icarus Verilog runs the actual receiver RTL for the page.  The Python
# reference model is only a fallback if the simulator is unavailable.
RUN apt-get update \
 && apt-get install -y --no-install-recommends iverilog ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY rtl/ /app/rtl/
COPY sim/ /app/sim/
COPY tools/ /app/tools/
COPY web/ /app/web/

ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["python3", "/app/web/app.py", "--host", "0.0.0.0", "--port", "8000"]
