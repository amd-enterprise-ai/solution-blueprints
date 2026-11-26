# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ps_config.py ps_clients.py ps_db.py ps_bootstrap.py ps_embeddings.py ps_rank_fusion.py ps_schemas.py ingest.py main.py \
     ps_bundle_rules.py ps_bundle_data.py ps_bundle_solver.py ps_attribute_families.py ./
COPY catalog/ catalog/
EXPOSE 8001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
