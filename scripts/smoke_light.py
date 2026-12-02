"""Vérification rapide de la version hébergée (mode léger), sans ChromaDB ni Ollama.

Usage : LIGHT_MODE=1 python scripts/smoke_light.py
"""

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402

assert importlib.util.find_spec("chromadb") is None or "--allow-chromadb" in sys.argv, \
    "chromadb ne doit pas être nécessaire en mode léger"

client = TestClient(api.app)
health = client.get("/health").json()
assert health["mode"] == "light" and health["indexed_documents"] == 123, health

sources = client.post("/search", json={"question": "arôme mangue boisson protéinée"}).json()
assert sources[0]["doc_id"] == "product_PR-001", sources[0]["doc_id"]

order = client.post("/ask", json={"question": "Quel est le statut de la commande ORD-2026-007 ?"}).json()
assert "Expédiée" in order["answer"], order["answer"]

for path in ("/docs", "/openapi.json", "/orders/ORD-2026-007", "/evaluation", "/analytics/snapshot"):
    assert client.get(path).status_code == 200, path
assert client.post("/analytics/refresh").status_code == 200

print("Mode léger OK :", health["indexed_documents"], "documents,", health["embedding_model"])

step = client.post("/agent/next", json={"brief": "Je cherche un arôme mangue pour une boisson protéinée"}).json()
assert step["type"] == "question", step
assert client.get("/agent/precompile").status_code == 200
print("Agent OK :", step["question"])
