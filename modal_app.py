"""Déploiement de l'API sur Modal (GPU T4 gratuit, lien public fixe, sans ngrok).

Prérequis (une seule fois) :
    pip install modal
    modal setup            # connexion au compte Modal dans le navigateur

Déployer (ou redéployer après une modification du code) :
    modal deploy modal_app.py

Modal affiche alors l'URL publique ; Swagger est sur <URL>/docs.
Le serveur s'endort après quelques minutes sans requête et se réveille tout seul
à la requête suivante (~1-2 min la première fois, le temps de charger les modèles).
"""

from pathlib import Path

import modal

PROJECT_DIR = Path(__file__).resolve().parent
REMOTE_DIR = "/root/equipe10"
MODELS = ["qwen3-embedding:4b", "qwen2.5:3b"]

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("curl", "zstd", "ca-certificates")
    .run_commands("curl -fsSL https://ollama.com/install.sh | sh")
    .pip_install_from_requirements(str(PROJECT_DIR / "requirements.txt"))
    .env(
        {
            "EMBED_MODEL": MODELS[0],
            "LLM_MODEL": MODELS[1],
            "OLLAMA_HOST": "http://127.0.0.1:11434",
            "CHROMA_DIR": "/root/index/chroma_db",
        }
    )
    .add_local_dir(
        str(PROJECT_DIR),
        REMOTE_DIR,
        ignore=[
            "**/.git",
            "**/.venv*",
            "**/venv",
            "**/chroma_db",
            "**/__pycache__",
            "**/.pytest_cache",
            "notebooks",
            "**/*.pdf",
        ],
    )
)

# Les modèles Ollama (~4,5 Go) sont téléchargés une seule fois et gardés ici.
models_volume = modal.Volume.from_name("equipe10-ollama-models", create_if_missing=True)
# Index ChromaDB, construit une seule fois (l'indexation sur CPU prend quelques minutes).
index_volume = modal.Volume.from_name("equipe10-chroma-index", create_if_missing=True)

app = modal.App("equipe10-rag")


# CPU : le GPU exige un moyen de paiement sur Modal, le CPU est couvert par les crédits gratuits.
@app.cls(
    image=image,
    cpu=4,
    memory=12288,
    volumes={"/root/.ollama": models_volume, "/root/index": index_volume},
    scaledown_window=300,  # s'endort après 5 min sans requête (économise les crédits)
    timeout=1800,
    max_containers=1,
)
@modal.concurrent(max_inputs=8)
class Api:
    @modal.enter()
    def start(self) -> None:
        import os
        import subprocess
        import sys
        import time
        import urllib.request

        os.chdir(REMOTE_DIR)
        sys.path.insert(0, REMOTE_DIR)

        subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        for _ in range(60):
            try:
                urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)
                break
            except Exception:
                time.sleep(1)

        # Premier démarrage seulement : téléchargement des modèles dans le volume.
        pulled = False
        for model in MODELS:
            if subprocess.run(["ollama", "show", model], capture_output=True).returncode != 0:
                subprocess.run(["ollama", "pull", model], check=True)
                pulled = True
        if pulled:
            models_volume.commit()

        # Indexation au premier démarrage, puis seulement si les données ou le modèle
        # d'embeddings ont changé (empreinte rangée à côté de l'index) ; sinon l'index
        # est relu du volume.
        import hashlib

        import chromadb

        import config

        digest = hashlib.sha256(config.EMBED_MODEL.encode())
        for path in (config.DATASET_PATH, config.KNOWLEDGE_BASE_PATH,
                     config.BASE_DIR / "data" / "rag" / "documents.jsonl"):
            digest.update(path.read_bytes())
        fingerprint = digest.hexdigest()
        fingerprint_path = Path(config.CHROMA_DIR).parent / "index_fingerprint.txt"

        try:
            count = chromadb.PersistentClient(path=str(config.CHROMA_DIR)).get_collection(
                config.COLLECTION_NAME
            ).count()
        except Exception:
            count = 0
        stored = fingerprint_path.read_text().strip() if fingerprint_path.exists() else None
        if count == 0 or stored != fingerprint:
            subprocess.run([sys.executable, "clean.py"], check=True)
            subprocess.run([sys.executable, "ingest.py"], check=True)
            fingerprint_path.write_text(fingerprint)
            index_volume.commit()

    @modal.asgi_app()
    def web(self):
        from api import app as fastapi_app

        return fastapi_app
